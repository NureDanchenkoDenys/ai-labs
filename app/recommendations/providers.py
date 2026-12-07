from collections import deque
from typing import Any, Protocol

import httpx

from app.recommendations.config import (
    DEFAULT_MAX_PROVIDER_CALLS,
    DEFAULT_TIMEOUT_SECONDS,
)


class ProviderUnavailableError(Exception):
    """Провайдер моделі недоступний або повернув технічну помилку."""


class ProviderBudgetExceededError(ProviderUnavailableError):
    """Перевищено встановлений ліміт кількості викликів реального провайдера."""


class TextProvider(Protocol):
    def generate(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str: ...


class MockLLM:
    """Детермінований тестовий двійник провайдера з чергою відповідей і журналом запитів."""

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


class OllamaProvider:
    """Опційний адаптер локальної моделі Ollama (/api/generate, stream=false).

    Примітка щодо тайм-аутів: `timeout_seconds` застосовується як мережевий тайм-аут
    `httpx.Timeout(timeout_seconds)` без автоповторів, а не як жорстке переривання
    довільного стороннього блокуючого коду поза HTTP-клієнтом.
    """

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "llama3.2",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_calls: int = DEFAULT_MAX_PROVIDER_CALLS,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds має бути додатним.")
        if max_calls < 1:
            raise ValueError("max_calls має бути не менше 1.")
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._max_calls = max_calls
        self._api_key = api_key
        self._transport = transport
        self._calls_made = 0

    @property
    def calls_made(self) -> int:
        return self._calls_made

    @property
    def max_calls(self) -> int:
        return self._max_calls

    def generate(
        self,
        prompt: str,
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        if self._calls_made >= self._max_calls:
            raise ProviderBudgetExceededError(
                f"Вичерпано ліміт викликів провайдера ({self._max_calls})."
            )

        self._calls_made += 1
        payload: dict[str, Any] = {
            "model": self._model,
            "prompt": prompt,
            "stream": False,
        }
        if json_schema is not None:
            payload["format"] = json_schema

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        try:
            with httpx.Client(
                timeout=httpx.Timeout(self._timeout_seconds),
                transport=self._transport,
            ) as client:
                response = client.post(
                    f"{self._base_url}/api/generate",
                    json=payload,
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            raise TimeoutError("Провайдер перевищив мережевий тайм-аут.") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(
                "Не вдалося з’єднатися з провайдером моделі."
            ) from exc

        if response.status_code != 200:
            raise ProviderUnavailableError(
                f"Провайдер повернув HTTP {response.status_code}."
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise ProviderUnavailableError(
                "Провайдер повернув некоректний JSON-конверт."
            ) from exc

        if not isinstance(body, dict) or not isinstance(body.get("response"), str):
            raise ProviderUnavailableError(
                "Відповідь провайдера не містить текстового поля response."
            )

        return body["response"]
