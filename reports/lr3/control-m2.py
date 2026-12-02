import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path.cwd()))

from fastapi.testclient import TestClient
from app.main import create_app

print("Application directory:", Path.cwd())

with TemporaryDirectory(prefix="lr3-m2-") as tmp:
    db_path = Path(tmp) / "control.db"

    with TestClient(create_app(db_path)) as client:
        response = client.post(
            "/lists",
            json={"name": "M2 control"},
        )
        assert response.status_code == 201
        list_id = response.json()["id"]

        response = client.post(
            f"/lists/{list_id}/items",
            json={
                "name": "Milk",
                "quantity": 2,
                "unit": "\u043b",
                "category_id": 1,
            },
        )
        assert response.status_code == 201
        item_id = response.json()["id"]

        before = client.get(f"/lists/{list_id}")
        assert before.status_code == 200
        original = before.json()["items"][0]

        print("BEFORE:")
        print("Name:", original["name"])
        print("Category:", original["category_id"])

        payload = {
            "name": "Lactose-free milk",
            "category_id": 99,
        }

        print("PATCH payload:", payload)

        response = client.patch(
            f"/lists/{list_id}/items/{item_id}",
            json=payload,
        )

        print("PATCH HTTP:", response.status_code)
        print("Error code:", response.json()["detail"]["code"])

        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "category_not_found"

        after = client.get(f"/lists/{list_id}")
        assert after.status_code == 200
        stored = after.json()["items"][0]

        print("AFTER:")
        print("Name:", stored["name"])
        print("Category:", stored["category_id"])

        print("Name unchanged:", stored["name"] == original["name"])
        print("Category unchanged:", stored["category_id"] == original["category_id"])
        print("Full item unchanged:", stored == original)

print("Control scenario completed.")
