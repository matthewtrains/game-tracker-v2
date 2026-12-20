"""Release 1.6.0 through the real app: trash, purchase details, backups, source health, installable app."""
import io
import json
import os
import sqlite3
from datetime import datetime, timedelta

import pytest

from gametracker import addons, health, sources, version
from tests.test_api import PNG, FakeResp, _add


@pytest.fixture(autouse=True)
def _reset_backup_state():
    addons.STATE.update(last_ok=None, last_error=None, pid=None)
    yield
    addons.STATE.update(last_ok=None, last_error=None, pid=None)


# ------------------------------------------------------------------ trash --
def test_delete_and_restore_through_the_real_app(client):
    covers = client.application.config["COVERS_DIR"]
    g = _add(client, title="Real Delete", list="playing", price_paid=20, notes="keep me")
    assert client.post(f"/api/games/{g['id']}/sessions", json={"hours": 2, "date": "2026-12-01", "note": "first"}).status_code == 201
    assert client.post(f"/api/games/{g['id']}/sessions", json={"minutes": 30, "date": "2026-12-02"}).status_code == 201
    cover = client.post(f"/api/games/{g['id']}/cover", data={"file": (io.BytesIO(PNG), "c.png")},
                        content_type="multipart/form-data").get_json()["game"]["cover_url"]
    name = cover.rsplit("/", 1)[1]

    assert client.delete(f"/api/games/{g['id']}").status_code == 200
    assert client.get(f"/api/games/{g['id']}").status_code == 404
    assert not os.path.exists(os.path.join(covers, name))          # the live cover is removed as before
    items = client.get("/api/trash").get_json()["items"]
    assert len(items) == 1 and items[0]["title"] == "Real Delete" and items[0]["played_minutes"] == 150
    assert items[0]["list"] == "playing" and items[0]["cover"] == name

    r = client.post(f"/api/trash/{items[0]['id']}/restore")
    assert r.status_code == 200 and r.get_json()["restored_game_id"] == g["id"]
    back = client.get(f"/api/games/{g['id']}").get_json()
    assert back["game"]["title"] == "Real Delete" and back["game"]["notes"] == "keep me" and back["game"]["price_paid"] == 20
    assert back["game"]["played_minutes"] == 150
    assert sorted((s["date"], s["minutes"], s["note"]) for s in back["sessions"]) == \
        [("2026-12-01", 120, "first"), ("2026-12-02", 30, None)]
    assert back["game"]["cover_url"] == cover and client.get(cover).data == PNG
    assert client.get("/api/trash").get_json()["items"] == []


def test_trash_and_new_endpoints_need_login_when_password_set(make_app):
    c = make_app(APP_PASSWORD="pw").test_client()
    for path in ("/api/trash", "/api/backups", "/api/stats/spending", "/api/health/sources"):
        assert c.get(path).status_code == 401, path
    assert c.post("/api/trash/empty").status_code == 401
    assert c.post("/api/health/sources/test").status_code == 401
    assert c.patch("/api/games/1/purchase", json={"store": "x"}).status_code == 401
    # what is needed before login to install the app stays reachable
    for path in ("/sw.js", "/static/manifest.webmanifest", "/static/icons/icon-192.png", "/static/icons/apple-touch-icon.png"):
        assert c.get(path).status_code == 200, path


def test_unauthenticated_delete_does_not_reach_the_trash(make_app):
    app = make_app(APP_PASSWORD="pw")
    c = app.test_client()
    c.post("/api/login", json={"password": "pw"})
    gid = _add(c, title="Protected")["id"]
    stranger = app.test_client()
    assert stranger.delete(f"/api/games/{gid}").status_code == 401
    assert c.get("/api/trash").get_json()["items"] == []
    assert c.get(f"/api/games/{gid}").status_code == 200


# -------------------------------------------------------- purchase details --
def test_purchase_details_patch_edit_and_export(client):
    g = _add(client, title="Bought", list="backlog", price_paid=30)
    r = client.patch(f"/api/games/{g['id']}/purchase", json={"purchase_date": "2026-11-27", "store": " Target ", "format": "physical"})
    assert r.status_code == 200 and r.get_json() == {"purchase_date": "2026-11-27", "store": "Target", "format": "physical"}
    game = client.get(f"/api/games/{g['id']}").get_json()["game"]
    assert (game["purchase_date"], game["store"], game["format"]) == ("2026-11-27", "Target", "physical")
    # the normal edit endpoint validates the same fields
    assert client.patch(f"/api/games/{g['id']}", json={"format": "cartridge"}).status_code == 400
    assert client.patch(f"/api/games/{g['id']}", json={"purchase_date": "27/11/2026"}).status_code == 400
    assert client.patch(f"/api/games/{g['id']}", json={"store": ""}).get_json()["game"]["store"] is None

    rows = client.get("/api/export.csv").data.decode("utf-8-sig").splitlines()
    head = rows[0].split(",")
    assert head[-3:] == ["purchase_date", "store", "format"] and head[:3] == ["id", "title", "list"]
    assert head[head.index("description") + 1] == "purchase_date"      # appended after the old last column
    exported = json.loads(client.get("/api/export.json").data)["games"][0]
    assert exported["purchase_date"] == "2026-11-27" and exported["format"] == "physical"


def test_games_added_from_steam_default_to_steam_digital(client, monkeypatch):
    def fake_get(url, params=None, **kw):
        if "appdetails" in url:
            return FakeResp(payload={"620": {"success": True, "data": {"name": "Portal 2", "platforms": {"windows": True},
                                                                       "release_date": {"date": "Apr 18, 2011"}}}})
        return FakeResp(content=PNG, ctype="image/png")
    monkeypatch.setattr(sources.requests, "get", fake_get)
    g = client.post("/api/games", json={"steam_lookup": 620}).get_json()["game"]
    assert g["store"] == "Steam" and g["format"] == "digital"
    g2 = client.post("/api/games", json={"steam_lookup": 620, "store": "Humble", "format": "digital"}).get_json()["game"]
    assert g2["store"] == "Humble"          # what the user picks wins


def test_spending_endpoint_through_the_real_app(client):
    today = datetime.now().date()
    a = _add(client, title="A", list="completed", price_paid=40)
    b = _add(client, title="B", list="preorder", price_paid=70)
    _add(client, title="C", list="wishlist", price_paid=5)
    client.patch(f"/api/games/{a['id']}/purchase", json={"purchase_date": today.isoformat(), "store": "Steam", "format": "digital"})
    client.patch(f"/api/games/{b['id']}/purchase", json={"store": "Best Buy", "format": "physical"})
    s = client.get("/api/stats/spending").get_json()
    assert s["total"] == 40 and s["count"] == 1 and s["preorders"] == {"total": 70, "count": 1}
    assert s["by_month"][-1] == {"month": today.isoformat()[:7], "total": 40}
    assert s["stores_used"] == ["Best Buy", "Steam"]


# ---------------------------------------------------------------- backups --
def test_backups_through_the_real_app(client):
    app = client.application
    _add(client, title="Backed up")
    r = client.post("/api/backups/run")
    assert r.status_code == 200
    name = r.get_json()["name"]
    info = client.get("/api/backups").get_json()
    assert [b["name"] for b in info["backups"]] == [name] and info["enabled"] is True and info["last_ok"]
    folder = os.path.join(app.config["STORAGE_ROOT"], "backups")
    assert os.path.exists(os.path.join(folder, ".status.json"))       # shared by all gunicorn workers
    addons.STATE.update(last_ok=None)
    assert client.get("/api/backups").get_json()["last_ok"]          # read back from the file
    assert client.get(f"/api/backups/{name}").data[:2] == b"PK"
    # the manual backup zip never contains the backups folder
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(client.get("/api/backup").data))
    assert not [n for n in z.namelist() if "backups" in n]


def test_backup_runs_once_when_two_workers_race(client):
    app = client.application
    assert addons.run_backup(app, only_if_due=True)
    assert addons.run_backup(app, only_if_due=True) is None        # today's backup already exists


def test_demo_mode_hides_backups_and_never_writes_them(make_app, tmp_path):
    c = make_app(DEMO_MODE=True).test_client()
    info = c.get("/api/backups").get_json()
    assert info["enabled"] is False and info["demo"] is True and info["backups"] == []
    assert c.post("/api/backups/run").status_code == 400
    assert not os.path.exists(tmp_path / "data" / "backups")


# --------------------------------------------------------- source health --
def test_source_health_records_success_not_found_and_failure(client, monkeypatch):
    # success
    monkeypatch.setattr(sources.requests, "get", lambda *a, **k: FakeResp(payload={"items": []}))
    assert sources.steam_search("nothing") == []
    st = {s["source"]: s for s in client.get("/api/health/sources").get_json()["sources"]}
    assert st["steam_search"]["status"] == "ok" and st["steam_search"]["ok_count"] == 1
    assert st["hltb"]["status"] == "unknown" and st["rawg"]["status"] == "off"
    # "not found" from Steam details is still a healthy lookup
    monkeypatch.setattr(sources.requests, "get", lambda *a, **k: FakeResp(payload={"1": {"success": False}}))
    with pytest.raises(sources.NotFound):
        sources.steam_details(1)
    st = {s["source"]: s for s in client.get("/api/health/sources").get_json()["sources"]}
    assert st["steam_search"]["status"] == "ok" and st["steam_search"]["fail_count"] == 0
    # a network error after a recent success is "degraded", with a plain hint
    import requests

    def boom(*a, **k):
        raise requests.ConnectionError("no route")
    monkeypatch.setattr(sources.requests, "get", boom)
    with pytest.raises(sources.SourceError):
        sources.steam_search("x")
    st = {s["source"]: s for s in client.get("/api/health/sources").get_json()["sources"]}
    assert st["steam_search"]["status"] == "degraded" and "ConnectionError" in st["steam_search"]["last_error"]
    assert st["steam_search"]["hint"]
    # HLTB / Metacritic report errors as a status instead of raising
    monkeypatch.setattr(sources, "_hltb_search", lambda t: [])
    assert sources.hltb_lookup("x")["status"] == "not_found"
    monkeypatch.setattr(sources, "_mc_get", lambda *a, **k: (_ for _ in ()).throw(requests.HTTPError("503")))
    assert sources.metacritic_lookup("x")["status"] == "error"
    st = {s["source"]: s for s in client.get("/api/health/sources").get_json()["sources"]}
    assert st["hltb"]["status"] == "ok" and st["metacritic"]["status"] == "down"
    assert "unofficial" in st["metacritic"]["hint"].lower()


def test_source_health_status_rules():
    now = datetime(2026, 12, 20, 12, 0, 0)
    iso = lambda d: (now - d).isoformat(timespec="seconds")     # noqa: E731
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE source_health (source TEXT PRIMARY KEY, last_ok_at TEXT, last_error_at TEXT, last_error TEXT, "
              "ok_count INTEGER, fail_count INTEGER)")
    c.execute("INSERT INTO source_health VALUES ('rawg', ?, ?, 'x', 1, 1)", (iso(timedelta(hours=1)), iso(timedelta(hours=2))))
    c.execute("INSERT INTO source_health VALUES ('steam_search', ?, ?, 'x', 1, 1)", (iso(timedelta(days=2)), iso(timedelta(hours=1))))
    c.execute("INSERT INTO source_health VALUES ('steam_price', ?, ?, 'x', 1, 1)", (iso(timedelta(days=9)), iso(timedelta(hours=1))))
    c.execute("INSERT INTO source_health VALUES ('hltb', NULL, ?, 'x', 0, 1)", (iso(timedelta(hours=1)),))
    st = {s["source"]: s["status"] for s in health.status(c, rawg_key=True, update_check=False, now=now)}
    assert st == {"rawg": "ok", "steam_search": "degraded", "steam_price": "down", "hltb": "down",
                  "metacritic": "unknown", "update_check": "off"}


def test_source_health_probe_runs_every_configured_source(make_app, monkeypatch):
    c = make_app(RAWG_API_KEY="k").test_client()
    seen = []

    def fake_get(url, params=None, **kw):
        seen.append(url)
        if "api.rawg.io" in url:
            return FakeResp(payload={"results": []})
        if "storesearch" in url:
            return FakeResp(payload={"items": [{"type": "app", "id": 620, "name": "Portal 2", "price": {"initial": 999}}]})
        if "appdetails" in url:
            return FakeResp(payload={"620": {"success": True, "data": {"price_overview": {"initial": 999}}}})
        raise AssertionError(url)
    monkeypatch.setattr(sources.requests, "get", fake_get)
    monkeypatch.setattr(sources, "_hltb_search", lambda t: [])
    monkeypatch.setattr(sources, "_mc_get", lambda *a, **k: None)
    out = c.post("/api/health/sources/test").get_json()
    res = {r["source"]: r for r in out["results"]}
    assert res["rawg"]["ok"] and res["steam_search"]["ok"] and res["steam_price"]["ok"]
    assert res["hltb"]["ok"] and res["metacritic"]["ok"]
    assert res["update_check"]["skipped"] is True          # local build: nothing to compare against
    st = {s["source"]: s["status"] for s in out["sources"]}
    assert st["rawg"] == st["steam_search"] == st["steam_price"] == st["hltb"] == st["metacritic"] == "ok"
    assert any("api.rawg.io" in u for u in seen)


def test_update_check_is_recorded(make_app, monkeypatch):
    c = make_app().test_client()
    monkeypatch.setenv("APP_COMMIT", "a" * 40)
    monkeypatch.setenv("GITHUB_REPO", "someone/game-tracker")
    monkeypatch.setattr(version, "_cache", {"at": 0.0, "data": None})
    monkeypatch.setattr(version.requests, "get", lambda *a, **k: FakeResp(status=500, payload={}))
    assert c.get("/api/version").get_json()["check"] == "failed"
    st = {s["source"]: s for s in c.get("/api/health/sources").get_json()["sources"]}
    assert st["update_check"]["status"] == "down" and "500" in st["update_check"]["last_error"]


def test_demo_mode_source_health_is_fictional_and_offline(make_app, monkeypatch):
    def no_network(*a, **k):
        raise AssertionError("demo mode must not make live calls")
    monkeypatch.setattr(sources.requests, "get", no_network)
    c = make_app(DEMO_MODE=True).test_client()
    st = c.get("/api/health/sources").get_json()
    assert st["demo"] is True and {s["status"] for s in st["sources"]} == {"ok"}
    out = c.post("/api/health/sources/test").get_json()
    assert all(r["ok"] for r in out["results"])


def test_demo_data_has_purchase_details_and_trash_works(make_app):
    c = make_app(DEMO_MODE=True).test_client()
    games = c.get("/api/games").get_json()["games"]
    owned = [g for g in games if g["list"] in ("playing", "backlog", "completed", "preorder")]
    assert owned and all(g["store"] and g["format"] in ("digital", "physical") for g in owned)
    assert all(g["purchase_date"] for g in owned if g["list"] != "preorder")
    s = c.get("/api/stats/spending").get_json()
    assert s["total"] > 0 and s["by_store"] and s["preorders"]["count"] == 1
    gid = owned[0]["id"]
    c.delete(f"/api/games/{gid}")
    tid = c.get("/api/trash").get_json()["items"][0]["id"]
    assert c.post(f"/api/trash/{tid}/restore").status_code == 200


# --------------------------------------------------------- installable app --
def test_service_worker_and_manifest(client):
    r = client.get("/sw.js")
    assert r.status_code == 200 and r.mimetype == "text/javascript"
    assert r.headers["Service-Worker-Allowed"] == "/" and "no-cache" in r.headers["Cache-Control"]
    body = r.get_data(as_text=True)
    ver = version.local_changelog()[0]["version"]
    assert "__APP_VERSION__" not in body and f"gt-{ver}-dev" in body
    assert "/api/" in body                       # API calls are explicitly never cached
    m = client.get("/static/manifest.webmanifest")
    assert m.status_code == 200
    data = json.loads(m.data)
    assert data["start_url"] == "/" and data["scope"] == "/" and data["display"] == "standalone"
    assert data["short_name"] == "Games" and data["name"] == "Game Tracker"
    sizes = {(i["sizes"], i.get("purpose", "any")) for i in data["icons"]}
    assert {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= sizes
    for icon in data["icons"]:
        png = client.get(icon["src"]).data
        assert png[:8] == b"\x89PNG\r\n\x1a\n", icon["src"]
    html = client.get("/").get_data(as_text=True)
    for needle in ('rel="manifest"', 'rel="apple-touch-icon"', 'name="theme-color"', "viewport-fit=cover",
                   'name="apple-mobile-web-app-capable"'):
        assert needle in html, needle


# --------------------------------------------------------------- upgrades --
def test_database_from_150_upgrades_cleanly(tmp_path, make_app):
    """A database shaped exactly like 1.5.0 (no purchase columns, no trash or source_health tables)."""
    from gametracker import db as dbm
    data = tmp_path / "data"
    data.mkdir()
    path = str(data / "gametracker.db")
    old = {t: [c for c in cols if c[0] not in ("purchase_date", "store", "format")]
           for t, cols in dbm.SCHEMA.items() if t in ("events", "games", "sessions")}
    conn = sqlite3.connect(path)
    for t, cols in old.items():
        conn.execute(f"CREATE TABLE {t} ({', '.join(f'{n} {d}' for n, d in cols)})")
    conn.execute("INSERT INTO events (name, date) VALUES ('Showcase', '2026-06-01')")
    conn.execute("INSERT INTO games (title, list, price_paid, notes, my_rating, event_id, platforms) "
                 "VALUES ('Kept', 'completed', 12.5, 'old note', 8.5, 1, '[\"PC\"]')")
    conn.execute("INSERT INTO sessions (game_id, date, minutes, note) VALUES (1, '2026-05-01', 75, 's')")
    conn.commit()
    before = [tuple(r) for r in conn.execute("SELECT * FROM games")]
    conn.close()

    c = make_app().test_client()
    g = c.get("/api/games").get_json()["games"][0]
    assert (g["title"], g["list"], g["price_paid"], g["notes"], g["my_rating"], g["event_id"], g["platforms"]) == \
        ("Kept", "completed", 12.5, "old note", 8.5, 1, ["PC"])
    assert g["played_minutes"] == 75 and g["purchase_date"] is None and g["store"] is None and g["format"] is None
    conn = sqlite3.connect(path)
    after = [tuple(r) for r in conn.execute("SELECT * FROM games")]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    conn.close()
    assert after[0][:len(before[0])] == before[0] and after[0][len(before[0]):] == (None, None, None)
    assert {"trash", "source_health"} <= tables
    assert [f for f in os.listdir(data) if f.endswith(".bak")]          # safety copy before the upgrade
    assert c.patch(f"/api/games/{g['id']}/purchase", json={"format": "digital"}).status_code == 200
    assert c.get("/api/trash").get_json()["items"] == [] and c.get("/api/stats/spending").get_json()["total"] == 12.5
