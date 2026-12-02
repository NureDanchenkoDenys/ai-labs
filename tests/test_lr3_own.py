
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app


def test_deleted_item_stays_deleted_after_restart(
    db_path: Path,
) -> None:
    """FR-05, NFR-02: видалена позиція не відновлюється."""

    with TestClient(create_app(db_path)) as client:
        list_response = client.post(
            "/lists",
            json={"name": "Покупки на вихідні"},
        )
        assert list_response.status_code == 201
        created_list = list_response.json()
        list_id = created_list["id"]

        list_url = f"/lists/{list_id}"
        items_url = f"{list_url}/items"

        first_response = client.post(
            items_url,
            json={
                "name": "Молоко",
                "quantity": 2,
                "unit": "л",
                "category_id": 1,
            },
        )
        assert first_response.status_code == 201
        first_item = first_response.json()

        second_response = client.post(
            items_url,
            json={
                "name": "Яблука",
                "quantity": 1,
                "unit": "кг",
                "category_id": 3,
            },
        )
        assert second_response.status_code == 201
        second_item = second_response.json()

        initial_response = client.get(list_url)
        assert initial_response.status_code == 200
        assert len(initial_response.json()["items"]) == 2

        delete_response = client.delete(
            f"{items_url}/{first_item['id']}"
        )
        assert delete_response.status_code == 204
        assert delete_response.content == b""

        before_restart_response = client.get(list_url)
        assert before_restart_response.status_code == 200
        before_restart = before_restart_response.json()

        assert before_restart == {
            **created_list,
            "items": [second_item],
        }

        statistics_response = client.get(
            f"{list_url}/statistics"
        )
        assert statistics_response.status_code == 200
        statistics_before = statistics_response.json()
        assert statistics_before["total_items"] == 1

    assert db_path.is_file()

    with TestClient(create_app(db_path)) as restarted_client:
        after_restart_response = restarted_client.get(list_url)
        assert after_restart_response.status_code == 200
        assert after_restart_response.json() == before_restart

        remaining_items = after_restart_response.json()["items"]
        assert len(remaining_items) == 1
        assert remaining_items[0] == second_item
        assert all(
            item["id"] != first_item["id"]
            for item in remaining_items
        )

        statistics_response = restarted_client.get(
            f"{list_url}/statistics"
        )
        assert statistics_response.status_code == 200
        assert statistics_response.json() == statistics_before


def test_wrong_list_patch_preserves_both_lists_and_statistics(
    client: TestClient,
) -> None:
    """AC-04-04, BR-01, BR-03, BR-05: ізоляція списків."""

    first_list_response = client.post(
        "/lists",
        json={"name": "Перший список"},
    )
    assert first_list_response.status_code == 201
    first_list_id = first_list_response.json()["id"]

    second_list_response = client.post(
        "/lists",
        json={"name": "Другий список"},
    )
    assert second_list_response.status_code == 201
    second_list_id = second_list_response.json()["id"]

    assert first_list_id != second_list_id

    first_url = f"/lists/{first_list_id}"
    second_url = f"/lists/{second_list_id}"

    first_item_response = client.post(
        f"{first_url}/items",
        json={
            "name": "Молоко",
            "quantity": 2,
            "unit": "л",
            "category_id": 1,
        },
    )
    assert first_item_response.status_code == 201
    first_item = first_item_response.json()

    second_item_response = client.post(
        f"{second_url}/items",
        json={
            "name": "Морква",
            "quantity": 1,
            "unit": "кг",
            "category_id": 2,
        },
    )
    assert second_item_response.status_code == 201
    second_item = second_item_response.json()

    assert first_item["id"] != second_item["id"]
    assert first_item["list_id"] == first_list_id
    assert second_item["list_id"] == second_list_id

    first_before_response = client.get(first_url)
    second_before_response = client.get(second_url)

    assert first_before_response.status_code == 200
    assert second_before_response.status_code == 200

    first_before = first_before_response.json()
    second_before = second_before_response.json()

    assert first_before["items"] == [first_item]
    assert second_before["items"] == [second_item]

    first_stats_response = client.get(
        f"{first_url}/statistics"
    )
    second_stats_response = client.get(
        f"{second_url}/statistics"
    )

    assert first_stats_response.status_code == 200
    assert second_stats_response.status_code == 200

    first_stats_before = first_stats_response.json()
    second_stats_before = second_stats_response.json()

    assert first_stats_before["total_items"] == 1
    assert second_stats_before["total_items"] == 1

    patch_response = client.patch(
        f"{second_url}/items/{first_item['id']}",
        json={
            "name": "Змінена назва",
            "quantity": 3,
            "category_id": 2,
        },
    )

    assert patch_response.status_code == 404
    detail = patch_response.json()["detail"]
    assert detail["code"] == "item_not_found"
    assert detail["fields"] == []

    first_after_response = client.get(first_url)
    second_after_response = client.get(second_url)

    assert first_after_response.status_code == 200
    assert second_after_response.status_code == 200
    assert first_after_response.json() == first_before
    assert second_after_response.json() == second_before

    first_stats_after_response = client.get(
        f"{first_url}/statistics"
    )
    second_stats_after_response = client.get(
        f"{second_url}/statistics"
    )

    assert first_stats_after_response.status_code == 200
    assert second_stats_after_response.status_code == 200

    assert first_stats_after_response.json() == first_stats_before
    assert second_stats_after_response.json() == second_stats_before
