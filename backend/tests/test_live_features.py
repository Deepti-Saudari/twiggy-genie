"""G3 live order-status SSE stream and context-aware suggestions endpoint."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.db import build_engine, create_session_factory, get_db, init_db
from backend.app.main import create_app
from backend.app.seed import seed_database

DATASET_DIR = Path(__file__).resolve().parents[2] / "twiggy_genie_v1"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    from _pytest.monkeypatch import MonkeyPatch

    mp = MonkeyPatch()
    mp.setenv("APP_ENV", "test")
    mp.setenv("ACCEPT_DELAY_SEC", "1")
    mp.setenv("PREP_START_SEC", "2")
    mp.setenv("DISPATCH_SEC", "3")
    mp.setenv("DELIVER_SEC", "4")
    mp.setenv("WEATHER_ENABLED", "false")
    get_settings.cache_clear()
    db_file = tmp_path_factory.mktemp("live") / "live.db"
    engine = build_engine(f"sqlite:///{db_file}")
    init_db(engine)
    factory = create_session_factory(engine)
    seed_database(DATASET_DIR, session_factory=factory)
    app = create_app()

    def override_get_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
        mp.undo()
        get_settings.cache_clear()


def _user(client, **profile):
    res = client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", **profile})
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _place(client, headers) -> str:
    assert client.post("/api/cart/items", json={"dish_id": "D0005", "quantity": 1}, headers=headers).status_code == 200
    cid = client.post("/api/orders/preview", json={}, headers=headers).json()["confirmation_id"]
    res = client.post("/api/orders", json={"confirmation_id": cid}, headers=headers)
    assert res.status_code == 201, res.text
    return res.json()["order_id"]


def _read_events(client, url, headers) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    with client.stream("GET", url, headers=headers) as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        buf = ""
        for chunk in res.iter_text():
            buf += chunk
            while "\n\n" in buf:
                block, buf = buf.split("\n\n", 1)
                lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
                events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_order_events_stream_pushes_each_lifecycle_change_until_delivered(env):
    client = env
    headers = _user(client)
    order_id = _place(client, headers)
    events = _read_events(client, f"/api/orders/{order_id}/events?poll_seconds=0.3&max_seconds=20", headers)
    statuses = [d["status"] for n, d in events if n == "status"]
    assert statuses[0] == "PLACED"
    assert statuses[-1] == "DELIVERED"
    assert statuses == sorted(set(statuses), key=statuses.index)  # no duplicates
    assert events[-1][0] == "end" and events[-1][1]["reason"] == "terminal"


def test_order_events_are_owner_scoped_and_authenticated(env):
    client = env
    owner = _user(client)
    order_id = _place(client, owner)
    intruder = _user(client)
    assert client.get(f"/api/orders/{order_id}/events").status_code == 401
    res = client.get(f"/api/orders/{order_id}/events", headers=intruder)
    assert res.status_code == 404
    assert client.get("/api/orders/ORD-DOESNOTEXIST/events", headers=owner).status_code == 404


def test_suggestions_are_contextual_and_use_own_history(env):
    client = env
    assert client.get("/api/suggestions").status_code == 401
    fresh = _user(client, diet="jain")
    body = client.get("/api/suggestions", headers=fresh).json()
    assert body["meal_period"] in {"breakfast", "lunch", "evening snacks", "dinner", "late-night"}
    assert body["weather"] is None  # disabled -> graceful fallback
    assert body["has_order_history"] is False
    assert 1 <= len(body["prompts"]) <= 4

    regular = _user(client)
    _place(client, regular)
    body = client.get("/api/suggestions", headers=regular).json()
    assert body["has_order_history"] is True
    assert body["prompts"][0].startswith("Reorder my usual")


def test_default_suggestions_are_english_only(env):
    from evaluation.live_remote import reply_language_issues

    client = env
    for diet in ("jain", "veg", "nonveg"):
        body = client.get("/api/suggestions", headers=_user(client, diet=diet)).json()
        assert body["prompts"], diet
        for prompt in body["prompts"]:
            assert reply_language_issues(prompt) == [], prompt
            assert "chahiye" not in prompt.lower() and "ke andar" not in prompt.lower(), prompt
    jain = client.get("/api/suggestions", headers=_user(client, diet="jain")).json()
    assert "Something spicy under ₹300" in jain["prompts"]
