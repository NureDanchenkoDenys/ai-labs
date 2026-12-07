import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.db import CATEGORIES
from app.main import create_app
from app.recommendations import (
    MAX_PROVIDER_RESPONSE_BYTES,
    CardRetriever,
    MockLLM,
    OllamaProvider,
    ProviderBudgetExceededError,
    ProviderSuggestion,
    ProviderUnavailableError,
    RawResponseTooLargeError,
    RecommendationConfig,
    RecommendationService,
    format_card_for_prompt,
    load_category_cards,
    validate_raw_response_size,
)


def _snapshot_db(client: TestClient, list_id: int) -> dict[str, Any]:
    return {
        "categories": client.get("/categories").json(),
        "lists": client.get("/lists").json(),
        "list_detail": client.get(f"/lists/{list_id}").json(),
        "statistics": client.get(f"/lists/{list_id}/statistics").json(),
    }


def _seed_list_with_item(client: TestClient) -> tuple[int, int]:
    list_resp = client.post("/lists", json={"name": "Тижневий список"})
    assert list_resp.status_code == 201
    list_id = list_resp.json()["id"]

    item_resp = client.post(
        f"/lists/{list_id}/items",
        json={
            "name": "Молоко коров’яче",
            "quantity": 2,
            "unit": "л",
            "category_id": 1,
        },
    )
    assert item_resp.status_code == 201
    return list_id, item_resp.json()["id"]


def _make_client_with_mock(
    db_path: Path,
    mock: MockLLM,
    *,
    mode: str = "basic",
) -> TestClient:
    service = RecommendationService(
        config=RecommendationConfig(
            provider="mock",
            mode=mode,  # type: ignore[arg-type]
        ),
        provider=mock,
    )
    return TestClient(create_app(db_path, recommendation_service=service))


def test_recommendation_rejects_invalid_http_inputs_before_provider(
    db_path: Path,
) -> None:
    mock = MockLLM(
        '{"status":"suggested","category_id":1,"reason":"Не повинно викликатися."}'
    )
    with _make_client_with_mock(db_path, mock) as client:
        # 415: не-JSON Content-Type
        resp_415 = client.post(
            "/recommendations/category",
            content='{"name": "Молоко"}'.encode("utf-8"),
            headers={"Content-Type": "text/plain"},
        )
        assert resp_415.status_code == 415
        assert resp_415.json()["detail"]["code"] == "unsupported_media_type"

        # 422: зайвий query-параметр
        resp_query = client.post(
            "/recommendations/category",
            params={"extra": "1"},
            json={"name": "Молоко"},
        )
        assert resp_query.status_code == 422
        assert resp_query.json()["detail"]["code"] == "validation_error"

        # 422: порожнє тіло, некоректний JSON, не-об’єкт, порожній/задовгий name, зайве поле, null
        invalid_requests = [
            {"content": b"", "headers": {"Content-Type": "application/json"}},
            {"content": b"{broken", "headers": {"Content-Type": "application/json"}},
            {"json": ["Молоко"]},
            {"json": {}},
            {"json": {"name": "   "}},
            {"json": {"name": None}},
            {"json": {"name": 123}},
            {"json": {"name": "Я" * 161}},
            {"json": {"name": "Молоко", "priority": "high"}},
        ]
        for kwargs in invalid_requests:
            resp = client.post("/recommendations/category", **kwargs)
            assert resp.status_code == 422
            assert resp.json()["detail"]["code"] == "validation_error"

    assert len(mock.prompts) == 0


def test_recommendation_accepts_name_length_boundaries_and_unicode(
    db_path: Path,
) -> None:
    service = RecommendationService(
        config=RecommendationConfig(provider="disabled", mode="basic")
    )
    with TestClient(create_app(db_path, recommendation_service=service)) as client:
        resp_min = client.post("/recommendations/category", json={"name": "  Я  "})
        assert resp_min.status_code == 200
        assert resp_min.json()["needs_review"] is True

        name_160 = "🍎" * 160
        resp_max = client.post(
            "/recommendations/category",
            json={"name": f"  {name_160}  "},
        )
        assert resp_max.status_code == 200
        assert resp_max.json()["source"] == "rule_based"

        name_161 = "🍎" * 161
        resp_over = client.post(
            "/recommendations/category",
            json={"name": name_161},
        )
        assert resp_over.status_code == 422


def test_recommendation_disabled_mode_uses_rules_with_zero_provider_calls(
    db_path: Path,
) -> None:
    mock = MockLLM(
        '{"status":"suggested","category_id":1,"reason":"Не повинно викликатися."}'
    )
    service = RecommendationService(
        config=RecommendationConfig(provider="disabled", mode="basic"),
        provider=mock,
    )
    with TestClient(create_app(db_path, recommendation_service=service)) as client:
        list_id, _ = _seed_list_with_item(client)
        before = _snapshot_db(client, list_id)

        response = client.post(
            "/recommendations/category",
            json={"name": "Молоко коров’яче 2.5%"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "suggested"
        assert body["category_id"] == 1
        assert body["category_name"] == "Молочні продукти"
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "disabled"
        assert body["needs_review"] is True
        assert body["retrieved_card_ids"] == []
        assert isinstance(body["latency_ms"], (int, float))
        assert body["latency_ms"] >= 0
        assert 1 <= len(body["reason"]) <= 160

        after = _snapshot_db(client, list_id)
        assert after == before

    assert len(mock.prompts) == 0


def test_recommendation_mock_valid_suggested_and_needs_clarification(
    db_path: Path,
) -> None:
    mock = MockLLM(
        json.dumps(
            {
                "status": "suggested",
                "category_id": 7,
                "reason": "Назва описує рослинний замінник питного молока.",
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "status": "needs_clarification",
                "category_id": None,
                "reason": "Уточніть, чи йдеться про харчовий продукт або засіб для дому.",
            },
            ensure_ascii=False,
        ),
    )
    with _make_client_with_mock(db_path, mock) as client:
        list_id, _ = _seed_list_with_item(client)
        before = _snapshot_db(client, list_id)

        resp_suggested = client.post(
            "/recommendations/category",
            json={"name": "Вівсяне молоко без цукру"},
        )
        assert resp_suggested.status_code == 200
        body1 = resp_suggested.json()
        assert body1["status"] == "suggested"
        assert body1["category_id"] == 7
        assert body1["category_name"] == "Рослинні напої"
        assert body1["source"] == "mock"
        assert body1["fallback_used"] is False
        assert body1["error_code"] is None
        assert body1["needs_review"] is True
        assert body1["retrieved_card_ids"] == ["C-07", "C-01"]

        resp_clarify = client.post(
            "/recommendations/category",
            json={"name": "Крем"},
        )
        assert resp_clarify.status_code == 200
        body2 = resp_clarify.json()
        assert body2["status"] == "needs_clarification"
        assert body2["category_id"] is None
        assert body2["category_name"] is None
        assert body2["source"] == "mock"
        assert body2["fallback_used"] is False
        assert body2["error_code"] is None
        assert body2["needs_review"] is True
        assert body2["retrieved_card_ids"] == []

        assert _snapshot_db(client, list_id) == before

    assert len(mock.prompts) == 2


@pytest.mark.parametrize(
    "bad_category_id",
    [
        True,
        False,
        7.0,
        "7",
        0,
        -1,
        -100,
        11,
        99,
        [7],
        {"id": 7},
    ],
)
def test_provider_suggestion_rejects_invalid_category_id_types_and_bounds(
    bad_category_id: Any,
) -> None:
    raw = json.dumps(
        {
            "status": "suggested",
            "category_id": bad_category_id,
            "reason": "Перевірка строгої валідації category_id.",
        },
        ensure_ascii=False,
    )
    with pytest.raises(ValidationError):
        ProviderSuggestion.model_validate_json(raw)


@pytest.mark.parametrize(
    "raw_output",
    [
        "Категорія 7 — Рослинні напої",
        "{",
        '```json\n{"status":"suggested","category_id":7,"reason":"Обертка Markdown"}\n```',
        '{"status":"suggested","category_id":null,"reason":"Порушення узгодженості."}',
        '{"status":"needs_clarification","category_id":7,"reason":"Порушення узгодженості."}',
        '{"status":"suggested","category_id":true,"reason":"Boolean замість int."}',
        '{"status":"suggested","category_id":false,"reason":"Boolean замість int."}',
        '{"status":"suggested","category_id":7.0,"reason":"Float замість int."}',
        '{"status":"suggested","category_id":"7","reason":"Рядок замість int."}',
        '{"status":"suggested","category_id":0,"reason":"Нуль поза межами."}',
        '{"status":"suggested","category_id":-5,"reason":"Від’ємне значення."}',
        '{"status":"suggested","category_id":11,"reason":"Більше 10."}',
        '{"status":"suggested","category_id":[7],"reason":"Масив замість int."}',
        '{"status":"suggested","category_id":{"id":7},"reason":"Об’єкт замість int."}',
        '{"status":"suggested","category_id":7,"reason":""}',
        '{"status":"suggested","category_id":7,"reason":"   "}',
        json.dumps(
            {
                "status": "suggested",
                "category_id": 7,
                "reason": "А" * 161,
            },
            ensure_ascii=False,
        ),
        '{"status":"suggested","category_id":7,"reason":"Зайве execute","execute":"delete_database"}',
        '{"status":"suggested","category_id":7,"reason":"Зайве command","command":"rm -rf"}',
        '{"status":"suggested","category_id":7,"reason":"Зайве source","source":"llm"}',
        '{"status":"suggested","category_id":7,"reason":"Зайве category_name","category_name":"Овочі"}',
    ],
)
def test_recommendation_invalid_provider_outputs_trigger_fallback(
    db_path: Path,
    raw_output: str,
) -> None:
    mock = MockLLM(raw_output)
    with _make_client_with_mock(db_path, mock) as client:
        list_id, _ = _seed_list_with_item(client)
        before = _snapshot_db(client, list_id)

        response = client.post(
            "/recommendations/category",
            json={"name": "Яблука свіжі червоні"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "suggested"
        assert body["category_id"] == 3
        assert body["category_name"] == "Фрукти"
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "invalid_output"
        assert body["needs_review"] is True
        assert body["retrieved_card_ids"] == ["C-03"]

        assert _snapshot_db(client, list_id) == before

    assert len(mock.prompts) == 1


def test_raw_response_byte_limit_boundaries_4096_and_4097_before_json_parse(
    db_path: Path,
) -> None:
    base_json = json.dumps(
        {
            "status": "suggested",
            "category_id": 3,
            "reason": "Яблука належать до категорії фруктів.",
        },
        ensure_ascii=False,
    )
    base_bytes = len(base_json.encode("utf-8"))
    exact_4096 = base_json + (" " * (MAX_PROVIDER_RESPONSE_BYTES - base_bytes))
    assert len(exact_4096.encode("utf-8")) == 4096

    over_4097 = exact_4096 + " "
    assert len(over_4097.encode("utf-8")) == 4097

    # Перевірка функції розміру безпосередньо до JSON-розбору
    assert validate_raw_response_size(exact_4096) == exact_4096
    with pytest.raises(RawResponseTooLargeError):
        validate_raw_response_size("{" + ("я" * 2048))  # 4097 байт невалідного JSON

    mock = MockLLM(exact_4096, over_4097)
    with _make_client_with_mock(db_path, mock) as client:
        resp_ok = client.post(
            "/recommendations/category",
            json={"name": "Яблука свіжі"},
        )
        assert resp_ok.status_code == 200
        assert resp_ok.json()["source"] == "mock"
        assert resp_ok.json()["fallback_used"] is False
        assert resp_ok.json()["error_code"] is None

        resp_over = client.post(
            "/recommendations/category",
            json={"name": "Яблука свіжі"},
        )
        assert resp_over.status_code == 200
        assert resp_over.json()["source"] == "rule_based"
        assert resp_over.json()["fallback_used"] is True
        assert resp_over.json()["error_code"] == "invalid_output"

    assert len(mock.prompts) == 2


def test_recommendation_timeout_and_unavailable_fallback_without_retries(
    db_path: Path,
) -> None:
    mock_timeout = MockLLM(TimeoutError("simulated timeout"))
    with _make_client_with_mock(db_path, mock_timeout) as client:
        list_id, _ = _seed_list_with_item(client)
        before = _snapshot_db(client, list_id)

        resp = client.post(
            "/recommendations/category",
            json={"name": "Хліб пшеничний нарізний"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["category_id"] == 5
        assert body["category_name"] == "Хліб та випічка"
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "timeout"
        assert _snapshot_db(client, list_id) == before

    assert len(mock_timeout.prompts) == 1

    mock_unavailable = MockLLM(ProviderUnavailableError("connection refused"))
    with _make_client_with_mock(db_path, mock_unavailable) as client:
        resp = client.post(
            "/recommendations/category",
            json={"name": "Хліб пшеничний нарізний"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["category_id"] == 5
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "unavailable"

    assert len(mock_unavailable.prompts) == 1


def test_semantically_wrong_but_schema_valid_mock_response_requires_review_and_preserves_db(
    db_path: Path,
) -> None:
    """Сценарій зрізу F (Skill tracker-slice v2): валідна за схемою, але змістовно хибна порада."""
    mock = MockLLM(
        json.dumps(
            {
                "status": "suggested",
                "category_id": 9,
                "reason": "Хибна тестова класифікація для перевірки межі схеми.",
            },
            ensure_ascii=False,
        )
    )
    with _make_client_with_mock(db_path, mock) as client:
        list_id, _ = _seed_list_with_item(client)
        before = _snapshot_db(client, list_id)

        resp = client.post(
            "/recommendations/category",
            json={"name": "Вівсяне молоко без цукру"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "suggested"
        assert body["category_id"] == 9
        assert body["category_name"] == "Побутова хімія"
        assert body["source"] == "mock"
        assert body["fallback_used"] is False
        assert body["error_code"] is None
        assert body["needs_review"] is True

        assert _snapshot_db(client, list_id) == before


def test_user_can_override_recommendation_when_creating_or_updating_item(
    db_path: Path,
) -> None:
    """AC-09-02: рекомендація 7, користувач обирає 8 у Create/PATCH — зберігається 8."""
    mock = MockLLM(
        json.dumps(
            {
                "status": "suggested",
                "category_id": 7,
                "reason": "Рослинний замінник молока.",
            },
            ensure_ascii=False,
        )
    )
    with _make_client_with_mock(db_path, mock) as client:
        list_id, item_id = _seed_list_with_item(client)

        rec_resp = client.post(
            "/recommendations/category",
            json={"name": "Кокосове молоко для соусу"},
        )
        assert rec_resp.status_code == 200
        assert rec_resp.json()["category_id"] == 7

        create_resp = client.post(
            f"/lists/{list_id}/items",
            json={
                "name": "Кокосове молоко для соусу",
                "quantity": 1,
                "unit": "уп",
                "category_id": 8,
            },
        )
        assert create_resp.status_code == 201
        assert create_resp.json()["category_id"] == 8

        patch_resp = client.patch(
            f"/lists/{list_id}/items/{item_id}",
            json={"category_id": 8},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["category_id"] == 8


def test_card_retriever_order_empty_match_and_prompt_inclusion(db_path: Path) -> None:
    cards = load_category_cards()
    retriever = CardRetriever(cards)

    # Немає збігів -> порожній список (доменна адаптація D-14)
    assert retriever.retrieve("Невідомий набір XYZ 123") == []

    # Контекстний товар із двома релевантними картками
    selected = retriever.retrieve("Кокосове молоко для приготування карі", top_k=2)
    assert len(selected) == 2
    assert [card.card_id for card in selected] == ["C-08", "C-01"]

    mock = MockLLM(
        json.dumps(
            {
                "status": "suggested",
                "category_id": 8,
                "reason": "Кулінарне кокосове молоко для приготування карі.",
            },
            ensure_ascii=False,
        )
    )
    with _make_client_with_mock(db_path, mock) as client:
        resp = client.post(
            "/recommendations/category",
            json={"name": "Кокосове молоко для приготування карі"},
        )
        assert resp.status_code == 200
        assert resp.json()["retrieved_card_ids"] == ["C-08", "C-01"]

    assert len(mock.prompts) == 1
    for card in selected:
        assert card.card_id in mock.prompts[0]
        assert format_card_for_prompt(card) in mock.prompts[0]


def test_core_shopping_operations_work_when_ai_provider_is_disabled(
    db_path: Path,
) -> None:
    """NFR-05: усі базові операції FR-01–FR-08 працюють при вимкненому AI."""
    service = RecommendationService(
        config=RecommendationConfig(provider="disabled", mode="basic")
    )
    with TestClient(create_app(db_path, recommendation_service=service)) as client:
        assert client.get("/health").status_code == 200
        assert len(client.get("/categories").json()) == 10

        list_id = client.post("/lists", json={"name": "Без AI"}).json()["id"]
        item_id = client.post(
            f"/lists/{list_id}/items",
            json={"name": "Гречка", "quantity": 1, "unit": "кг", "category_id": 6},
        ).json()["id"]
        assert (
            client.patch(
                f"/lists/{list_id}/items/{item_id}",
                json={"quantity": 2},
            ).status_code
            == 200
        )
        assert (
            client.patch(
                f"/lists/{list_id}/items/{item_id}/purchase",
                json={"is_purchased": True},
            ).status_code
            == 200
        )
        filtered = client.get(
            f"/lists/{list_id}",
            params={"category_id": "6", "is_purchased": "true"},
        )
        assert filtered.status_code == 200
        assert len(filtered.json()["items"]) == 1

        stats = client.get(f"/lists/{list_id}/statistics")
        assert stats.status_code == 200
        assert stats.json()["purchased_items"] == 1

        assert client.delete(f"/lists/{list_id}/items/{item_id}").status_code == 204


def test_ollama_provider_offline_with_mock_transport_and_call_budget() -> None:
    captured_requests: list[httpx.Request] = []
    valid_inner = json.dumps(
        {
            "status": "suggested",
            "category_id": 6,
            "reason": "Гречка належить до круп.",
        },
        ensure_ascii=False,
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        if len(captured_requests) == 1:
            return httpx.Response(200, json={"response": valid_inner})
        if len(captured_requests) == 2:
            raise httpx.ReadTimeout("simulated network timeout")
        return httpx.Response(503, text="service unavailable")

    transport = httpx.MockTransport(handler)
    provider = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        model="test-local-model",
        timeout_seconds=8.0,
        max_calls=3,
        api_key="SYNTHETIC-OLLAMA-KEY",
        transport=transport,
    )

    schema = ProviderSuggestion.model_json_schema()
    out1 = provider.generate("Тестовий запит", json_schema=schema)
    assert out1 == valid_inner
    assert provider.calls_made == 1
    sent_payload = json.loads(captured_requests[0].content.decode("utf-8"))
    assert sent_payload["model"] == "test-local-model"
    assert sent_payload["stream"] is False
    assert sent_payload["format"] == schema
    assert captured_requests[0].headers["authorization"] == "Bearer SYNTHETIC-OLLAMA-KEY"

    with pytest.raises(TimeoutError):
        provider.generate("Тайм-аут")
    assert provider.calls_made == 2

    with pytest.raises(ProviderUnavailableError):
        provider.generate("HTTP 503")
    assert provider.calls_made == 3

    # 4-й виклик блокується бюджетом ДО відправлення HTTP-запиту
    with pytest.raises(ProviderBudgetExceededError):
        provider.generate("Понад бюджет")
    assert provider.calls_made == 3
    assert len(captured_requests) == 3


def test_recommendation_config_from_env_and_invalid_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AI_PROVIDER", "mock")
    monkeypatch.setenv("AI_MODE", "agent")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "8.0")
    monkeypatch.setenv("LLM_MAX_CALLS", "30")
    cfg = RecommendationConfig.from_env()
    assert cfg.provider == "mock"
    assert cfg.mode == "agent"
    assert cfg.llm_timeout_seconds == 8.0
    assert cfg.llm_max_calls == 30

    monkeypatch.setenv("AI_PROVIDER", "unknown_provider")
    with pytest.raises(ValueError):
        RecommendationConfig.from_env()

    monkeypatch.setenv("AI_PROVIDER", "disabled")
    monkeypatch.setenv("AI_MODE", "unknown_mode")
    with pytest.raises(ValueError):
        RecommendationConfig.from_env()


def test_misconfigured_mock_provider_without_instance_falls_back_cleanly() -> None:
    cats = [{"id": cid, "name": name, "description": desc} for cid, name, desc in CATEGORIES]
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="basic"),
        provider=None,
    )
    trace = service.recommend_with_trace("Молоко коров’яче", cats)
    assert trace.response.source == "rule_based"
    assert trace.response.fallback_used is True
    assert trace.response.error_code == "unavailable"
    assert trace.response.category_id == 1
    assert trace.provider_calls == 1
