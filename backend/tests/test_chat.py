from __future__ import annotations


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def ask(client, token: str, question: str, **extra):
    payload = {"question": question, **extra}
    return client.post("/api/chat", json=payload, headers=auth_header(token))


def test_chat_requires_login(client):
    response = client.post("/api/chat", json={"question": "有哪些云纹？"})
    assert response.status_code == 401


def test_chat_returns_grounded_answer(client, user_token):
    response = ask(client, user_token, "有哪些云纹？")
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["answer"].strip(), "回答不应为空"
    assert body["citations"], "应至少返回一条引用"
    assert body["query"]["entities"]["motif_type"] == ["云纹"]

    first = body["citations"][0]
    for field in ("index", "pattern_id", "title", "dynasty", "carrier", "snippet"):
        assert field in first, f"引用缺少字段 {field}"
    assert first["pattern_id"] == "cleveland-101142"


def test_chat_normalizes_alias_and_extracts_entities(client, user_token):
    body = ask(client, user_token, "清朝的织锦上有什么祥云").json()
    entities = body["query"]["entities"]
    assert entities.get("dynasty") == ["清"]
    assert entities.get("carrier") == ["织锦"]
    assert entities.get("motif_type") == ["云纹"]
    assert "清" in body["query"]["normalized"]


def test_chat_counts_all_records(client, user_token):
    body = ask(client, user_token, "馆藏记录有多少", top_k=5).json()
    assert body["meta"]["generator"]["provider"] == "statistics"
    assert body["statistics"]["total"] >= 2
    assert "馆藏记录" in body["answer"]


def test_chat_indexes_all_patterns(client, user_token):
    body = ask(client, user_token, "龙纹瓷器", top_k=5).json()
    ids = [item["pattern_id"] for item in body["citations"]]
    assert "met-200" in ids, "资源库全部档案都应进入检索结果"


def test_chat_rejects_blank_question(client, user_token):
    response = ask(client, user_token, "")
    assert response.status_code == 422


def test_chat_status_reports_index(client, user_token):
    response = client.get("/api/chat/status", headers=auth_header(user_token))
    assert response.status_code == 200
    body = response.json()
    assert body["documents"] >= 2
    assert body["embedding"]


def test_reindex_requires_admin(client, user_token):
    response = client.post("/api/chat/reindex", headers=auth_header(user_token))
    assert response.status_code == 403


def test_reindex_by_admin(client, admin_token):
    response = client.post("/api/chat/reindex", headers=auth_header(admin_token))
    assert response.status_code == 200
    assert response.json()["status"] == "ok"