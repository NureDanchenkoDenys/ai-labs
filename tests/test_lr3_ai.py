
from contextlib import closing
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.db import get_connection


def _create_item(client: TestClient, name: str) -> dict[str, Any]:
    list_response = client.post("/lists", json={"name": "Список для печива"})
    assert list_response.status_code == 201
    list_id = list_response.json()["id"]

    item_response = client.post(
        f"/lists/{list_id}/items",
        json={"name": name, "quantity": 2, "unit": "уп", "category_id": 10},
    )
    assert item_response.status_code == 201
    item = item_response.json()
    assert item["list_id"] == list_id
    return item


def test_weekly_shopping_name_is_preserved_after_get(client: TestClient) -> None:
    name = "Weekly shopping"
    response = client.post("/lists", json={"name": name})
    assert response.status_code == 201
    created = response.json()
    assert created["name"] == name

    response = client.get("/lists")
    assert response.status_code == 200
    assert response.json() == [created]

    detail_response = client.get(f"/lists/{created['id']}")
    assert detail_response.status_code == 200
    assert detail_response.json() == {**created, "items": []}


def test_list_name_with_apostrophe_is_preserved_by_id(client: TestClient) -> None:
    name = "O'Brien"
    response = client.post("/lists", json={"name": name})
    assert response.status_code == 201
    created = response.json()
    assert created["name"] == name

    response = client.get(f"/lists/{created['id']}")
    assert response.status_code == 200
    assert response.json() == {**created, "items": []}


def test_item_name_with_apostrophe_is_preserved_after_get(
    client: TestClient,
) -> None:
    name = "Печиво з м'ятою"
    item = _create_item(client, name)
    assert item["name"] == name
    assert item["is_purchased"] is False

    response = client.get(f"/lists/{item['list_id']}")
    assert response.status_code == 200
    assert response.json()["items"] == [item]


def test_patch_item_name_with_apostrophe_preserves_other_fields(
    client: TestClient,
) -> None:
    created = _create_item(client, "Вівсяне печиво")
    list_url = f"/lists/{created['list_id']}"

    response = client.get(list_url)
    assert response.status_code == 200
    assert response.json()["items"] == [created]
    original = response.json()["items"][0]

    new_name = "Вівсяне печиво з м'ятою"
    expected = {**original, "name": new_name}
    response = client.patch(
        f"{list_url}/items/{original['id']}",
        json={"name": new_name},
    )
    assert response.status_code == 200
    assert response.json() == expected

    response = client.get(list_url)
    assert response.status_code == 200
    assert response.json()["items"] == [expected]


def test_list_name_limit_counts_four_byte_unicode_code_points(
    client: TestClient,
    db_path: Path,
) -> None:
    symbol = "\U0001F6D2"
    max_name = symbol * 120
    too_long_name = symbol * 121

    response = client.post("/lists", json={"name": f"  {max_name}  "})
    assert response.status_code == 201
    created = response.json()
    assert created["name"] == max_name

    response = client.post("/lists", json={"name": f"  {too_long_name}  "})
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "validation_error"
    assert detail["message"]
    assert any(field["field"] == "body.name" for field in detail["fields"])

    with closing(get_connection(db_path)) as connection:
        rows = connection.execute("SELECT id, name FROM shopping_lists").fetchall()

    assert [(row["id"], row["name"]) for row in rows] == [
        (created["id"], max_name),
    ]
