import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path.cwd()))

from fastapi.testclient import TestClient
from app.main import create_app

print("Application directory:", Path.cwd())

with TemporaryDirectory(prefix="lr3-m1-") as tmp:
    db_path = Path(tmp) / "control.db"

    with TestClient(create_app(db_path)) as client:
        response = client.post(
            "/lists",
            json={"name": "M1 control"},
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
        state = response.json()["is_purchased"]
        assert state is False

        url = f"/lists/{list_id}/items/{item_id}/purchase"

        for requested in (False, True, True, False):
            previous = state

            response = client.patch(
                url,
                json={"is_purchased": requested},
            )
            assert response.status_code == 200
            returned = response.json()["is_purchased"]

            readback = client.get(f"/lists/{list_id}")
            assert readback.status_code == 200

            state = readback.json()["items"][0]["is_purchased"]

            print(
                f"Before={previous} | "
                f"Requested={requested} | "
                f"HTTP={response.status_code} | "
                f"Returned={returned} | "
                f"Stored={state}"
            )

            assert returned is state

print("Control scenario completed.")
