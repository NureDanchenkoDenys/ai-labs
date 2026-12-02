
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def test_data_persists_after_application_restart(
    db_path: Path,
) -> None:
    """NFR-02: дані зберігаються після повторної ініціалізації застосунку."""

    with TestClient(create_app(db_path)) as client:
        list_response = client.post(
            "/lists",
            json={"name": "Покупки на тиждень"},
        )
        assert list_response.status_code == 201
        created_list = list_response.json()
        list_id = created_list["id"]

        item_response = client.post(
            f"/lists/{list_id}/items",
            json={
                "name": "Молоко",
                "quantity": 2,
                "unit": "л",
                "category_id": 1,
            },
        )
        assert item_response.status_code == 201
        created_item = item_response.json()
        item_id = created_item["id"]
        assert created_item["is_purchased"] is False

        purchase_response = client.patch(
            f"/lists/{list_id}/items/{item_id}/purchase",
            json={"is_purchased": True},
        )
        assert purchase_response.status_code == 200

        expected_item = {
            **created_item,
            "is_purchased": True,
        }
        assert purchase_response.json() == expected_item

        before_response = client.get(f"/lists/{list_id}")
        assert before_response.status_code == 200
        before_restart = before_response.json()

        assert before_restart == {
            **created_list,
            "items": [expected_item],
        }

        categories_response = client.get("/categories")
        assert categories_response.status_code == 200
        categories_before = categories_response.json()

    assert db_path.is_file()

    with TestClient(create_app(db_path)) as restarted_client:
        health_response = restarted_client.get("/health")
        assert health_response.status_code == 200
        assert health_response.json() == {"status": "ok"}

        after_response = restarted_client.get(f"/lists/{list_id}")
        assert after_response.status_code == 200
        assert after_response.json() == before_restart

        categories_response = restarted_client.get("/categories")
        assert categories_response.status_code == 200
        assert categories_response.json() == categories_before


def test_rejected_patch_preserves_item_and_statistics(
    client: TestClient,
) -> None:
    """AC-04-05, BR-03, BR-05: некоректний PATCH не змінює дані."""

    list_response = client.post(
        "/lists",
        json={"name": "Овочі та фрукти"},
    )
    assert list_response.status_code == 201
    list_id = list_response.json()["id"]

    list_url = f"/lists/{list_id}"
    statistics_url = f"{list_url}/statistics"

    item_response = client.post(
        f"{list_url}/items",
        json={
            "name": "Яблука",
            "quantity": 0.5,
            "unit": "кг",
            "category_id": 3,
        },
    )
    assert item_response.status_code == 201
    original_item = item_response.json()
    item_id = original_item["id"]

    before_list_response = client.get(list_url)
    assert before_list_response.status_code == 200
    before_list = before_list_response.json()
    assert before_list["items"] == [original_item]

    before_statistics_response = client.get(statistics_url)
    assert before_statistics_response.status_code == 200
    before_statistics = before_statistics_response.json()

    assert before_statistics["total_items"] == 1
    assert before_statistics["purchased_items"] == 0
    assert before_statistics["unpurchased_items"] == 1

    categories = {
        category["category_id"]: category
        for category in before_statistics["categories"]
    }
    assert len(categories) == 10
    assert categories[3]["total_items"] == 1
    assert categories[2]["total_items"] == 0

    patch_response = client.patch(
        f"{list_url}/items/{item_id}",
        json={
            "name": "Морква",
            "category_id": 2,
            "unit": "шт",
        },
    )

    assert patch_response.status_code == 422
    detail = patch_response.json()["detail"]
    assert detail["code"] == "validation_error"
    assert detail["message"]
    assert any(
        field["field"] == "body.unit"
        for field in detail["fields"]
    )

    after_list_response = client.get(list_url)
    assert after_list_response.status_code == 200
    assert after_list_response.json() == before_list
    assert after_list_response.json()["items"] == [original_item]

    after_statistics_response = client.get(statistics_url)
    assert after_statistics_response.status_code == 200
    assert after_statistics_response.json() == before_statistics
