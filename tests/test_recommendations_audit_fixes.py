import asyncio
import gzip
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.db import CATEGORIES
from app.main import create_app
from app.recommendations import (
    MAX_PROVIDER_RESPONSE_BYTES,
    CallBudget,
    ExperimentBudgetContext,
    MockLLM,
    OllamaProvider,
    ProviderBudgetExceededError,
    ProviderSuggestion,
    ProviderUnavailableError,
    RecommendationConfig,
    RecommendationService,
    validate_llm_base_url,
    validate_max_calls,
    validate_timeout_seconds,
)


def _categories_dicts() -> list[dict[str, Any]]:
    return [
        {"id": cid, "name": name, "description": desc}
        for cid, name, desc in CATEGORIES
    ]


class _SlowDripAsyncStream(httpx.AsyncByteStream):
    """Повільний потоковий body для перевірки наскрізного дедлайну H1 та закриття ресурсів."""

    def __init__(self, chunk_delay: float = 0.04, chunks: int = 20) -> None:
        self._chunk_delay = chunk_delay
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"response": "'
        for _ in range(self._chunks):
            await asyncio.sleep(self._chunk_delay)
            yield b"a"
        yield b'"}'

    async def aclose(self) -> None:
        self.closed = True


class _CountingSyncOversizeStream(httpx.SyncByteStream):
    """Синхронний потоковий body для перевірки зупинки буферизації M2."""

    def __init__(self, chunk_size: int = 512, total_chunks: int = 20) -> None:
        self._chunk_size = chunk_size
        self._total_chunks = total_chunks
        self.chunks_yielded = 0
        self.closed = False

    def __iter__(self) -> Iterator[bytes]:
        for _ in range(self._total_chunks):
            self.chunks_yielded += 1
            yield b"x" * self._chunk_size

    def close(self) -> None:
        self.closed = True


def test_h1_slow_llm_does_not_block_health_or_lists_and_enforces_total_deadline(
    db_path: Path,
) -> None:
    """H1: асинхронне очікування LLM не блокує /health і CRUD; діє наскрізний дедлайн."""
    stream = _SlowDripAsyncStream(chunk_delay=0.05, chunks=20)
    calls = 0

    async def slow_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=stream)

    provider = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        model="slow-test-model",
        timeout_seconds=0.18,
        max_calls=5,
        async_transport=httpx.MockTransport(slow_handler),
    )
    service = RecommendationService(
        config=RecommendationConfig(
            provider="llm",
            mode="basic",
            llm_timeout_seconds=0.18,
            llm_max_calls=5,
        ),
        provider=provider,
    )
    application = create_app(db_path, recommendation_service=service)

    async def _run_concurrent() -> None:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
            ) as client:
                rec_task = asyncio.create_task(
                    client.post(
                        "/recommendations/category",
                        json={"name": "Молоко коров’яче 2.5%"},
                    )
                )
                await asyncio.sleep(0.03)

                t_health_start = perf_counter()
                health_resp = await client.get("/health")
                list_resp = await client.post("/lists", json={"name": "Паралельний"})
                lists_get = await client.get("/lists")
                core_elapsed = perf_counter() - t_health_start

                assert health_resp.status_code == 200
                assert health_resp.json() == {"status": "ok"}
                assert list_resp.status_code == 201
                assert lists_get.status_code == 200
                assert len(lists_get.json()) == 1
                # Поки LLM ще очікує дедлайн, базові маршрути мають відповісти миттєво
                assert not rec_task.done()
                assert core_elapsed < 0.12

                rec_resp = await rec_task
                assert rec_resp.status_code == 200
                body = rec_resp.json()
                assert body["source"] == "rule_based"
                assert body["fallback_used"] is True
                assert body["error_code"] == "timeout"
                assert body["category_id"] == 1

    asyncio.run(_run_concurrent())
    assert calls == 1
    assert provider.calls_made == 1
    assert stream.closed is True


def test_h2_disabled_mode_boots_and_serves_core_and_fallback_despite_bad_llm_env_and_cards(
    db_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H2 / NFR-05: у disabled некоректні LLM_* і відсутні/пошкоджені картки не ламають старт."""
    corrupt_cards = tmp_path / "broken_cards.json"
    corrupt_cards.write_text("{not valid json", encoding="utf-8")

    for cards_path in (tmp_path / "missing_cards.json", corrupt_cards):
        monkeypatch.setenv("AI_PROVIDER", "disabled")
        monkeypatch.setenv("AI_MODE", "basic")
        monkeypatch.setenv("AI_CARDS_PATH", str(cards_path))
        monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "not-a-number")
        monkeypatch.setenv("LLM_MAX_CALLS", "9999")
        monkeypatch.setenv("LLM_BASE_URL", "http://remote.invalid.example")

        with TestClient(create_app(db_path)) as client:
            assert client.get("/health").status_code == 200
            assert len(client.get("/categories").json()) == 10
            list_resp = client.post("/lists", json={"name": "Базовий"})
            assert list_resp.status_code == 201

            rec_resp = client.post(
                "/recommendations/category",
                json={"name": "Хліб пшеничний нарізний"},
            )
            assert rec_resp.status_code == 200
            body = rec_resp.json()
            assert body["source"] == "rule_based"
            assert body["fallback_used"] is True
            assert body["error_code"] == "disabled"
            assert body["category_id"] == 5
            assert body["retrieved_card_ids"] == []


def test_h2_llm_mode_with_bad_llm_env_boots_core_and_falls_back_on_api11(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """H2: у режимі llm хибні LLM_* не ламають FR-01–FR-08; API-11 дає fallback unavailable."""
    monkeypatch.setenv("AI_PROVIDER", "llm")
    monkeypatch.setenv("AI_MODE", "basic")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "nan")

    with TestClient(create_app(db_path)) as client:
        assert client.get("/health").status_code == 200
        assert client.post("/lists", json={"name": "Список при збої LLM"}).status_code == 201

        rec_resp = client.post(
            "/recommendations/category",
            json={"name": "Молоко коров’яче 2.5%"},
        )
        assert rec_resp.status_code == 200
        body = rec_resp.json()
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "unavailable"
        assert body["category_id"] == 1
        assert body["retrieved_card_ids"] == []


@pytest.mark.parametrize(
    "env_overrides",
    [
        {"AI_PROVIDER": "unknown_provider", "AI_MODE": "basic"},
        {"AI_PROVIDER": "disabled", "AI_MODE": "unknown_mode"},
        {"AI_PROVIDER": "llm", "AI_MODE": "basic", "AI_CARDS_PATH": "MISSING_FILE"},
        {"AI_PROVIDER": "mock", "AI_MODE": "basic", "AI_CARDS_PATH": "CORRUPT_FILE"},
    ],
)
def test_h2_broken_recommendation_subsystem_keeps_core_api_up_and_returns_503_on_api11(
    db_path: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    env_overrides: dict[str, str],
) -> None:
    """H2 / NFR-05: при невідновній помилці підсистеми AI старий API працює, API-11 дає 503."""
    corrupt_file = tmp_path / "corrupt_cards.json"
    corrupt_file.write_text('{"not": "a list"}', encoding="utf-8")

    monkeypatch.delenv("AI_CARDS_PATH", raising=False)
    for key, val in env_overrides.items():
        if val == "MISSING_FILE":
            monkeypatch.setenv(key, str(tmp_path / "does_not_exist.json"))
        elif val == "CORRUPT_FILE":
            monkeypatch.setenv(key, str(corrupt_file))
        else:
            monkeypatch.setenv(key, val)

    with TestClient(create_app(db_path)) as client:
        assert client.get("/health").status_code == 200
        assert len(client.get("/categories").json()) == 10
        list_id = client.post("/lists", json={"name": "Незалежний список"}).json()["id"]
        item_resp = client.post(
            f"/lists/{list_id}/items",
            json={"name": "Гречка", "quantity": 1, "unit": "кг", "category_id": 6},
        )
        assert item_resp.status_code == 201
        assert client.get(f"/lists/{list_id}/statistics").status_code == 200

        # Лише API-11 повертає контрольований 503 без фіктивної рекомендації
        rec_resp = client.post(
            "/recommendations/category",
            json={"name": "Молоко коров’яче"},
        )
        assert rec_resp.status_code == 503
        assert rec_resp.json()["detail"]["code"] == "ai_unavailable"


def test_m1_missing_provider_and_budget_exhausted_do_not_report_cards_as_retrieved() -> None:
    """M1: retrieved_card_ids порожній, якщо виклик провайдера не відбувся до відправлення."""
    cats = _categories_dicts()

    # 1. Basic: відсутній провайдер
    svc_missing = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="basic"),
        provider=None,
    )
    trace_basic = svc_missing.recommend_with_trace("Молоко коров’яче", cats)
    assert trace_basic.selected_card_ids == ("C-01",)
    assert trace_basic.retrieved_card_ids == ()
    assert trace_basic.response.retrieved_card_ids == []
    assert trace_basic.response.error_code == "unavailable"

    # 2. Agent: бюджет 1 вичерпано після кроку 1 (lookup_card), крок 2 не відправлявся
    transport_calls = 0

    def step1_lookup_handler(request: httpx.Request) -> httpx.Response:
        nonlocal transport_calls
        transport_calls += 1
        return httpx.Response(
            200,
            json={"response": '{"action":"lookup_card","card_id":"C-08"}'},
        )

    provider = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        model="test-model",
        timeout_seconds=8.0,
        max_calls=1,
        transport=httpx.MockTransport(step1_lookup_handler),
    )
    svc_agent = RecommendationService(
        config=RecommendationConfig(
            provider="llm",
            mode="agent",
            llm_max_calls=1,
        ),
        provider=provider,
    )
    trace_agent = svc_agent.recommend_with_trace(
        "Кокосове молоко для приготування карі",
        cats,
    )
    assert transport_calls == 1
    assert trace_agent.loaded_card_ids == ("C-08",)
    assert trace_agent.retrieved_card_ids == ()
    assert trace_agent.response.retrieved_card_ids == []
    assert trace_agent.response.fallback_used is True
    assert trace_agent.response.error_code == "unavailable"


def test_m2_http_envelope_size_limit_and_corrupt_envelope_classification() -> None:
    """M2: потокове обмеження HTTP-конверта та чітка класифікація помилок конверта й тексту."""
    cats = _categories_dicts()

    # 1. Занадто великий HTTP-конверт зупиняється під час потокового читання
    stream = _CountingSyncOversizeStream(chunk_size=512, total_chunks=20)
    provider_big = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        max_envelope_bytes=1024,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=stream)),
    )
    svc_big = RecommendationService(
        config=RecommendationConfig(provider="llm", mode="basic"),
        provider=provider_big,
    )
    tr_big = svc_big.recommend_with_trace("Молоко коров’яче", cats)
    assert tr_big.response.fallback_used is True
    assert tr_big.response.error_code == "invalid_output"
    assert stream.chunks_yielded < 20
    assert stream.closed is True

    # 2. Пошкоджений зовнішній JSON або невірне поле response -> invalid_output
    for raw_body in (b"{broken outer json", b'{"other": "field"}', b'{"response": 123}'):
        prov = OllamaProvider(
            base_url="http://127.0.0.1:11434",
            transport=httpx.MockTransport(
                lambda req, body=raw_body: httpx.Response(200, content=body)
            ),
        )
        svc = RecommendationService(
            config=RecommendationConfig(provider="llm", mode="basic"),
            provider=prov,
        )
        tr = svc.recommend_with_trace("Молоко коров’яче", cats)
        assert tr.response.fallback_used is True
        assert tr.response.error_code == "invalid_output"

    # 3. Валідний конверт із межами 4096 і 4097 байт внутрішнього тексту моделі
    inner_base = json.dumps(
        {"status": "suggested", "category_id": 1, "reason": "Молоко."},
        ensure_ascii=False,
    )
    inner_4096 = inner_base + (" " * (MAX_PROVIDER_RESPONSE_BYTES - len(inner_base.encode("utf-8"))))
    inner_4097 = inner_4096 + " "
    assert len(inner_4096.encode("utf-8")) == 4096
    assert len(inner_4097.encode("utf-8")) == 4097

    responses_iter = iter([inner_4096, inner_4097])
    prov_bound = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"response": next(responses_iter)})
        ),
    )
    svc_bound = RecommendationService(
        config=RecommendationConfig(provider="llm", mode="basic"),
        provider=prov_bound,
    )
    tr_4096 = svc_bound.recommend_with_trace("Молоко коров’яче", cats)
    assert tr_4096.response.source == "llm"
    assert tr_4096.response.fallback_used is False

    tr_4097 = svc_bound.recommend_with_trace("Молоко коров’яче", cats)
    assert tr_4097.response.source == "rule_based"
    assert tr_4097.response.fallback_used is True
    assert tr_4097.response.error_code == "invalid_output"


@pytest.mark.parametrize(
    "bad_timeout",
    [float("nan"), float("inf"), float("-inf"), 0.0, -1.0, 8.01, 100.0, True],
)
def test_m3_rejects_invalid_timeout_values(bad_timeout: Any) -> None:
    with pytest.raises(ValueError):
        validate_timeout_seconds(bad_timeout)


@pytest.mark.parametrize("bad_max_calls", [0, -1, 31, 100, True])
def test_m3_rejects_invalid_max_calls(bad_max_calls: Any) -> None:
    with pytest.raises(ValueError):
        validate_max_calls(bad_max_calls)


def test_m3_shared_budget_of_30_enforced_across_instances_and_agent_steps() -> None:
    """M3: спільний CallBudget(30) обмежує виклики між різними примірниками й кроками агента."""
    shared_budget = CallBudget(30)
    http_dispatches = 0
    valid_basic = json.dumps(
        {"status": "suggested", "category_id": 1, "reason": "Ок."},
        ensure_ascii=False,
    )
    step1_lookup = '{"action":"lookup_card","card_id":"C-08"}'
    step2_finish = json.dumps(
        {
            "action": "finish",
            "suggestion": {
                "status": "suggested",
                "category_id": 8,
                "reason": "Ок за карткою.",
            },
        },
        ensure_ascii=False,
    )

    def basic_handler(req: httpx.Request) -> httpx.Response:
        nonlocal http_dispatches
        http_dispatches += 1
        return httpx.Response(200, json={"response": valid_basic})

    agent_seq = iter([step1_lookup, step2_finish] * 2)

    def agent_handler(req: httpx.Request) -> httpx.Response:
        nonlocal http_dispatches
        http_dispatches += 1
        return httpx.Response(200, json={"response": next(agent_seq)})

    prov_a = OllamaProvider(
        budget=shared_budget,
        transport=httpx.MockTransport(basic_handler),
    )
    prov_b = OllamaProvider(
        budget=shared_budget,
        transport=httpx.MockTransport(agent_handler),
    )

    # 28 викликів через перший примірник
    for _ in range(28):
        prov_a.generate("Запит")
    assert shared_budget.calls_made == 28

    # 2 виклики через другий примірник в агентному режимі (разом рівно 30)
    svc_agent = RecommendationService(
        config=RecommendationConfig(provider="llm", mode="agent"),
        provider=prov_b,
    )
    tr_ok = svc_agent.recommend_with_trace(
        "Кокосове молоко для приготування карі",
        _categories_dicts(),
    )
    assert tr_ok.response.fallback_used is False
    assert tr_ok.provider_calls == 2
    assert shared_budget.calls_made == 30
    assert http_dispatches == 30

    # 31-й виклик блокується на будь-якому примірнику ДО мережевого запиту
    with pytest.raises(ProviderBudgetExceededError):
        prov_a.generate("Понад ліміт")
    assert http_dispatches == 30


def test_m4_network_url_policy_https_proxy_and_redirect_restrictions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M4: loopback за замовчуванням, HTTPS для віддаленого ключа, trust_env=False, без редіректів."""
    assert validate_llm_base_url("http://127.0.0.1:11434/") == "http://127.0.0.1:11434"
    assert validate_llm_base_url("http://localhost:11434") == "http://localhost:11434"
    assert validate_llm_base_url("http://[::1]:11434") == "http://[::1]:11434"

    # Віддалений URL заборонений за замовчуванням
    with pytest.raises(ValueError):
        validate_llm_base_url("https://llm.example.com", allow_remote=False)

    # Облікові дані в URL заборонені
    with pytest.raises(ValueError):
        validate_llm_base_url("http://user:pass@127.0.0.1:11434")

    # Віддалений HTTP із API-ключем заборонений навіть при allow_remote=True
    with pytest.raises(ValueError):
        validate_llm_base_url(
            "http://llm.example.com",
            allow_remote=True,
            api_key="SYNTHETIC-KEY",
        )

    # Віддалений HTTPS із API-ключем дозволений при явному allow_remote=True
    assert (
        validate_llm_base_url(
            "https://llm.example.com/",
            allow_remote=True,
            api_key="SYNTHETIC-KEY",
        )
        == "https://llm.example.com"
    )

    # Неявні проксі середовища ігноруються (trust_env=False), редірект 302 не переслідується, ключ не витікає
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    seen_urls: list[str] = []
    secret_key = "SYNTHETIC-SECRET-NO-LEAK-M4"

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        return httpx.Response(
            302,
            headers={"Location": "https://evil.example/steal"},
        )

    provider = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        api_key=secret_key,
        transport=httpx.MockTransport(redirect_handler),
    )
    with pytest.raises(ProviderUnavailableError) as exc_info:
        provider.generate("Тест редіректу")
    assert len(seen_urls) == 1
    assert secret_key not in str(exc_info.value)


def test_l2_needs_clarification_requires_explicit_null_category_id() -> None:
    """L2: відсутнє поле category_id при needs_clarification відхиляється строгою схемою."""
    missing_field = '{"status":"needs_clarification","reason":"Уточніть товар."}'
    with pytest.raises(ValidationError):
        ProviderSuggestion.model_validate_json(missing_field)

    explicit_null = (
        '{"status":"needs_clarification","category_id":null,"reason":"Уточніть товар."}'
    )
    parsed = ProviderSuggestion.model_validate_json(explicit_null)
    assert parsed.status == "needs_clarification"
    assert parsed.category_id is None


def test_m1_mock_llm_direct_async_and_sync_executor_queue_timeout_before_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M1: MockLLM працює через прямий agenerate без executor; при тайм-ауті в черзі
    executor до фактичного старту синхронного провайдера retrieved_card_ids=[] і calls=0."""
    cats = _categories_dicts()

    # 1. MockLLM використовує прямий agenerate навіть якщо asyncio.to_thread заблоковано
    async def _forbid_to_thread(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("MockLLM не повинен використовувати asyncio.to_thread")

    monkeypatch.setattr(asyncio, "to_thread", _forbid_to_thread)
    mock = MockLLM(
        json.dumps(
            {"status": "suggested", "category_id": 1, "reason": "Молочний продукт."},
            ensure_ascii=False,
        )
    )
    svc_mock = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="basic"),
        provider=mock,
    )
    trace_mock = asyncio.run(
        svc_mock.recommend_with_trace_async("Молоко коров’яче 2.5%", cats)
    )
    assert trace_mock.provider_calls == 1
    assert trace_mock.retrieved_card_ids == ("C-01",)
    assert len(mock.prompts) == 1

    # 2. Сторонній синхронний провайдер (без agenerate), що застряг у черзі executor
    class _SyncOnlyProvider:
        def __init__(self, responses: list[str]) -> None:
            self.responses = list(responses)
            self.prompts: list[str] = []

        def generate(
            self,
            prompt: str,
            *,
            json_schema: dict[str, Any] | None = None,
        ) -> str:
            self.prompts.append(prompt)
            return self.responses.pop(0)

    # Симулюємо чергу executor, що затримує запуск довше за тайм-аут
    async def _stalled_to_thread(func: Any, *args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.2)
        return func(*args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", _stalled_to_thread)
    sync_basic = _SyncOnlyProvider(
        ['{"status":"suggested","category_id":1,"reason":"Ок."}']
    )
    svc_basic = RecommendationService(
        config=RecommendationConfig(
            provider="mock",
            mode="basic",
            llm_timeout_seconds=0.05,
        ),
        provider=sync_basic,
    )
    tr_basic = asyncio.run(
        svc_basic.recommend_with_trace_async("Молоко коров’яче 2.5%", cats)
    )
    assert sync_basic.prompts == []
    assert tr_basic.provider_calls == 0
    assert tr_basic.retrieved_card_ids == ()
    assert tr_basic.response.retrieved_card_ids == []
    assert tr_basic.response.error_code == "timeout"
    assert tr_basic.response.fallback_used is True

    # 3. Агентний режим: крок 1 стартує одразу (lookup_card), крок 2 застрягає в черзі executor
    call_idx = 0

    async def _step2_stalled_to_thread(func: Any, *args: Any, **kwargs: Any) -> Any:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 2:
            await asyncio.sleep(0.2)
        return func(*args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", _step2_stalled_to_thread)
    sync_agent = _SyncOnlyProvider(
        [
            '{"action":"lookup_card","card_id":"C-08"}',
            '{"action":"finish","suggestion":{"status":"suggested","category_id":8,"reason":"Ок."}}',
        ]
    )
    svc_agent = RecommendationService(
        config=RecommendationConfig(
            provider="mock",
            mode="agent",
            llm_timeout_seconds=0.05,
        ),
        provider=sync_agent,
    )
    tr_agent = asyncio.run(
        svc_agent.recommend_with_trace_async(
            "Кокосове молоко для приготування карі",
            cats,
        )
    )
    assert len(sync_agent.prompts) == 1
    assert tr_agent.provider_calls == 1
    assert tr_agent.loaded_card_ids == ("C-08",)
    assert tr_agent.retrieved_card_ids == ()
    assert tr_agent.response.retrieved_card_ids == []
    assert tr_agent.response.error_code == "timeout"


def test_m2_compressed_response_content_length_missing_length_and_exact_envelope_boundary() -> None:
    """M2: Accept-Encoding: identity, відхилення gzip до декодування, Content-Length,
    відсутній Content-Length і точні межі зовнішнього конверта."""
    cats = _categories_dicts()
    valid_inner = json.dumps(
        {"status": "suggested", "category_id": 1, "reason": "Молоко."},
        ensure_ascii=False,
    )

    # 1. Стиснута gzip-відповідь відхиляється ДО декодування (sync + async), перевіряється Accept-Encoding
    seen_accept_encoding: list[str] = []
    gz_body = gzip.compress(
        json.dumps({"response": valid_inner}, ensure_ascii=False).encode("utf-8")
    )

    def gz_handler(req: httpx.Request) -> httpx.Response:
        seen_accept_encoding.append(req.headers.get("accept-encoding", ""))
        return httpx.Response(
            200,
            content=gz_body,
            headers={"Content-Encoding": "gzip"},
        )

    prov_gz = OllamaProvider(
        transport=httpx.MockTransport(gz_handler),
        async_transport=httpx.MockTransport(gz_handler),
    )
    svc_gz = RecommendationService(
        config=RecommendationConfig(provider="llm", mode="basic"),
        provider=prov_gz,
    )
    tr_gz_sync = svc_gz.recommend_with_trace("Молоко коров’яче", cats)
    assert tr_gz_sync.response.error_code == "invalid_output"
    assert tr_gz_sync.response.fallback_used is True

    tr_gz_async = asyncio.run(
        svc_gz.recommend_with_trace_async("Молоко коров’яче", cats)
    )
    assert tr_gz_async.response.error_code == "invalid_output"
    assert seen_accept_encoding == ["identity", "identity"]

    # 2. Надмірний Content-Length відхиляється ДО читання будь-якого чанка потоку
    stream_unconsumed = _CountingSyncOversizeStream(chunk_size=128, total_chunks=5)
    prov_cl = OllamaProvider(
        max_envelope_bytes=512,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                stream=stream_unconsumed,
                headers={"Content-Length": "100000"},
            )
        ),
    )
    svc_cl = RecommendationService(
        config=RecommendationConfig(provider="llm", mode="basic"),
        provider=prov_cl,
    )
    tr_cl = svc_cl.recommend_with_trace("Молоко коров’яче", cats)
    assert tr_cl.response.error_code == "invalid_output"
    assert stream_unconsumed.chunks_yielded == 0
    assert stream_unconsumed.closed is True

    # 3. Відсутній Content-Length із валідним потоковим тілом -> успішно
    valid_envelope = json.dumps({"response": valid_inner}, ensure_ascii=False).encode(
        "utf-8"
    )

    class _NoLengthStream(httpx.SyncByteStream):
        def __init__(self, payload: bytes) -> None:
            self._payload = payload

        def __iter__(self) -> Iterator[bytes]:
            yield self._payload[:10]
            yield self._payload[10:]

    prov_no_len = OllamaProvider(
        max_envelope_bytes=512,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, stream=_NoLengthStream(valid_envelope))
        ),
    )
    svc_no_len = RecommendationService(
        config=RecommendationConfig(provider="llm", mode="basic"),
        provider=prov_no_len,
    )
    tr_no_len = svc_no_len.recommend_with_trace("Молоко коров’яче", cats)
    assert tr_no_len.response.source == "llm"
    assert tr_no_len.response.fallback_used is False

    # 4. Точна межа зовнішнього конверта: exact == max_envelope_bytes (OK) і +1 байт (invalid_output)
    exact_limit = len(valid_envelope) + 10
    exact_bytes = valid_envelope + (b" " * 10)
    over_bytes = exact_bytes + b" "
    assert len(exact_bytes) == exact_limit
    assert len(over_bytes) == exact_limit + 1

    seq = iter([exact_bytes, over_bytes])
    prov_edge = OllamaProvider(
        max_envelope_bytes=exact_limit,
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, content=next(seq))
        ),
    )
    svc_edge = RecommendationService(
        config=RecommendationConfig(provider="llm", mode="basic"),
        provider=prov_edge,
    )
    assert svc_edge.recommend_with_trace("Молоко коров’яче", cats).response.fallback_used is False
    tr_over = svc_edge.recommend_with_trace("Молоко коров’яче", cats)
    assert tr_over.response.fallback_used is True
    assert tr_over.response.error_code == "invalid_output"


def test_m3_experiment_budget_context_blocks_31st_call_across_independent_provider_instances() -> None:
    """M3: у межах ExperimentBudgetContext(30) два окремо створені OllamaProvider
    автоматично ділять один бюджет (<= 30 викликів, без 31-го запиту в транспорт)."""
    cats = _categories_dicts()
    transport_hits = 0
    valid_basic = json.dumps(
        {"status": "suggested", "category_id": 1, "reason": "Ок."},
        ensure_ascii=False,
    )
    step1_lookup = '{"action":"lookup_card","card_id":"C-08"}'
    step2_finish = json.dumps(
        {
            "action": "finish",
            "suggestion": {
                "status": "suggested",
                "category_id": 8,
                "reason": "Ок за карткою.",
            },
        },
        ensure_ascii=False,
    )

    def basic_handler(req: httpx.Request) -> httpx.Response:
        nonlocal transport_hits
        transport_hits += 1
        return httpx.Response(200, json={"response": valid_basic})

    agent_seq = iter([step1_lookup, step2_finish])

    def agent_handler(req: httpx.Request) -> httpx.Response:
        nonlocal transport_hits
        transport_hits += 1
        return httpx.Response(200, json={"response": next(agent_seq)})

    with ExperimentBudgetContext(max_calls=30) as exp_ctx:
        # Обидва провайдери створені БЕЗ ручної передачі budget=
        prov1 = OllamaProvider(transport=httpx.MockTransport(basic_handler))
        prov2 = OllamaProvider(transport=httpx.MockTransport(agent_handler))
        assert prov1.budget is exp_ctx.budget
        assert prov2.budget is exp_ctx.budget

        for _ in range(28):
            prov1.generate("Базовий виклик")

        svc_agent = RecommendationService(
            config=RecommendationConfig(provider="llm", mode="agent"),
            provider=prov2,
        )
        tr_agent = svc_agent.recommend_with_trace(
            "Кокосове молоко для приготування карі",
            cats,
        )
        assert tr_agent.response.fallback_used is False
        assert tr_agent.provider_calls == 2
        assert exp_ctx.budget.calls_made == 30
        assert transport_hits == 30

        # 31-й виклик на новому або існуючому примірнику блокується ДО транспорту
        prov3 = OllamaProvider(transport=httpx.MockTransport(basic_handler))
        with pytest.raises(ProviderBudgetExceededError):
            prov3.generate("Спроба 31")
        assert transport_hits == 30

    # Окремий новий експеримент після виходу з контексту отримує чистий бюджет
    with ExperimentBudgetContext(max_calls=2) as exp_ctx2:
        prov_new = exp_ctx2.create_ollama_provider(
            transport=httpx.MockTransport(basic_handler)
        )
        prov_new.generate("Новий експеримент")
        assert exp_ctx2.budget.calls_made == 1


@pytest.mark.parametrize(
    "bad_url,allow_remote",
    [
        ("http://127.0.0.1:badport", False),
        ("http://127.0.0.1:99999", False),
        ("http://127.0.0.1:0", False),
        ("http://127.0.0.1:11434?debug=1", False),
        ("http://127.0.0.1:11434#frag", False),
        ("http://127.0.0.1:11434;param=1", False),
        ("http://127.0.0.1:11434\n", False),
        ("http://remote.example.com", True),  # віддалений HTTP заборонений навіть без ключа
        ("ftp://127.0.0.1:11434", False),
    ],
)
def test_m4_rejects_bad_ports_url_components_and_plaintext_remote_http(
    bad_url: str,
    allow_remote: bool,
) -> None:
    with pytest.raises(ValueError):
        validate_llm_base_url(bad_url, allow_remote=allow_remote)


def test_m4_invalid_port_in_env_degrades_to_http_200_fallback_not_500(
    db_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """M4: некоректний порт у LLM_BASE_URL дає контрольований HTTP 200 fallback, а не 500."""
    assert (
        validate_llm_base_url("https://remote.example.com/", allow_remote=True)
        == "https://remote.example.com"
    )

    monkeypatch.setenv("AI_PROVIDER", "llm")
    monkeypatch.setenv("AI_MODE", "basic")
    monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:badport")

    with TestClient(create_app(db_path)) as client:
        assert client.get("/health").status_code == 200
        resp = client.post(
            "/recommendations/category",
            json={"name": "Молоко коров’яче 2.5%"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "unavailable"
        assert body["category_id"] == 1
        assert body["retrieved_card_ids"] == []

