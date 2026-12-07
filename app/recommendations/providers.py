import asyncio
import contextvars
import json
import threading
from collections import deque
from time import perf_counter
from typing import Any, Protocol

import httpx

from app.recommendations.config import (
    DEFAULT_MAX_PROVIDER_CALLS,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_HTTP_ENVELOPE_BYTES,
    validate_llm_base_url,
    validate_max_calls,
    validate_timeout_seconds,
)

_RAW_STREAM_CHUNK_SIZE = 4096


class ProviderUnavailableError(Exception):
    """Провайдер моделі недоступний або повернув транспортну / HTTP-помилку."""


class ProviderBudgetExceededError(ProviderUnavailableError):
    """Перевищено встановлений ліміт кількості викликів реального провайдера."""


class ProviderInvalidEnvelopeError(ValueError):
    """Зовнішній HTTP 200 конверт провайдера перевищує ліміт, стиснутий або пошкоджений."""


class CallBudget:
    """Спільний потокобезпечний бюджет викликів LLM у межах одного експериментального контексту.

    Примітка: діє у межах поточного контексту експерименту / переданого спільного
    примірника, а не як глобальна міжпроцесна квота між перезапусками.
    """

    def __init__(self, max_calls: int = DEFAULT_MAX_PROVIDER_CALLS) -> None:
        self._max_calls = validate_max_calls(max_calls)
        self._calls_made = 0
        self._lock = threading.Lock()

    @property
    def max_calls(self) -> int:
        return self._max_calls

    @property
    def calls_made(self) -> int:
        with self._lock:
            return self._calls_made

    @property
    def remaining(self) -> int:
        with self._lock:
            return max(0, self._max_calls - self._calls_made)

    def consume(self) -> int:
        with self._lock:
            if self._calls_made >= self._max_calls:
                raise ProviderBudgetExceededError(
                    f"Вичерпано ліміт викликів провайдера ({self._max_calls})."
                )
            self._calls_made += 1
            return self._calls_made


_ACTIVE_EXPERIMENT_BUDGET: contextvars.ContextVar[CallBudget | None] = (
    contextvars.ContextVar("active_experiment_budget", default=None)
)


class ExperimentBudgetContext:
    """Явний контекст одного експериментального запуску зі спільним CallBudget (<= 30).

    Усі екземпляри `OllamaProvider`, створені всередині цього контексту (напряму або
    через `create_ollama_provider`), автоматично поділяють один спільний бюджет.
    Незалежні експерименти після виходу з контексту отримують власний чистий бюджет.
    """

    def __init__(self, max_calls: int = DEFAULT_MAX_PROVIDER_CALLS) -> None:
        self._budget = CallBudget(max_calls)
        self._token: contextvars.Token[CallBudget | None] | None = None

    @property
    def budget(self) -> CallBudget:
        return self._budget

    def __enter__(self) -> "ExperimentBudgetContext":
        if _ACTIVE_EXPERIMENT_BUDGET.get() is not None:
            raise RuntimeError(
                "Вкладений ExperimentBudgetContext заборонено: у межах одного "
                "експерименту має діяти єдиний спільний CallBudget."
            )
        self._token = _ACTIVE_EXPERIMENT_BUDGET.set(self._budget)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._token is not None:
            _ACTIVE_EXPERIMENT_BUDGET.reset(self._token)
            self._token = None

    def create_ollama_provider(self, **kwargs: Any) -> "OllamaProvider":
        if "budget" in kwargs and kwargs["budget"] is not self._budget:
            raise ValueError(
                "У межах ExperimentBudgetContext заборонено підміняти спільний бюджет."
            )
        kwargs["budget"] = self._budget
        return OllamaProvider(**kwargs)


class TextProvider(Protocol):
    def generate(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str: ...


class MockLLM:
    """Детермінований тестовий двійник провайдера з чергою відповідей і журналом запитів.

    Реалізує як синхронний `generate()`, так і прямий асинхронний `agenerate()` без
    зайвої черги executor (M1).
    """

    def __init__(self, *responses: str | Exception) -> None:
        self.responses: deque[str | Exception] = deque(responses)
        self.prompts: list[str] = []
        self.schemas: list[dict[str, Any] | None] = []

    def generate(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.prompts.append(prompt)
        self.schemas.append(json_schema)
        if not self.responses:
            raise AssertionError("Незапланований виклик провайдера MockLLM.")
        response = self.responses.popleft()
        if isinstance(response, Exception):
            raise response
        return response

    async def agenerate(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        return self.generate(prompt, json_schema=json_schema)


def _validate_http_response_headers(
    response: httpx.Response,
    max_envelope_bytes: int,
) -> None:
    if response.status_code != 200:
        raise ProviderUnavailableError(
            f"Провайдер повернув HTTP {response.status_code}."
        )

    content_encoding = response.headers.get("content-encoding", "").strip().lower()
    if content_encoding and content_encoding != "identity":
        raise ProviderInvalidEnvelopeError(
            f"Непідтримуване стиснення відповіді провайдера: {content_encoding!r}."
        )

    content_length_raw = response.headers.get("content-length")
    if content_length_raw is not None:
        cleaned_len = content_length_raw.strip()
        if not cleaned_len.isdigit():
            raise ProviderInvalidEnvelopeError(
                "Заголовок Content-Length містить некоректне значення."
            )
        if int(cleaned_len) > max_envelope_bytes:
            raise ProviderInvalidEnvelopeError(
                f"Заголовок Content-Length ({cleaned_len} байт) перевищує ліміт "
                f"{max_envelope_bytes} байт."
            )


def _parse_ollama_envelope(raw_envelope: bytes) -> str:
    try:
        body = json.loads(raw_envelope.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProviderInvalidEnvelopeError(
            "Зовнішній JSON-конверт провайдера пошкоджено."
        ) from exc

    if not isinstance(body, dict) or type(body.get("response")) is not str:
        raise ProviderInvalidEnvelopeError(
            "Зовнішній JSON-конверт провайдера не містить рядкового поля response."
        )
    return body["response"]


class OllamaProvider:
    """Опційний адаптер локальної моделі Ollama (/api/generate, stream=false).

    Гарантії:
    - Спільний бюджет `CallBudget` (<= 30 викликів); при активному
      `ExperimentBudgetContext` усі примірники автоматично поділяють його бюджет.
    - Loopback (`127.0.0.1`, `localhost`, `::1`) за замовчуванням; для дозволених
      віддалених хостів (`allow_remote=True`) обов’язковий `https://` незалежно від ключа.
    - `trust_env=False`, `follow_redirects=False`, заголовок `Accept-Encoding: identity`.
    - Відхилення стиснутих відповідей (`Content-Encoding != identity`) до декодування,
      перевірка `Content-Length` за наявності та потокове читання сирих байтів
      (`iter_raw` / `aiter_raw`) із перевіркою розміру кожного фрагмента ДО додавання в буфер
      (ліміт `MAX_HTTP_ENVELOPE_BYTES = 65536` байт; не є абсолютною гарантією проти
      вичерпання пам’яті на рівні ОС чи зовнішнього транспорту).
    - В асинхронному `agenerate()` застосовується наскрізний дедлайн `asyncio.wait_for`.
    """

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "llama3.2",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_calls: int = DEFAULT_MAX_PROVIDER_CALLS,
        api_key: str | None = None,
        allow_remote: bool = False,
        budget: CallBudget | None = None,
        max_envelope_bytes: int = MAX_HTTP_ENVELOPE_BYTES,
        transport: httpx.BaseTransport | None = None,
        async_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._timeout_seconds = validate_timeout_seconds(timeout_seconds)
        self._base_url = validate_llm_base_url(
            base_url,
            allow_remote=allow_remote,
            api_key=api_key,
        )
        if max_envelope_bytes < 1:
            raise ValueError("max_envelope_bytes має бути додатним.")

        active_budget = _ACTIVE_EXPERIMENT_BUDGET.get()
        if active_budget is not None:
            if budget is not None and budget is not active_budget:
                raise ValueError(
                    "Не можна передавати окремий CallBudget усередині активного "
                    "ExperimentBudgetContext."
                )
            resolved_budget = active_budget
        else:
            resolved_budget = budget if budget is not None else CallBudget(max_calls)

        self._model = model
        self._api_key = api_key
        self._allow_remote = allow_remote
        self._budget = resolved_budget
        self._max_envelope_bytes = max_envelope_bytes
        self._transport = transport
        self._async_transport = async_transport

    @property
    def calls_made(self) -> int:
        return self._budget.calls_made

    @property
    def max_calls(self) -> int:
        return self._budget.max_calls

    @property
    def budget(self) -> CallBudget:
        return self._budget

    @property
    def timeout_seconds(self) -> float:
        return self._timeout_seconds

    def _build_request(
        self,
        prompt: str,
        json_schema: dict[str, Any] | None,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        payload: dict[str, Any] = {
            "model": self._model,
            "prompt": prompt,
            "stream": False,
        }
        if json_schema is not None:
            payload["format"] = json_schema

        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept-Encoding": "identity",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return payload, headers

    def generate(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self._budget.consume()
        payload, headers = self._build_request(prompt, json_schema)
        deadline = perf_counter() + self._timeout_seconds

        try:
            with httpx.Client(
                timeout=httpx.Timeout(self._timeout_seconds),
                transport=self._transport,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                with client.stream(
                    "POST",
                    f"{self._base_url}/api/generate",
                    json=payload,
                    headers=headers,
                ) as response:
                    _validate_http_response_headers(
                        response,
                        self._max_envelope_bytes,
                    )
                    buf = bytearray()
                    if response.is_stream_consumed:
                        raw_bytes = response.content
                        if len(raw_bytes) > self._max_envelope_bytes:
                            raise ProviderInvalidEnvelopeError(
                                f"Розмір зовнішнього HTTP-конверта перевищує "
                                f"{self._max_envelope_bytes} байт."
                            )
                        buf.extend(raw_bytes)
                    else:
                        for chunk in response.iter_raw(
                            chunk_size=_RAW_STREAM_CHUNK_SIZE
                        ):
                            if perf_counter() > deadline:
                                raise TimeoutError(
                                    "Перевищено загальний дедлайн виклику провайдера."
                                )
                            if len(buf) + len(chunk) > self._max_envelope_bytes:
                                raise ProviderInvalidEnvelopeError(
                                    f"Розмір зовнішнього HTTP-конверта перевищує "
                                    f"{self._max_envelope_bytes} байт."
                                )
                            buf.extend(chunk)
        except TimeoutError:
            raise
        except httpx.TimeoutException as exc:
            raise TimeoutError("Провайдер перевищив тайм-аут.") from exc
        except ProviderInvalidEnvelopeError:
            raise
        except ProviderUnavailableError:
            raise
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ProviderUnavailableError(
                "Не вдалося з’єднатися з провайдером моделі."
            ) from exc

        return _parse_ollama_envelope(bytes(buf))

    async def agenerate(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self._budget.consume()
        payload, headers = self._build_request(prompt, json_schema)

        async def _execute() -> bytes:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout_seconds),
                transport=self._async_transport,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                async with client.stream(
                    "POST",
                    f"{self._base_url}/api/generate",
                    json=payload,
                    headers=headers,
                ) as response:
                    _validate_http_response_headers(
                        response,
                        self._max_envelope_bytes,
                    )
                    buf = bytearray()
                    if response.is_stream_consumed:
                        raw_bytes = response.content
                        if len(raw_bytes) > self._max_envelope_bytes:
                            raise ProviderInvalidEnvelopeError(
                                f"Розмір зовнішнього HTTP-конверта перевищує "
                                f"{self._max_envelope_bytes} байт."
                            )
                        buf.extend(raw_bytes)
                    else:
                        async for chunk in response.aiter_raw(
                            chunk_size=_RAW_STREAM_CHUNK_SIZE
                        ):
                            if len(buf) + len(chunk) > self._max_envelope_bytes:
                                raise ProviderInvalidEnvelopeError(
                                    f"Розмір зовнішнього HTTP-конверта перевищує "
                                    f"{self._max_envelope_bytes} байт."
                                )
                            buf.extend(chunk)
                    return bytes(buf)

        try:
            raw_envelope = await asyncio.wait_for(
                _execute(),
                timeout=self._timeout_seconds,
            )
        except (TimeoutError, asyncio.TimeoutError, httpx.TimeoutException) as exc:
            raise TimeoutError("Перевищено дедлайн виклику провайдера.") from exc
        except ProviderInvalidEnvelopeError:
            raise
        except ProviderUnavailableError:
            raise
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise ProviderUnavailableError(
                "Не вдалося з’єднатися з провайдером моделі."
            ) from exc

        return _parse_ollama_envelope(raw_envelope)
