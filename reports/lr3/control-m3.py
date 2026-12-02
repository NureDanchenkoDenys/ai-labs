import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path.cwd()))

from fastapi.testclient import TestClient
from app.main import create_app

print("Application directory:", Path.cwd())

with TemporaryDirectory(prefix="lr3-m3-") as tmp:
    db_path = Path(tmp) / "control.db"

    with TestClient(create_app(db_path)) as client:
        for name in ("Weekly shopping", "O'Brien"):
            print("\nINPUT:", repr(name))

            response = client.post(
                "/lists",
                json={"name": name},
            )

            print("POST HTTP:", response.status_code)
            assert response.status_code == 201

            created = response.json()
            print("POST name:", repr(created["name"]))

            readback = client.get(f"/lists/{created['id']}")

            print("GET HTTP:", readback.status_code)
            assert readback.status_code == 200

            stored = readback.json()["name"]

            print("GET name:", repr(stored))
            print("POST preserves name:", created["name"] == name)
            print("GET preserves name:", stored == name)

            assert stored == created["name"]

print("\nControl scenario completed.")
