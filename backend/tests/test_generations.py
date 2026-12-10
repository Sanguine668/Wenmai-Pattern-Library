from __future__ import annotations

import io
import time

from PIL import Image

from conftest import auth_header


def test_generation_requires_login(client):
    assert client.post("/api/generations", json={}).status_code == 401
    assert client.get("/api/generations").status_code == 401
    assert client.get("/api/generations/1").status_code == 401


def test_create_generation_and_fetch_asset(client, user_token, tmp_path, monkeypatch):
    import app.generation as generation
    import app.main as main

    monkeypatch.setattr(generation, "GENERATION_DIR", tmp_path)
    monkeypatch.setattr(main, "GENERATION_DIR", tmp_path)

    headers = auth_header(user_token)
    response = client.post(
        "/api/generations",
        headers=headers,
        json={
            "mode": "basic",
            "motif": "花卉纹",
            "style": "新中式",
            "size": "1:1",
            "quality": "preview",
            "colors": ["#9E4B3B", "#C9A85C"],
        },
    )
    assert response.status_code == 202, response.text
    task = response.json()
    task_id = task["id"]

    for _ in range(50):
        detail = client.get(f"/api/generations/{task_id}", headers=headers)
        assert detail.status_code == 200
        task = detail.json()
        if task["status"] in {"done", "failed"}:
            break
        time.sleep(0.1)
    assert task["status"] == "done", task
    assert task["image"].startswith("/api/generation-assets/")
    assert task["selfCheck"]["final"]["score"] > 0
    assert "花卉纹" in task["prompt"]

    asset = client.get(task["image"])
    assert asset.status_code == 200
    assert asset.headers["content-type"].startswith("image/png")
    assert asset.content.startswith(b"\x89PNG")

    listing = client.get("/api/generations", headers=headers).json()
    assert listing["items"][0]["id"] == task_id


def test_generation_validates_colors(client, user_token):
    response = client.post(
        "/api/generations",
        headers=auth_header(user_token),
        json={"mode": "basic", "colors": ["red"]},
    )
    assert response.status_code == 422


def test_pattern_crop_endpoint(client, tmp_path, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "CROP_DIR", tmp_path)
    response = client.get("/api/patterns/cleveland-101142/pattern-crop")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("image/jpeg")
    assert response.content.startswith(b"\xff\xd8")


def test_pattern_upload_controls_generation_source(client, user_token, tmp_path, monkeypatch):
    import app.generation as generation
    import app.main as main

    monkeypatch.setattr(generation, "GENERATION_DIR", tmp_path / "generations")
    monkeypatch.setattr(main, "GENERATION_DIR", tmp_path / "generations")
    monkeypatch.setattr(generation, "PATTERN_UPLOAD_DIR", tmp_path / "patterns")
    monkeypatch.setattr(main, "PATTERN_UPLOAD_DIR", tmp_path / "patterns")
    (tmp_path / "generations").mkdir()
    (tmp_path / "patterns").mkdir()

    tile = Image.new("RGB", (320, 320), (145, 52, 42))
    payload = io.BytesIO()
    tile.save(payload, "PNG")
    headers = auth_header(user_token)
    upload = client.post(
        "/api/generations/pattern-upload",
        headers=headers,
        files={"file": ("tile.png", payload.getvalue(), "image/png")},
    )
    assert upload.status_code == 201, upload.text
    asset = upload.json()["filename"]

    response = client.post(
        "/api/generations",
        headers=headers,
        json={
            "mode": "basic",
            "motif": "花卉纹",
            "quality": "preview",
            "colors": ["#9E4B3B", "#C9A85C"],
            "pattern_asset": asset,
        },
    )
    assert response.status_code == 202, response.text
    task = response.json()
    for _ in range(50):
        detail = client.get(f"/api/generations/{task['id']}", headers=headers).json()
        if detail["status"] in {"done", "failed"}:
            task = detail
            break
        time.sleep(0.1)
    assert task["status"] == "done", task
    assert task["params"]["patternAsset"] == asset
    assert "用户上传并裁切" in task["prompt"]


def test_tile_library_admin_upload(client, admin_token, tmp_path, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "TILE_DIR", tmp_path)
    image = Image.new("RGB", (240, 240), (40, 120, 110))
    payload = io.BytesIO()
    image.save(payload, "PNG")
    response = client.post(
        "/api/tiles",
        headers=auth_header(admin_token),
        files={"file": ("tile.png", payload.getvalue(), "image/png")},
        data={"name": "测试切片", "motif_type": "花卉纹", "dynasty": "清", "carrier": "织锦"},
    )
    assert response.status_code == 201, response.text
    tile_id = response.json()["id"]
    listing = client.get("/api/tiles?motif=花卉纹")
    assert listing.status_code == 200
    assert any(item["id"] == tile_id for item in listing.json()["items"])


def test_product_upload_and_generation(client, user_token, tmp_path, monkeypatch):
    import app.generation as generation
    import app.main as main

    monkeypatch.setattr(generation, "GENERATION_DIR", tmp_path / "generations")
    monkeypatch.setattr(main, "GENERATION_DIR", tmp_path / "generations")
    monkeypatch.setattr(generation, "PRODUCT_DIR", tmp_path / "products")
    monkeypatch.setattr(main, "PRODUCT_DIR", tmp_path / "products")
    (tmp_path / "generations").mkdir()
    (tmp_path / "products").mkdir()

    product = Image.new("RGB", (1200, 900), (230, 224, 210))
    payload = io.BytesIO()
    product.save(payload, "PNG")
    headers = auth_header(user_token)
    upload = client.post(
        "/api/generations/product-upload",
        headers=headers,
        files={"file": ("product.png", payload.getvalue(), "image/png")},
    )
    assert upload.status_code == 201, upload.text
    asset = upload.json()["filename"]

    task_response = client.post(
        "/api/generations",
        headers=headers,
        json={
            "mode": "product",
            "motif": "花卉纹",
            "quality": "preview",
            "product_asset": asset,
            "product_corners": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]],
            "colors": ["#9E4B3B", "#C9A85C"],
        },
    )
    assert task_response.status_code == 202, task_response.text
    task = task_response.json()
    for _ in range(50):
        detail = client.get(f"/api/generations/{task['id']}", headers=headers)
        assert detail.status_code == 200
        task = detail.json()
        if task["status"] in {"done", "failed"}:
            break
        time.sleep(0.1)
    assert task["status"] == "done", task
    assert task["params"]["productAsset"] == asset
    assert task["image"]
    output = Image.open(tmp_path / "generations" / task["image"].split("/")[-1])
    assert output.size == (1200, 900)
