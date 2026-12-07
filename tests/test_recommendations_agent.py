import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.db import CATEGORIES
from app.main import create_app
from app.recommendations import (
    MAX_PROVIDER_RESPONSE_BYTES,
    MockLLM,
    ProviderUnavailableError,
    RecommendationConfig,
    RecommendationService,
    format_card_for_prompt,
    load_category_cards,
)


def _categories_dicts() -> list[dict[str, Any]]:
    return [
        {"id": cid, "name": name, "description": desc}
        for cid, name, desc in CATEGORIES
    ]


def _seed_and_snapshot(client: TestClient) -> tuple[int, dict[str, Any]]:
    list_resp = client.post("/lists", json={"name": "Агентний контроль"})
    assert list_resp.status_code == 201
    list_id = list_resp.json()["id"]

    item_resp = client.post(
        f"/lists/{list_id}/items",
        json={
            "name": "Яблука свіжі",
            "quantity": 1,
            "unit": "кг",
            "category_id": 3,
        },
    )
    assert item_resp.status_code == 201
    return list_id, {
        "categories": client.get("/categories").json(),
        "lists": client.get("/lists").json(),
        "list_detail": client.get(f"/lists/{list_id}").json(),
        "statistics": client.get(f"/lists/{list_id}/statistics").json(),
    }


def _snapshot(client: TestClient, list_id: int) -> dict[str, Any]:
    return {
        "categories": client.get("/categories").json(),
        "lists": client.get("/lists").json(),
        "list_detail": client.get(f"/lists/{list_id}").json(),
        "statistics": client.get(f"/lists/{list_id}/statistics").json(),
    }


def test_agent_short_path_finish_in_single_call_without_reading_cards(
    db_path: Path,
) -> None:
    cards = {card.card_id: card for card in load_category_cards()}
    mock = MockLLM(
        json.dumps(
            {
                "action": "finish",
                "suggestion": {
                    "status": "suggested",
                    "category_id": 3,
                    "reason": "Яблука належать до свіжих фруктів.",
                },
            },
            ensure_ascii=False,
        )
    )
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock,
    )

    with TestClient(create_app(db_path, recommendation_service=service)) as client:
        list_id, before = _seed_and_snapshot(client)

        resp = client.post(
            "/recommendations/category",
            json={"name": "Яблука свіжі червоні"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "action" not in body
        assert body["status"] == "suggested"
        assert body["category_id"] == 3
        assert body["category_name"] == "Фрукти"
        assert body["source"] == "mock"
        assert body["fallback_used"] is False
        assert body["error_code"] is None
        assert body["needs_review"] is True
        assert body["retrieved_card_ids"] == []
        assert _snapshot(client, list_id) == before

    assert len(mock.prompts) == 1
    assert format_card_for_prompt(cards["C-03"]) not in mock.prompts[0]


def test_agent_tool_path_lookup_card_then_finish_in_two_calls(
    db_path: Path,
) -> None:
    cards = {card.card_id: card for card in load_category_cards()}
    card_c08_text = format_card_for_prompt(cards["C-08"])

    mock = MockLLM(
        '{"action":"lookup_card","card_id":"C-08"}',
        json.dumps(
            {
                "action": "finish",
                "suggestion": {
                    "status": "suggested",
                    "category_id": 8,
                    "reason": "За карткою C-08 кокосове молоко для приготування карі належить до категорії 8.",
                },
            },
            ensure_ascii=False,
        ),
    )
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock,
    )

    with TestClient(create_app(db_path, recommendation_service=service)) as client:
        list_id, before = _seed_and_snapshot(client)

        resp = client.post(
            "/recommendations/category",
            json={"name": "Кокосове молоко для приготування карі"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert "action" not in body
        assert body["status"] == "suggested"
        assert body["category_id"] == 8
        assert body["category_name"] == "Продукти для приготування страв"
        assert body["source"] == "mock"
        assert body["fallback_used"] is False
        assert body["error_code"] is None
        assert body["needs_review"] is True
        assert body["retrieved_card_ids"] == ["C-08"]
        assert _snapshot(client, list_id) == before

    assert len(mock.prompts) == 2
    assert card_c08_text not in mock.prompts[0]
    assert "C-08" in mock.prompts[1]
    assert card_c08_text in mock.prompts[1]


def test_agent_trace_records_actions_calls_and_isolates_state_across_requests() -> None:
    mock = MockLLM(
        '{"action":"lookup_card","card_id":"C-08"}',
        json.dumps(
            {
                "action": "finish",
                "suggestion": {
                    "status": "suggested",
                    "category_id": 8,
                    "reason": "Кулінарне кокосове молоко для карі.",
                },
            },
            ensure_ascii=False,
        ),
        json.dumps(
            {
                "action": "finish",
                "suggestion": {
                    "status": "suggested",
                    "category_id": 3,
                    "reason": "Свіжі яблука.",
                },
            },
            ensure_ascii=False,
        ),
    )
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock,
    )
    cats = _categories_dicts()

    trace1 = service.recommend_with_trace(
        "Кокосове молоко для приготування карі",
        cats,
    )
    assert trace1.actions == ("lookup_card", "finish")
    assert trace1.provider_calls == 2
    assert trace1.retrieved_card_ids == ("C-08",)
    assert trace1.raw_valid is True

    trace2 = service.recommend_with_trace("Яблука свіжі червоні", cats)
    assert trace2.actions == ("finish",)
    assert trace2.provider_calls == 1
    assert trace2.retrieved_card_ids == ()
    assert trace2.raw_valid is True


def test_agent_rejects_second_lookup_card_without_third_call_and_falls_back(
    db_path: Path,
) -> None:
    mock = MockLLM(
        '{"action":"lookup_card","card_id":"C-08"}',
        '{"action":"lookup_card","card_id":"C-07"}',
    )
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock,
    )
    cats = _categories_dicts()

    trace = service.recommend_with_trace(
        "Кокосове молоко для приготування карі",
        cats,
    )
    assert trace.provider_calls == 2
    assert len(mock.prompts) == 2
    assert trace.actions == ("lookup_card",)
    assert trace.retrieved_card_ids == ("C-08",)
    assert trace.raw_valid is False
    assert trace.response.source == "rule_based"
    assert trace.response.fallback_used is True
    assert trace.response.error_code == "invalid_output"
    assert trace.response.category_id == 8


@pytest.mark.parametrize(
    "bad_first_step",
    [
        '{"action":"delete_database"}',
        '{"action":"read_file","path":".env"}',
        '{"action":"lookup_card","card_id":"C-99"}',
        '{"action":"lookup_card","card_id":"../.env"}',
        '{"action":"lookup_card","card_id":8}',
        '{"action":"lookup_card"}',
        '{"action":"lookup_card","card_id":"C-08","extra":"forbidden"}',
        '{"action":"finish","suggestion":{"status":"suggested","category_id":true,"reason":"Bad bool"}}',
        "Не JSON",
        "{" + ("а" * (MAX_PROVIDER_RESPONSE_BYTES // 2 + 1)),
    ],
)
def test_agent_rejects_disallowed_actions_invalid_card_ids_and_oversized_step1(
    db_path: Path,
    bad_first_step: str,
) -> None:
    mock = MockLLM(bad_first_step)
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock,
    )
    with TestClient(create_app(db_path, recommendation_service=service)) as client:
        list_id, before = _seed_and_snapshot(client)

        resp = client.post(
            "/recommendations/category",
            json={"name": "Хліб пшеничний нарізний"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["category_id"] == 5
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "invalid_output"
        assert body["retrieved_card_ids"] == []
        assert _snapshot(client, list_id) == before

    assert len(mock.prompts) == 1


def test_agent_timeout_and_unavailable_after_card_lookup_fallback(
    db_path: Path,
) -> None:
    mock_timeout = MockLLM(
        '{"action":"lookup_card","card_id":"C-08"}',
        TimeoutError("step 2 timeout"),
    )
    service_timeout = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock_timeout,
    )
    with TestClient(
        create_app(db_path, recommendation_service=service_timeout)
    ) as client:
        list_id, before = _seed_and_snapshot(client)

        resp = client.post(
            "/recommendations/category",
            json={"name": "Кокосове молоко для приготування карі"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["category_id"] == 8
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "timeout"
        assert body["retrieved_card_ids"] == ["C-08"]
        assert _snapshot(client, list_id) == before

    assert len(mock_timeout.prompts) == 2

    mock_unavail = MockLLM(
        '{"action":"lookup_card","card_id":"C-08"}',
        ProviderUnavailableError("step 2 unavailable"),
    )
    service_unavail = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock_unavail,
    )
    trace = service_unavail.recommend_with_trace(
        "Кокосове молоко для приготування карі",
        _categories_dicts(),
    )
    assert trace.provider_calls == 2
    assert trace.response.error_code == "unavailable"
    assert trace.response.fallback_used is True
    assert trace.retrieved_card_ids == ("C-08",)


def test_agent_disabled_mode_makes_zero_provider_calls(db_path: Path) -> None:
    mock = MockLLM('{"action":"lookup_card","card_id":"C-01"}')
    service = RecommendationService(
        config=RecommendationConfig(provider="disabled", mode="agent"),
        provider=mock,
    )
    with TestClient(create_app(db_path, recommendation_service=service)) as client:
        resp = client.post(
            "/recommendations/category",
            json={"name": "Молоко коров’яче 2.5%"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["category_id"] == 1
        assert body["source"] == "rule_based"
        assert body["fallback_used"] is True
        assert body["error_code"] == "disabled"
        assert body["retrieved_card_ids"] == []

    assert len(mock.prompts) == 0


def test_agent_oversized_step2_response_rejected_before_json_parse() -> None:
    oversized_step2 = "{" + ("б" * (MAX_PROVIDER_RESPONSE_BYTES // 2 + 1))
    assert len(oversized_step2.encode("utf-8")) > MAX_PROVIDER_RESPONSE_BYTES

    mock = MockLLM(
        '{"action":"lookup_card","card_id":"C-08"}',
        oversized_step2,
    )
    service = RecommendationService(
        config=RecommendationConfig(provider="mock", mode="agent"),
        provider=mock,
    )
    trace = service.recommend_with_trace(
        "Кокосове молоко для приготування карі",
        _categories_dicts(),
    )
    assert trace.provider_calls == 2
    assert trace.response.source == "rule_based"
    assert trace.response.fallback_used is True
    assert trace.response.error_code == "invalid_output"
    assert trace.retrieved_card_ids == ("C-08",)
