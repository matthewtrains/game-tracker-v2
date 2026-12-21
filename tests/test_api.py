"""Endpoint tests. Outside services (RAWG, HowLongToBeat, Steam, GitHub) are faked here."""
import os
import sqlite3
from datetime import date, timedelta

import pytest

from gametracker import db as dbm
from gametracker import sources, version


def add(client, **fields):
    fields.setdefault("title", "Test Game")
    r = client.post("/api/games", json=fields)
    assert r.status_code == 201, r.json
    return r.json["game"]


# ------------------------------------------------------------ basics ----
def test_health_config_index_static(client):
    assert client.get("/api/health").json["status"] == "ok"
    cfg = client.get("/api/config").json
    assert cfg["rawg_enabled"] is False and cfg["demo_mode"] is False
    assert cfg["lists"] == ["playing", "backlog", "preorder", "wishlist", "completed"]
    assert b"Game Tracker" in client.get("/").data
    for path in ("/static/app.js", "/static/style.css", "/static/placeholder.svg", "/static/favicon.svg"):
        assert client.get(path).status_code == 200
    assert client.get("/api/nope").status_code == 404
    assert client.get("/api/nope").json["error"]


def test_manual_add_without_key_uses_placeholder(client):
    r = client.get("/api/search?q=zelda")
    assert r.status_code == 503 and r.json["code"] == "no_key" and "RAWG_API_KEY" in r.json["error"]
    assert client.post("/api/games", json={"rawg_id": 5}).status_code == 503
    g = add(client, title="  My Manual Game  ", list="wishlist")
    assert g["title"] == "My Manual Game" and g["list"] == "wishlist"
    assert g["cover_url"] == "/static/placeholder.svg"
    assert g["time_to_beat"]["source"] is None


def test_validation_errors(client):
    assert client.post("/api/games", json={"title": "   "}).status_code == 400
    assert client.post("/api/games", json={"title": "x", "list": "nope"}).status_code == 400
    assert client.post("/api/games", data="not json", content_type="text/plain").status_code == 400
    g = add(client)
    for bad in ({"price_paid": "abc"}, {"price_paid": -1}, {"release_date": "31/01/2026"}, {"release_date": "2026-02-31"},
                {"metacritic": 101}, {"event_id": 999}, {"title": ""}, {"list": "x"}):
        r = client.patch(f"/api/games/{g['id']}", json=bad)
        assert r.status_code == 400 and r.json["error"], bad
    assert client.get("/api/games/999").status_code == 404
    assert client.patch("/api/games/999", json={}).status_code == 404
    assert client.delete("/api/games/999").status_code == 404
    assert client.post("/api/games/999/move", json={"list": "playing"}).status_code == 404


def test_edit_all_fields_and_priority(client):
    g = add(client)
    r = client.patch(f"/api/games/{g['id']}", json={
        "title": "Renamed", "priority": True, "release_date": "2027-03-04", "platform": "PC", "edition": "Steelbook",
        "price_paid": "59.99", "base_price": 69.99, "metacritic": "91", "platforms": "PC, PlayStation 5, PC",
        "genres": ["RPG", "Action"], "description": "Desc", "notes": "Note", "steam_appid": 123})
    g = r.json["game"]
    assert g["title"] == "Renamed" and g["priority"] is True and g["release_date"] == "2027-03-04"
    assert g["platform"] == "PC" and g["edition"] == "Steelbook" and g["price_paid"] == 59.99 and g["base_price"] == 69.99
    assert g["metacritic"] == 91 and g["platforms"] == ["PC", "PlayStation 5"] and g["genres"] == ["RPG", "Action"]
    assert g["description"] == "Desc" and g["notes"] == "Note" and g["steam_appid"] == 123
    g = client.patch(f"/api/games/{g['id']}", json={"price_paid": None, "notes": "", "priority": False}).json["game"]
    assert g["price_paid"] is None and g["notes"] is None and g["priority"] is False
    assert g["base_price"] == 69.99          # untouched fields are kept


def test_move_between_lists(client):
    g = add(client, list="preorder")
    for target in ("backlog", "playing", "completed", "playing", "wishlist"):
        moved = client.post(f"/api/games/{g['id']}/move", json={"list": target}).json["game"]
        assert moved["list"] == target
        if target == "completed":
            assert moved["completed_at"] == date.today().isoformat()
    assert client.post(f"/api/games/{g['id']}/move", json={"list": "bogus"}).status_code == 400


def test_delete_removes_sessions(client):
    g = add(client)
    client.post(f"/api/games/{g['id']}/sessions", json={"hours": 1})
    assert client.delete(f"/api/games/{g['id']}").json["deleted"] == g["id"]
    assert client.get("/api/games").json["games"] == []
    assert client.get("/api/stats").json["playtime"]["total_minutes"] == 0


# ------------------------------------------------------------ events ----
def test_events_and_wishlist_grouping(client):
    assert client.post("/api/events", json={"name": ""}).status_code == 400
    ev = client.post("/api/events", json={"name": "Summer Game Fest", "date": "2027-06-05", "notes": "n"}).json["event"]
    later = client.post("/api/events", json={"name": "Later"}).json["event"]
    assert [e["name"] for e in client.get("/api/events").json["events"]] == ["Summer Game Fest", "Later"]
    g = add(client, list="wishlist", event_id=ev["id"])
    assert g["event_id"] == ev["id"]
    ev2 = client.patch(f"/api/events/{ev['id']}", json={"name": "SGF", "date": None}).json["event"]
    assert ev2["name"] == "SGF" and ev2["date"] is None and ev2["notes"] == "n"
    assert client.patch(f"/api/events/{ev['id']}", json={"date": "junk"}).status_code == 400
    assert client.patch("/api/events/999", json={"name": "x"}).status_code == 404
    client.patch(f"/api/games/{g['id']}", json={"event_id": later["id"]})
    assert client.delete(f"/api/events/{later['id']}").status_code == 200
    assert client.get(f"/api/games/{g['id']}").json["game"]["event_id"] is None   # game kept, ungrouped
    assert client.delete(f"/api/events/{later['id']}").status_code == 404


# ---------------------------------------------------------- sessions ----
def test_sessions(client):
    g = add(client)
    gid = g["id"]
    assert client.post(f"/api/games/{gid}/sessions", json={"hours": 0, "minutes": 0}).status_code == 400
    assert client.post(f"/api/games/{gid}/sessions", json={"hours": 25}).status_code == 400
    assert client.post(f"/api/games/{gid}/sessions", json={"hours": "x"}).status_code == 400
    assert client.post(f"/api/games/{gid}/sessions", json={"hours": 1, "date": "nope"}).status_code == 400
    assert client.post("/api/games/999/sessions", json={"hours": 1}).status_code == 404
    s1 = client.post(f"/api/games/{gid}/sessions", json={"date": "2026-01-02", "hours": 1, "minutes": 30, "note": "hi"}).json["session"]
    assert s1["minutes"] == 90 and s1["note"] == "hi" and s1["date"] == "2026-01-02"
    s2 = client.post(f"/api/games/{gid}/sessions", json={"minutes": 45}).json["session"]
    assert s2["date"] == date.today().isoformat()
    listing = client.get(f"/api/games/{gid}/sessions").json
    assert listing["total_minutes"] == 135 and len(listing["sessions"]) == 2
    detail = client.get(f"/api/games/{gid}").json
    assert detail["game"]["played_minutes"] == 135 and len(detail["sessions"]) == 2
    assert client.delete(f"/api/sessions/{s1['id']}").status_code == 200
    assert client.delete(f"/api/sessions/{s1['id']}").status_code == 404
    assert client.get(f"/api/games/{gid}").json["game"]["played_minutes"] == 45


# -------------------------------------------------------------- RAWG ----
RAWG_GAME = {
    "id": 3498, "slug": "test-quest", "name": "Test Quest", "released": "2020-05-06",
    "background_image": "https://media.rawg.io/media/games/abc/cover.jpg", "metacritic": 87, "playtime": 21,
    "platforms": [{"platform": {"name": "PC"}}, {"platform": {"name": "PlayStation 5"}}],
    "genres": [{"name": "Action"}, {"name": "RPG"}], "description_raw": "A full description.",
}


class FakeResp:
    def __init__(self, status=200, payload=None, content=b"", ctype="application/json"):
        self.status_code, self._payload, self._content = status, payload, content
        self.headers = {"Content-Type": ctype}

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload

    def iter_content(self, _n):
        yield self._content

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(str(self.status_code))


def test_rawg_search_add_and_cover_cache(make_app, monkeypatch):
    app = make_app(RAWG_API_KEY="secret-key")
    client = app.test_client()
    calls = []

    def fake_get(url, params=None, **kw):
        calls.append((url, params))
        if url.endswith("/games"):
            assert params["key"] == "secret-key" and params["search"] == "test"
            return FakeResp(payload={"results": [RAWG_GAME]})
        if url.endswith("/games/3498"):
            return FakeResp(payload=RAWG_GAME)
        if url.startswith("https://media.rawg.io/"):
            return FakeResp(content=b"\xff\xd8\xffJPEGDATA", ctype="image/jpeg")
        raise AssertionError(url)

    monkeypatch.setattr(sources.requests, "get", fake_get)
    assert client.get("/api/config").json["rawg_enabled"] is True
    res = client.get("/api/search?q=test").json["results"]
    assert res[0]["title"] == "Test Quest" and res[0]["platforms"] == ["PC", "PlayStation 5"] and res[0]["metacritic"] == 87
    assert client.get("/api/search?q=t").json["results"] == []

    out = client.post("/api/games", json={"rawg_id": 3498, "list": "backlog"}).json
    g = out["game"]
    assert g["title"] == "Test Quest" and g["release_date"] == "2020-05-06" and g["genres"] == ["Action", "RPG"]
    assert g["description"] == "A full description." and g["metacritic"] == 87
    assert g["cover_url"] == "/covers/rawg-3498.jpg"
    assert os.path.exists(os.path.join(app.config["COVERS_DIR"], "rawg-3498.jpg"))   # cached on disk
    cover = client.get(g["cover_url"])
    assert cover.status_code == 200 and cover.data.startswith(b"\xff\xd8") and cover.mimetype == "image/jpeg"
    cover.close()       # releases the file; Windows cannot delete a file that is still open
    # HowLongToBeat unknown -> falls back to RAWG's average playtime
    assert g["time_to_beat"] == {"source": "rawg", "main": 21, "extra": None, "complete": None, "status": None, "checked_at": None}
    # the secret never appears in anything sent to the browser
    assert b"secret-key" not in client.get("/api/games").data + client.get("/api/config").data
    # deleting removes the cached cover
    client.delete(f"/api/games/{g['id']}")
    assert not os.path.exists(os.path.join(app.config["COVERS_DIR"], "rawg-3498.jpg"))


def test_rawg_failures_are_clean(make_app, monkeypatch):
    client = make_app(RAWG_API_KEY="bad").test_client()
    monkeypatch.setattr(sources.requests, "get", lambda *a, **k: FakeResp(status=401, payload={"error": "x"}))
    r = client.get("/api/search?q=test")
    assert r.status_code == 502 and "key" in r.json["error"].lower()
    assert client.post("/api/games", json={"rawg_id": 1}).status_code == 502

    def boom(*a, **k):
        import requests
        raise requests.ConnectionError("down")
    monkeypatch.setattr(sources.requests, "get", boom)
    assert client.get("/api/search?q=test").status_code == 502


def test_cover_only_fetched_from_rawg(tmp_path, monkeypatch):
    monkeypatch.setattr(sources.requests, "get", lambda *a, **k: pytest.fail("must not fetch"))
    for url in ("http://media.rawg.io/x.jpg", "https://evil.example/x.jpg", "https://rawg.io.evil.example/x.jpg",
                "http://192.168.1.1/admin", "file:///etc/passwd", None):
        assert sources.cache_cover(url, str(tmp_path), "x") is None


def test_cover_path_traversal_blocked(client):
    assert client.get("/covers/..%2Fgametracker.db").status_code == 404
    assert client.get("/covers/../gametracker.db").status_code == 404


# ------------------------------------------------------ time to beat ----
class Hit:
    def __init__(self, name, main, extra, comp, sim, gid=42):
        self.game_name, self.main_story, self.main_extra, self.completionist = name, main, extra, comp
        self.similarity, self.game_id = sim, gid


def test_time_to_beat_cache_refresh_and_fallbacks(client, monkeypatch):
    g = add(client, title="Hades")
    gid = g["id"]
    calls = []

    def fake(title):
        calls.append(title)
        return [Hit("Shades", 1, 1, 1, 0.4), Hit("Hades", 23.62, 48.71, 95.27, 1.0, 62941)]
    monkeypatch.setattr(sources, "_hltb_search", fake)

    r = client.post(f"/api/games/{gid}/timetobeat", json={}).json
    t = r["time_to_beat"]
    assert (t["source"], t["main"], t["extra"], t["complete"], t["hltb_id"]) == ("hltb", 23.6, 48.7, 95.3, 62941)
    client.post(f"/api/games/{gid}/timetobeat", json={})
    assert calls == ["Hades"]                                  # second call served from the cache
    client.post(f"/api/games/{gid}/timetobeat", json={"refresh": True})
    assert len(calls) == 2                                     # Refresh asks again

    # HowLongToBeat breaks -> cached values are kept and a message is returned
    def broken(title):
        raise RuntimeError("site changed")
    monkeypatch.setattr(sources, "_hltb_search", broken)
    r = client.post(f"/api/games/{gid}/timetobeat", json={"refresh": True})
    assert r.status_code == 200 and r.json["time_to_beat"]["main"] == 23.6 and "failed" in r.json["message"]

    # no match + no RAWG playtime -> empty, remembered so it isn't re-fetched on every open
    monkeypatch.setattr(sources, "_hltb_search", lambda title: [])
    g2 = add(client, title="Unknown Thing")
    r = client.post(f"/api/games/{g2['id']}/timetobeat", json={}).json
    assert r["time_to_beat"]["source"] is None and r["time_to_beat"]["status"] == "not_found" and r["message"]


def test_hltb_timeout_is_graceful(monkeypatch):
    import time
    monkeypatch.setattr(sources, "_hltb_search", lambda title: time.sleep(3))
    out = sources.hltb_lookup("x", timeout=0.2)
    assert out["status"] == "error" and "time" in out["message"]


# ------------------------------------------------------------- Steam ----
def steam_fake(items, details=None):
    def fake_get(url, params=None, **kw):
        if "storesearch" in url:
            return FakeResp(payload={"total": len(items), "items": items})
        if "appdetails" in url:
            return FakeResp(payload=details or {})
        raise AssertionError(url)
    return fake_get


def test_base_price_prefers_base_game_and_list_price(client, monkeypatch):
    g = add(client, title="Hades")
    items = [
        {"type": "app", "name": "Hades II", "id": 2, "price": {"currency": "USD", "initial": 2999, "final": 2999}},
        {"type": "app", "name": "Hades - Deluxe Edition", "id": 3, "price": {"currency": "USD", "initial": 3999, "final": 3999}},
        {"type": "sub", "name": "Hades", "id": 4, "price": {"currency": "USD", "initial": 9999, "final": 9999}},
        {"type": "app", "name": "Hades", "id": 1145360, "price": {"currency": "USD", "initial": 2499, "final": 624}},
    ]
    details = {"1145360": {"success": True, "data": {"is_free": False,
               "price_overview": {"currency": "USD", "initial": 2499, "final": 624}}}}
    monkeypatch.setattr(sources.requests, "get", steam_fake(items, details))
    r = client.get(f"/api/games/{g['id']}/base-price").json
    assert r["found"] and r["appid"] == 1145360 and r["price"] == 24.99 and r["sale_price"] == 6.24
    assert "Steam" in r["note"]
    # the lookup must not save anything
    saved = client.get(f"/api/games/{g['id']}").json["game"]
    assert saved["price_paid"] is None and saved["base_price"] is None and saved["steam_appid"] is None


def test_base_price_not_on_steam_free_and_errors(client, monkeypatch):
    g = add(client, title="Some Console Exclusive")
    monkeypatch.setattr(sources.requests, "get", steam_fake([{"type": "app", "name": "Totally Different", "id": 9, "price": {"initial": 100, "final": 100}}]))
    r = client.get(f"/api/games/{g['id']}/base-price").json
    assert r["found"] is False and "Steam" in r["message"]

    monkeypatch.setattr(sources.requests, "get", steam_fake(
        [{"type": "app", "name": "Free Thing", "id": 7}], {"7": {"success": True, "data": {"is_free": True}}}))
    r = client.get(f"/api/games/{g['id']}/base-price?title=Free%20Thing").json
    assert r["found"] and r["price"] == 0 and r["free"] is True

    monkeypatch.setattr(sources.requests, "get", steam_fake([{"type": "app", "name": "Free Thing", "id": 7}], {"7": {"success": False}}))
    r = client.get(f"/api/games/{g['id']}/base-price?title=Free%20Thing").json
    assert r["found"] is False and "no price" in r["message"]

    monkeypatch.setattr(sources.requests, "get", lambda *a, **k: FakeResp(status=500))
    r = client.get(f"/api/games/{g['id']}/base-price")
    assert r.status_code == 502 and r.json["code"] == "steam_error"


# ------------------------------------------------------------- stats ----
def test_stats_numbers(client, monkeypatch):
    today = date.today()
    a = add(client, title="A", list="playing", price_paid=30, base_price=60, platform="PC", genres=["RPG"])
    b = add(client, title="B", list="backlog", price_paid=10, base_price=20, platforms=["PC", "Switch"], genres=["RPG", "Puzzle"])
    add(client, title="C", list="completed", platform="Switch")            # no price: excluded from averages
    add(client, title="D", list="preorder", price_paid=79.99, base_price=69.99)
    add(client, title="E", list="wishlist", price_paid=5)                  # wishlist never counts as spent
    add(client, title="F", list="backlog")                                 # no estimate
    monkeypatch.setattr(sources, "_hltb_search", lambda t: [Hit(t, 10, 15, 20, 1.0)])
    client.post(f"/api/games/{a['id']}/timetobeat", json={})
    client.post(f"/api/games/{b['id']}/timetobeat", json={})
    client.post(f"/api/games/{a['id']}/sessions", json={"date": today.isoformat(), "hours": 2})
    client.post(f"/api/games/{a['id']}/sessions", json={"date": (today - timedelta(days=29)).isoformat(), "hours": 1})
    client.post(f"/api/games/{a['id']}/sessions", json={"date": (today - timedelta(days=30)).isoformat(), "hours": 3})
    client.post(f"/api/games/{b['id']}/sessions", json={"date": (today - timedelta(days=400)).isoformat(), "minutes": 30})

    s = client.get("/api/stats").json
    assert s["counts"] == {"playing": 1, "backlog": 2, "preorder": 1, "wishlist": 1, "completed": 1}
    assert s["total_games"] == 6
    m = s["money"]
    assert m["spent_owned"] == 40 and m["average_paid"] == 20 and m["savings_vs_base"] == 40
    assert m["owned_games"] == 4 and m["owned_games_with_price"] == 2 and m["preorders_committed"] == 79.99
    p = s["playtime"]
    assert p["total_minutes"] == 390 and p["last_30_days_minutes"] == 180
    assert len(p["monthly"]) == 6 and p["monthly"][-1]["month"] == today.strftime("%Y-%m")
    assert [x["month"] for x in p["monthly"]] == sorted(x["month"] for x in p["monthly"])
    assert sum(x["minutes"] for x in p["monthly"]) == 360                  # the 400-day-old session is outside the window
    assert s["backlog"]["backlog"] == {"hours": 9.5, "games": 2, "games_without_estimate": 1}
    assert s["backlog"]["playing"]["hours"] == 4.0
    assert {"name": "PC", "count": 2} in s["top_platforms"] and {"name": "Switch", "count": 2} in s["top_platforms"]
    assert s["top_genres"][0] == {"name": "RPG", "count": 2}
    top = s["most_played"][0]
    assert top["title"] == "A" and top["minutes"] == 360 and top["cost_per_hour"] == 5.0
    assert s["most_played"][1]["cost_per_hour"] == 20.0


def test_stats_empty(client):
    s = client.get("/api/stats").json
    assert s["total_games"] == 0 and s["money"]["average_paid"] is None and s["money"]["savings_vs_base"] is None
    assert s["most_played"] == [] and len(s["playtime"]["monthly"]) == 6


# ----------------------------------------------------------- version ----
def test_version_dev_build_never_checks(client, monkeypatch):
    monkeypatch.delenv("APP_COMMIT", raising=False)
    monkeypatch.setattr(version.requests, "get", lambda *a, **k: pytest.fail("no network for dev builds"))
    v = client.get("/api/version").json
    assert v["commit"] == "dev" and v["update_available"] is False and v["check"] == "skipped"


def test_version_update_badge_and_hourly_cache(client, monkeypatch):
    monkeypatch.setenv("APP_COMMIT", "a" * 40)
    monkeypatch.setenv("APP_BUILD_DATE", "2026-12-01T10:00:00Z")
    monkeypatch.setenv("GITHUB_REPO", "someone/game-tracker")
    monkeypatch.setitem(version._cache, "data", None)
    monkeypatch.setitem(version._cache, "at", 0.0)
    calls, latest = [], {"sha": "b" * 40}

    def fake_get(url, **kw):
        calls.append(url)
        assert "someone/game-tracker/actions/workflows/publish.yml/runs" in url
        return FakeResp(payload={"workflow_runs": [{"head_sha": latest["sha"], "updated_at": "2026-12-10T00:00:00Z"}]})
    monkeypatch.setattr(version.requests, "get", fake_get)

    v = client.get("/api/version").json
    assert v["short"] == "aaaaaaa" and v["build_date"] == "2026-12-01T10:00:00Z"
    assert v["update_available"] is True and v["latest_commit"] == "b" * 40
    client.get("/api/version"); client.get("/api/version")
    assert len(calls) == 1                                     # cached
    monkeypatch.setitem(version._cache, "at", version.time.time() - 3601)
    latest["sha"] = "a" * 40
    v = client.get("/api/version").json
    assert len(calls) == 2 and v["update_available"] is False and v["check"] == "ok"

    # GitHub unreachable -> no badge, no crash
    monkeypatch.setitem(version._cache, "at", 0.0)
    monkeypatch.setattr(version.requests, "get", lambda *a, **k: FakeResp(status=403))
    v = client.get("/api/version").json
    assert v["update_available"] is False and v["check"] == "failed"
    monkeypatch.setenv("UPDATE_CHECK", "false")
    assert client.get("/api/version").json["check"] == "skipped"


# --------------------------------------------------------- migration ----
def test_upgrade_from_old_schema_keeps_data(tmp_path, make_app):
    """Simulate a database created by a much older version with fewer columns."""
    data = tmp_path / "data"
    data.mkdir()
    path = str(data / "gametracker.db")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE games (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, list TEXT NOT NULL DEFAULT 'backlog', notes TEXT)")
    conn.execute("INSERT INTO games (title, list, notes) VALUES ('Old Faithful', 'playing', 'keep me')")
    conn.execute("CREATE TABLE legacy_extra (x TEXT)")
    conn.execute("INSERT INTO legacy_extra VALUES ('untouched')")
    conn.commit(); conn.close()

    client = make_app().test_client()
    games = client.get("/api/games").json["games"]
    assert len(games) == 1 and games[0]["title"] == "Old Faithful" and games[0]["notes"] == "keep me"
    assert games[0]["priority"] is False and games[0]["price_paid"] is None and games[0]["platforms"] == []
    # new features work on the upgraded database
    gid = games[0]["id"]
    assert client.post(f"/api/games/{gid}/sessions", json={"hours": 1}).status_code == 201
    assert client.patch(f"/api/games/{gid}", json={"price_paid": 9.5, "priority": True}).json["game"]["price_paid"] == 9.5
    assert client.get("/api/stats").status_code == 200
    # a safety copy was made and unknown tables were left alone
    assert [f for f in os.listdir(data) if f.endswith(".bak")]
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT x FROM legacy_extra").fetchone()[0] == "untouched"
    conn.close()


def test_new_column_is_added_and_migration_is_idempotent(tmp_path):
    path = str(tmp_path / "x.db")
    assert dbm.migrate(path)                       # fresh create
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO games (title) VALUES ('Keep')"); conn.commit(); conn.close()
    assert dbm.migrate(path) == []                 # nothing to do
    future = {k: list(v) for k, v in dbm.SCHEMA.items()}
    future["games"].append(("future_field", "TEXT DEFAULT 'n/a'"))
    future["tags"] = [("id", "INTEGER PRIMARY KEY AUTOINCREMENT"), ("name", "TEXT")]
    assert dbm.migrate(path, future) == ["add column games.future_field", "create table tags"]
    assert dbm.migrate(path, future) == []
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT title, future_field FROM games").fetchall() == [("Keep", "n/a")]
    conn.close()
    assert dbm.migrate(path) == []                 # an older image opening a newer database is harmless


# --------------------------------------------------------- demo mode ----
def test_demo_mode_never_touches_real_data(tmp_path, make_app):
    real = make_app().test_client()
    add(real, title="My Real Game", list="playing")
    data = tmp_path / "data"

    def snapshot():
        out = {}
        for root, _dirs, files in os.walk(data):
            for f in files:
                p = os.path.join(root, f)
                out[p] = (os.path.getsize(p), os.path.getmtime(p), open(p, "rb").read())
        return out
    before = snapshot()

    demo_app = make_app(DEMO_MODE=True)
    demo = demo_app.test_client()
    assert not os.path.realpath(demo_app.config["DB_PATH"]).startswith(os.path.realpath(str(data)))
    assert demo.get("/api/config").json["demo_mode"] is True
    games = demo.get("/api/games").json["games"]
    assert len(games) == 5 and "My Real Game" not in [g["title"] for g in games]
    assert sorted(g["list"] for g in games) == ["backlog", "completed", "playing", "preorder", "wishlist"]
    for g in games:
        cover = demo.get(g["cover_url"])
        assert cover.status_code == 200 and cover.mimetype == "image/svg+xml" and cover.data.startswith(b"<svg")
    assert len({g["cover_url"] for g in games}) == 5
    events = demo.get("/api/events").json["events"]
    assert len(events) == 1 and [g for g in games if g["list"] == "wishlist"][0]["event_id"] == events[0]["id"]
    stats = demo.get("/api/stats").json
    assert stats["playtime"]["total_minutes"] > 0 and stats["money"]["spent_owned"] > 0
    # write a lot in demo mode
    add(demo, title="Scratch")
    demo.delete(f"/api/games/{games[0]['id']}")
    demo.post(f"/api/games/{games[1]['id']}/sessions", json={"hours": 2})
    assert snapshot() == before                      # the real data folder is byte-for-byte unchanged

    # demo data is thrown away on restart, real data is still there
    assert len(make_app(DEMO_MODE=True).test_client().get("/api/games").json["games"]) == 5
    assert [g["title"] for g in make_app().test_client().get("/api/games").json["games"]] == ["My Real Game"]


def test_demo_dir_inside_data_dir_is_refused(tmp_path, monkeypatch, make_app):
    data = tmp_path / "data"
    data.mkdir()
    (data / "keep.txt").write_text("precious")
    monkeypatch.setenv("DEMO_DIR", str(data))        # a dangerous misconfiguration
    app = make_app(DEMO_MODE=True)
    assert (data / "keep.txt").read_text() == "precious"
    assert not os.path.realpath(app.config["DB_PATH"]).startswith(os.path.realpath(str(data)))


def test_import_from_first_version_database(tmp_path, make_app):
    """A games.db with the first app's exact layout is imported once, read-only."""
    data = tmp_path / "data"
    (data / "covers").mkdir(parents=True)
    legacy = str(data / "games.db")
    conn = sqlite3.connect(legacy)
    conn.executescript("""
        CREATE TABLE games(id INTEGER PRIMARY KEY AUTOINCREMENT, rawg_id INTEGER UNIQUE, title TEXT NOT NULL, cover TEXT,
            released TEXT, platforms TEXT, genres TEXT, metacritic INTEGER, description TEXT,
            status TEXT NOT NULL DEFAULT 'backlog', platform TEXT, preorder_date TEXT, price REAL, edition TEXT,
            priority INTEGER DEFAULT 0, notes TEXT, added_at TEXT, started_at TEXT, completed_at TEXT,
            event_id INTEGER, hltb_id INTEGER, hltb_name TEXT, hltb_main REAL, hltb_extra REAL, hltb_completionist REAL,
            hltb_checked TEXT, rawg_playtime REAL, base_price REAL, base_price_checked TEXT);
        CREATE TABLE events(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, event_date TEXT, notes TEXT);
        CREATE TABLE sessions(id INTEGER PRIMARY KEY AUTOINCREMENT, game_id INTEGER NOT NULL, played_on TEXT,
            minutes INTEGER NOT NULL, note TEXT);
        INSERT INTO events (id, name, event_date, notes) VALUES (3, 'Summer Game Fest', '2027-06-05', 'n');
        INSERT INTO games (id, rawg_id, title, cover, released, platforms, genres, metacritic, description, status,
            platform, price, edition, priority, notes, added_at, hltb_id, hltb_main, hltb_extra, hltb_completionist,
            hltb_checked, base_price)
          VALUES (7, 3498, 'Old Game', '/covers/abc.jpg', '2020-01-02', 'PC, PlayStation 5', 'Action, RPG', 90, 'd',
            'playing', 'PC', 20, 'Steelbook', 1, 'my notes', '2026-12-01T10:00:00', 5, 10, 20, 30, '2026-12-02', 60);
        INSERT INTO games (id, title, status, preorder_date, released, event_id, cover)
          VALUES (9, 'Wish', 'wishlist', NULL, '', 3, 'https://example.com/x.jpg');
        INSERT INTO sessions (game_id, played_on, minutes, note) VALUES (7, '2026-12-03', 90, 's');
    """)
    conn.commit(); conn.close()
    before = open(legacy, "rb").read()

    client = make_app().test_client()
    games = {g["title"]: g for g in client.get("/api/games").json["games"]}
    old = games["Old Game"]
    assert old["id"] == 7 and old["list"] == "playing" and old["priority"] is True and old["notes"] == "my notes"
    assert old["cover_url"] == "/covers/abc.jpg" and old["release_date"] == "2020-01-02"
    assert old["platforms"] == ["PC", "PlayStation 5"] and old["genres"] == ["Action", "RPG"]
    assert old["price_paid"] == 20 and old["base_price"] == 60 and old["edition"] == "Steelbook"
    assert old["played_minutes"] == 90
    t = old["time_to_beat"]
    assert (t["source"], t["main"], t["extra"], t["complete"]) == ("hltb", 10, 20, 30)
    assert games["Wish"]["event_id"] == 3 and games["Wish"]["cover_url"] == "/static/placeholder.svg"
    assert client.get("/api/events").json["events"][0]["date"] == "2027-06-05"
    assert open(legacy, "rb").read() == before                 # old file untouched

    # imported only once: deleting everything and restarting must not bring the games back
    client.delete("/api/games/7"); client.delete("/api/games/9")
    assert make_app().test_client().get("/api/games").json["games"] == []


# ------------------------------------------------------ Metacritic user score
def _fake_mc(calls, score=8.5, items=None):
    def fake(path, **params):
        calls.append(path)
        if path.startswith("/finder/"):
            return {"data": {"items": items if items is not None else [
                {"type": "game-title", "title": "Hades II", "slug": "hades-ii", "criticScoreSummary": {"score": 95}},
                {"type": "game-title", "title": "Hades", "slug": "hades", "criticScoreSummary": {"score": 93}},
            ]}}
        return {"data": {"item": {"score": score, "reviewCount": 5816}}}
    return fake


def test_user_score_lookup_is_cached_and_fills_critic_score(client, monkeypatch):
    from gametracker import sources
    calls = []
    monkeypatch.setattr(sources, "_mc_get", _fake_mc(calls))
    gid = client.post("/api/games", json={"title": "Hades", "list": "backlog"}).get_json()["game"]["id"]
    g = client.post(f"/api/games/{gid}/userscore", json={}).get_json()["game"]
    assert (g["user_score"], g["metacritic"], g["mc_slug"], g["mc_status"]) == (8.5, 93, "hades", "ok")
    assert calls == ["/finder/metacritic/search/Hades/web", "/reviews/metacritic/user/games/hades/stats/web"]
    client.post(f"/api/games/{gid}/userscore", json={})           # cached: no new requests
    assert len(calls) == 2
    client.post(f"/api/games/{gid}/userscore", json={"refresh": True})
    assert len(calls) == 4
    assert client.get("/api/games").get_json()["games"][0]["user_score"] == 8.5


def test_user_score_not_found_and_errors_keep_existing_values(client, monkeypatch):
    import requests
    from gametracker import sources
    gid = client.post("/api/games", json={"title": "My Homebrew Thing", "list": "backlog", "metacritic": 70}).get_json()["game"]["id"]
    assert client.patch(f"/api/games/{gid}", json={"user_score": "7.25"}).get_json()["game"]["user_score"] == 7.2
    assert client.patch(f"/api/games/{gid}", json={"user_score": 11}).status_code == 400

    def down(path, **params):
        raise requests.ConnectionError("offline")
    monkeypatch.setattr(sources, "_mc_get", down)
    r = client.post(f"/api/games/{gid}/userscore", json={}).get_json()
    assert r["game"]["mc_status"] == "error" and r["game"]["mc_checked_at"] is None and r["game"]["user_score"] == 7.2
    assert "Metacritic" in r["message"]

    monkeypatch.setattr(sources, "_mc_get", _fake_mc([]))        # only unrelated titles come back
    r = client.post(f"/api/games/{gid}/userscore", json={}).get_json()
    assert r["game"]["mc_status"] == "not_found" and r["game"]["mc_checked_at"]
    assert (r["game"]["user_score"], r["game"]["metacritic"]) == (7.2, 70)

    monkeypatch.setattr(sources, "_mc_get", lambda path, **kw: {"unexpected": ["shape"]})
    assert sources.metacritic_lookup("Hades")["status"] == "not_found"
    monkeypatch.setattr(sources, "_mc_get", _fake_mc([], score=None))
    out = sources.metacritic_lookup("Hades")                     # listed, but too few ratings for a score
    assert out["status"] == "ok" and out["user_score"] is None


def test_demo_games_are_never_looked_up_online(make_app):
    games = make_app(DEMO_MODE=True).test_client().get("/api/games").get_json()["games"]
    assert all(g["mc_checked_at"] and g["time_to_beat"]["checked_at"] for g in games)
    assert sorted(g["user_score"] for g in games if g["user_score"] is not None) == [7.2, 7.9, 8.6]


def test_old_database_gains_user_score_column(make_app, tmp_path):
    import sqlite3
    data = tmp_path / "data"
    client = make_app().test_client()
    gid = client.post("/api/games", json={"title": "Keep Me", "list": "backlog"}).get_json()["game"]["id"]
    conn = sqlite3.connect(data / "gametracker.db")
    for col in ("user_score", "mc_slug", "mc_status", "mc_checked_at"):
        conn.execute(f"ALTER TABLE games DROP COLUMN {col}")
    conn.commit(); conn.close()
    g = make_app().test_client().get(f"/api/games/{gid}").get_json()["game"]
    assert g["title"] == "Keep Me" and g["user_score"] is None


# =============================================================== 1.3.0 ===
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82")


def _add(client, **fields):
    fields.setdefault("list", "backlog")
    return client.post("/api/games", json=fields).get_json()["game"]


def test_rating_review_and_completion_fields(client):
    g = _add(client, title="Rated", list="completed")
    r = client.patch(f"/api/games/{g['id']}", json={"my_rating": "8.75", "my_review": " Great. ", "completion": "extras"})
    g = r.get_json()["game"]
    assert (g["my_rating"], g["my_review"], g["completion"]) == (8.8, "Great.", "extras")
    assert client.patch(f"/api/games/{g['id']}", json={"my_rating": 10.5}).status_code == 400
    assert client.patch(f"/api/games/{g['id']}", json={"completion": "sort of"}).status_code == 400
    g = client.patch(f"/api/games/{g['id']}", json={"my_rating": "", "my_review": "", "completion": ""}).get_json()["game"]
    assert (g["my_rating"], g["my_review"], g["completion"]) == (None, None, None)


def test_password_is_off_by_default(client):
    assert client.get("/api/auth").get_json() == {"required": False, "signed_in": True}
    assert client.get("/api/games").status_code == 200
    cfg = client.get("/api/config").get_json()
    assert cfg["auth_required"] is False and cfg["feed_token"] is None


def test_password_protects_everything_but_health_and_login(make_app):
    app = make_app(APP_PASSWORD="hunter2 ünïcode")
    c = app.test_client()
    assert c.get("/api/health").status_code == 200 and c.get("/").status_code == 200
    assert c.get("/static/app.js").status_code == 200
    assert c.get("/api/auth").get_json() == {"required": True, "signed_in": False}
    for path in ("/api/games", "/api/config", "/api/stats", "/api/backup", "/api/export.csv", "/covers/x.png",
                 "/calendar.ics", "/api/ha", "/api/version", "/api/changelog"):
        r = c.get(path)
        assert r.status_code == 401 and r.get_json()["code"] == "auth", path
    assert c.post("/api/games", json={"title": "Nope"}).status_code == 401
    assert c.post("/api/login", json={"password": "wrong"}).status_code == 401
    assert c.post("/api/login", json={"password": "hunter2 ünïcode"}).get_json() == {"signed_in": True}
    assert c.get("/api/games").status_code == 200
    token = c.get("/api/config").get_json()["feed_token"]
    assert len(token) == 32
    assert c.post("/api/logout").get_json() == {"signed_in": False}
    assert c.get("/api/games").status_code == 401

    fresh = app.test_client()                      # feeds accept the token instead of a login
    assert fresh.get(f"/calendar.ics?token={token}").status_code == 200
    assert fresh.get("/api/ha", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert fresh.get("/calendar.ics?token=nope").status_code == 401
    assert fresh.get(f"/api/games?token={token}").status_code == 401      # the token only opens the feeds

    other = make_app(APP_PASSWORD="changed").test_client()                # a new password signs everyone out
    with c.session_transaction() as sess:
        stale = dict(sess)
    with other.session_transaction() as sess:
        sess.update(stale)
    assert other.get("/api/games").status_code == 401


def test_login_locks_after_repeated_failures(make_app):
    c = make_app(APP_PASSWORD="pw").test_client()
    for _ in range(5):
        assert c.post("/api/login", json={"password": "x"}).status_code == 401
    r = c.post("/api/login", json={"password": "pw"})
    assert r.status_code == 429 and r.get_json()["code"] == "locked"


def test_backup_zip_and_exports(client, tmp_path):
    import io, sqlite3, zipfile
    g = _add(client, title="=Formula, \"quoted\"", list="playing", price_paid=10, notes="line1\nline2")
    client.post(f"/api/games/{g['id']}/sessions", json={"hours": 2, "date": "2026-03-01"})
    client.post(f"/api/games/{g['id']}/cover", data={"file": (io.BytesIO(PNG), "c.png")}, content_type="multipart/form-data")

    r = client.get("/api/backup")
    assert r.status_code == 200 and "game-tracker-backup-" in r.headers["Content-Disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.data))
    names = z.namelist()
    assert "gametracker.db" in names and "README.txt" in names and any(n.startswith("covers/custom-") for n in names)
    restored = tmp_path / "restored.db"
    restored.write_bytes(z.read("gametracker.db"))
    conn = sqlite3.connect(restored)
    assert conn.execute("SELECT title FROM games").fetchone()[0] == '=Formula, "quoted"'
    assert conn.execute("SELECT minutes FROM sessions").fetchone()[0] == 120
    conn.close()

    r = client.get("/api/export.json")
    data = r.get_json()
    assert "attachment" in r.headers["Content-Disposition"]
    # playthrough_id was added in 1.8.0 (None: this session was logged with no run in progress)
    assert data["games"][0]["sessions"] == [{"date": "2026-03-01", "minutes": 120, "note": None, "playthrough_id": None}]
    assert data["games"][0]["played_hours"] == 2

    import csv
    r = client.get("/api/export.csv")
    rows = list(csv.DictReader(io.StringIO(r.data.decode("utf-8-sig"))))
    assert rows[0]["title"] == "'=Formula, \"quoted\"" and rows[0]["notes"] == "line1\nline2"   # formula defused
    assert rows[0]["played_hours"] == "2.0" and rows[0]["price_paid"] == "10.0"
    assert make_empty_csv_has_header(client)


def make_empty_csv_has_header(client):
    for g in client.get("/api/games").get_json()["games"]:
        client.delete(f"/api/games/{g['id']}")
    return client.get("/api/export.csv").data.decode("utf-8-sig").startswith("id,title,list,")


def test_cover_upload_replace_and_remove(client, monkeypatch):
    import io, os
    from gametracker import sources
    covers = client.application.config["COVERS_DIR"]
    g = _add(client, title="Manual Game")
    up = lambda data, name="a.png": client.post(f"/api/games/{g['id']}/cover", data={"file": (io.BytesIO(data), name)},
                                                content_type="multipart/form-data")
    assert up(b"<svg onload=alert(1)>", "x.svg").status_code == 400          # not an image we accept
    assert up(b"MZ\x90\x00 fake", "evil.png").status_code == 400            # extension is not trusted
    first = up(PNG).get_json()["game"]["cover_url"]
    assert first.startswith("/covers/custom-") and first.endswith(".png")
    assert client.get(first).data == PNG
    second = up(b"\xff\xd8\xff\xe0" + b"0" * 64, "photo.bin").get_json()["game"]["cover_url"]
    assert second.endswith(".jpg") and len(os.listdir(covers)) == 1          # the old file is cleaned up

    assert client.post(f"/api/games/{g['id']}/cover", json={"url": "http://127.0.0.1:8080/x.png"}).status_code == 400
    assert client.post(f"/api/games/{g['id']}/cover", json={"url": "http://localhost/x.png"}).status_code == 400
    assert client.post(f"/api/games/{g['id']}/cover", json={"url": "file:///etc/passwd"}).status_code == 400
    assert client.post(f"/api/games/{g['id']}/cover", json={}).status_code == 400
    monkeypatch.setattr(sources, "fetch_image", lambda url: (PNG, ".png"))
    assert client.post(f"/api/games/{g['id']}/cover", json={"url": "https://example.com/a.png"}).get_json()["game"]["cover_url"].endswith(".png")

    gone = client.delete(f"/api/games/{g['id']}/cover").get_json()["game"]
    assert gone["cover_url"] == "/static/placeholder.svg" and os.listdir(covers) == []


def test_fetch_image_refuses_private_addresses_even_after_redirect(monkeypatch):
    import pytest
    from gametracker import sources

    class Resp:
        status_code = 302
        headers = {"Location": "http://192.168.1.10/admin.png"}
        def close(self): pass
    monkeypatch.setattr(sources, "_public_host", lambda host: host == "example.com")
    monkeypatch.setattr(sources.requests, "get", lambda *a, **k: Resp())
    with pytest.raises(sources.SourceError, match="public internet"):
        sources.fetch_image("https://example.com/a.png")
    assert sources._public_host("127.0.0.1") is False and sources._public_host("10.0.0.5") is False


def test_calendar_feed(client):
    from datetime import date, timedelta
    soon = (date.today() + timedelta(days=12)).isoformat()
    _add(client, title="Pre; Ordered, Game", list="preorder", release_date=soon, platform="PS5", edition="Steelbook", price_paid=69.99)
    _add(client, title="Wished " + "long " * 30, list="wishlist", release_date=soon)
    _add(client, title="Old wish", list="wishlist", release_date="2001-01-01")
    _add(client, title="Owned", list="backlog", release_date=soon)
    client.post("/api/events", json={"name": "Summer Game Fest", "date": soon})
    r = client.get("/calendar.ics")
    text = r.data.decode()
    assert r.mimetype == "text/calendar" and text.startswith("BEGIN:VCALENDAR\r\n") and text.endswith("END:VCALENDAR\r\n")
    assert text.count("BEGIN:VEVENT") == 3 and text.count("BEGIN:VALARM") == 1
    assert "SUMMARY:Pre\\; Ordered\\, Game releases (PS5\\, Steelbook)" in text
    assert f"DTSTART;VALUE=DATE:{soon.replace('-', '')}" in text and "Pre-ordered for $69.99" in text
    assert "Old wish" not in text and "Owned" not in text and "SUMMARY:Summer Game Fest" in text
    assert all(len(line.encode()) <= 75 for line in text.split("\r\n"))


def test_home_assistant_endpoint(client):
    from datetime import date, timedelta
    today = date.today()
    assert client.get("/api/ha").get_json()["next_release"] is None
    a = _add(client, title="Playing Now", list="playing")
    _add(client, title="Later", list="preorder", release_date=(today + timedelta(days=40)).isoformat())
    _add(client, title="Sooner", list="wishlist", release_date=(today + timedelta(days=3)).isoformat(), platform="PC")
    client.post(f"/api/games/{a['id']}/sessions", json={"hours": 1, "minutes": 30, "date": today.isoformat()})
    client.post(f"/api/games/{a['id']}/sessions", json={"hours": 4, "date": (today - timedelta(days=20)).isoformat()})
    d = client.get("/api/ha").get_json()
    assert d["next_release_title"] == "Sooner" and d["next_release_days"] == 3 and d["next_release"]["platform"] == "PC"
    assert [u["title"] for u in d["upcoming"]] == ["Sooner", "Later"]
    assert d["now_playing"] == ["Playing Now"] and d["current_game"] == "Playing Now"
    assert (d["hours_last_7_days"], d["hours_last_30_days"], d["hours_total"]) == (1.5, 5.5, 5.5)
    assert d["counts"] == {"playing": 1, "backlog": 0, "preorder": 1, "wishlist": 1, "completed": 0}


def test_year_in_review_completion_and_rating_stats(client):
    a = _add(client, title="Finished", list="completed", price_paid=20, my_rating=9, completion="complete")
    b = _add(client, title="Dropped", list="completed", completion="abandoned", my_rating=4)
    _add(client, title="Unset", list="completed")
    client.patch(f"/api/games/{a['id']}", json={"user_score": 8})
    client.post(f"/api/games/{a['id']}/sessions", json={"hours": 3, "date": "2025-06-01"})
    client.post(f"/api/games/{b['id']}/sessions", json={"hours": 1, "date": "2025-07-01"})
    s = client.get("/api/stats").get_json()
    by_year = {y["year"]: y for y in s["years"]}
    assert by_year[2025]["minutes"] == 240 and by_year[2025]["sessions"] == 2
    assert [t["title"] for t in by_year[2025]["top_games"]] == ["Finished", "Dropped"]
    from datetime import date
    this = by_year[date.today().year]
    assert (this["completed"], this["abandoned"], this["added"], this["spent"]) == (2, 1, 3, 20.0)
    assert {c["name"]: c["count"] for c in s["completion"]} == {"Main story": 0, "Main + extras": 0, "100%": 1, "Abandoned": 1, "Not set": 1}
    r = s["ratings"]
    assert (r["rated"], r["average_mine"], r["compared"], r["average_mine_compared"], r["average_users_compared"]) == (2, 6.5, 1, 9.0, 8.0)
    assert r["rows"][0] == {"id": a["id"], "title": "Finished", "mine": 9.0, "users": 8.0, "diff": 1.0}


def test_bulk_add_options(make_app, monkeypatch):
    from gametracker import sources
    client = make_app(RAWG_API_KEY="k").test_client()
    monkeypatch.setattr(sources, "rawg_search", lambda q, key: [{"rawg_id": 7, "title": "Hades"}, {"rawg_id": 8, "title": "Hades II"}])
    monkeypatch.setattr(sources, "rawg_details", lambda rid, key: {"title": "Hades", "rawg_slug": "hades", "release_date": "2020-09-17",
                        "cover_url": None, "platforms": ["PC"], "genres": ["Action"], "metacritic": 93, "rawg_playtime": 20, "description": "d"})
    r = client.post("/api/games", json={"title": "hades", "list": "backlog", "match": True, "skip_duplicate": True})
    g = r.get_json()["game"]
    assert r.status_code == 201 and (g["title"], g["rawg_id"], g["metacritic"]) == ("Hades", 7, 93)
    again = client.post("/api/games", json={"title": "HADES!", "match": True, "skip_duplicate": True})
    assert again.status_code == 200 and again.get_json()["duplicate"] is True
    monkeypatch.setattr(sources, "rawg_search", lambda q, key: [{"rawg_id": 9, "title": "Something Else Entirely"}])
    g = client.post("/api/games", json={"title": "My Obscure Game", "match": True, "skip_duplicate": True}).get_json()["game"]
    assert g["rawg_id"] is None and g["title"] == "My Obscure Game"

    monkeypatch.setattr(sources, "steam_cover", lambda appid, d: None)
    g = client.post("/api/games", json={"title": "Steam Thing", "steam_appid": 440, "steam_cover": True, "played_minutes": 600,
                                         "played_note": "Imported from Steam", "skip_lookup": True}).get_json()["game"]
    assert g["played_minutes"] == 600
    sess = client.get(f"/api/games/{g['id']}/sessions").get_json()["sessions"]
    assert sess[0]["date"] is None and sess[0]["note"] == "Imported from Steam"
    assert client.get("/api/stats").get_json()["playtime"]["last_30_days_minutes"] == 0   # undated total stays out of charts
    dup = client.post("/api/games", json={"title": "Renamed On Steam", "steam_appid": 440, "skip_duplicate": True})
    assert dup.get_json()["duplicate"] is True and len(client.get("/api/games").get_json()["games"]) == 3


def test_steam_library_preview(make_app, monkeypatch):
    from gametracker import sources
    assert make_app().test_client().get("/api/import/steam?profile=x").status_code == 503
    client = make_app(STEAM_API_KEY="k").test_client()
    _add(client, title="Portal 2")
    calls = []

    def fake(path, key, **params):
        calls.append((path, params))
        if "ResolveVanityURL" in path:
            return {"steamid": "76561198000000001"} if params["vanityurl"] == "gaben" else {}
        return {"games": [{"appid": 620, "name": "Portal 2", "playtime_forever": 30}, {"appid": 440, "name": "Team Fortress 2", "playtime_forever": 900},
                          {"appid": 1, "name": ""}]}
    monkeypatch.setattr(sources, "_steam_api", fake)
    games = client.get("/api/import/steam?profile=https://steamcommunity.com/id/gaben/").get_json()["games"]
    assert games == [{"appid": 440, "title": "Team Fortress 2", "minutes": 900, "already": False},
                     {"appid": 620, "title": "Portal 2", "minutes": 30, "already": True}]
    assert calls[1][1]["steamid"] == "76561198000000001"
    client.get("/api/import/steam?profile=https://steamcommunity.com/profiles/76561198000000002")
    assert calls[-1][1]["steamid"] == "76561198000000002" and len(calls) == 3
    assert client.get("/api/import/steam?profile=nobody").status_code == 502
    monkeypatch.setattr(sources, "_steam_api", lambda path, key, **p: {})
    r = client.get("/api/import/steam?profile=76561198000000002")
    assert r.status_code == 502 and "private" in r.get_json()["error"]


def test_changelog_parsing_and_endpoint(client, monkeypatch):
    from gametracker import version
    text = "# What's new\n\n## 2.0.0 - 2027-01-01\n- New thing\n  wrapped line\n- Another\n\n## 1.3.0 - 2026-12-19\n- Older\n"
    entries = version.parse_changelog(text)
    assert entries[0] == {"version": "2.0.0", "date": "2027-01-01", "items": ["New thing wrapped line", "Another"]}
    d = client.get("/api/changelog").get_json()
    assert d["version"] == d["current"][0]["version"] and d["current"][0]["items"] and d["newer"] == []
    assert client.get("/api/version").get_json()["version"] == d["version"]

    class R:
        status_code = 200
    R.text = text.replace("1.3.0", d["version"])
    monkeypatch.setattr(version, "version_info", lambda force=False: {"update_available": True, "repo": "o/r"})
    monkeypatch.setattr(version.requests, "get", lambda *a, **k: R())
    monkeypatch.setitem(version._notes_cache, "entries", None)
    newer = client.get("/api/changelog").get_json()["newer"]
    assert [e["version"] for e in newer] == ["2.0.0"]


def test_old_upgrade_backups_are_pruned(tmp_path):
    from gametracker import db
    path = str(tmp_path / "gametracker.db")
    for i in range(8):
        open(f"{path}.pre-upgrade-2026010{i}-000000.bak", "w").close()
    assert db.prune_backups(path) == 3
    left = sorted(p.name for p in tmp_path.iterdir())
    assert len(left) == 5 and left[0].endswith("20260103-000000.bak")


def test_steam_search_and_add(make_app, monkeypatch):
    app = make_app()
    c = app.test_client()
    png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360f8cfc0f01f00050001ff89993d1d0000000049454e44ae426082")

    def fake_get(url, params=None, **kw):
        if "storesearch" in url:
            assert params["term"] == "causal loop"
            return FakeResp(payload={"items": [
                {"type": "app", "id": 3374460, "name": "Causal Loop", "platforms": {"windows": True, "mac": False}},
                {"type": "bundle", "id": 5, "name": "Some bundle"}]})
        if "appdetails" in url:
            return FakeResp(payload={"3374460": {"success": True, "data": {
                "name": "Causal Loop", "short_description": "Break the <b>loop</b> &amp; survive.", "is_free": False,
                "release_date": {"coming_soon": False, "date": "Apr 23, 2026"}, "platforms": {"windows": True},
                "genres": [{"id": "1", "description": "Action"}, {"id": "25", "description": "Adventure"}],
                "price_overview": {"initial": 1999, "final": 1499, "currency": "USD"},
                "header_image": "https://shared.akamai.steamstatic.com/x/header.jpg"}}})
        resp = FakeResp(content=png, ctype="image/png")
        resp.content = png
        return resp
    monkeypatch.setattr(sources.requests, "get", fake_get)

    r = c.get("/api/search?q=causal loop&source=steam")       # works without a RAWG key
    assert r.status_code == 200
    res = r.get_json()["results"]
    assert [x["title"] for x in res] == ["Causal Loop"] and res[0]["steam_appid"] == 3374460 and res[0]["platforms"] == ["PC"]
    assert c.get("/api/search?q=causal loop").status_code == 503  # RAWG still needs its key

    r = c.post("/api/games", json={"steam_lookup": 3374460, "list": "wishlist"})
    assert r.status_code == 201, r.get_json()
    g = r.get_json()["game"]
    assert g["title"] == "Causal Loop" and g["steam_appid"] == 3374460 and g["list"] == "wishlist"
    assert g["release_date"] == "2026-04-23" and g["genres"] == ["Action", "Adventure"] and g["platforms"] == ["PC"]
    assert g["base_price"] == 19.99 and g["price_paid"] is None and g["platform"] == "PC"
    assert g["description"] == "Break the loop & survive."
    assert g["cover"] and g["cover"].startswith("steam-3374460")
    assert c.get(g["cover_url"]).status_code == 200

    assert c.post("/api/games", json={"steam_lookup": "abc"}).status_code == 400
    monkeypatch.setattr(sources.requests, "get", lambda *a, **k: FakeResp(payload={"1": {"success": False}}))
    assert c.post("/api/games", json={"steam_lookup": 1}).status_code == 502


def test_steam_date_formats():
    assert sources._steam_date("Mar 5, 2024") == "2024-03-05"
    assert sources._steam_date("5 Mar, 2024") == "2024-03-05"
    assert sources._steam_date("Coming soon") is None and sources._steam_date("Q1 2027") is None and sources._steam_date(None) is None
