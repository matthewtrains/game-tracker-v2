"""Tests for the add-ons (trash, backups, purchase details). Self-contained: builds its own tiny app."""
import os
import sqlite3
import zipfile
from datetime import date, datetime, timedelta

import pytest
from flask import Flask, jsonify

from gametracker import addons
from gametracker import db as dbm


@pytest.fixture
def env(tmp_path):
    root = str(tmp_path)
    db_path = os.path.join(root, "gametracker.db")
    covers = os.path.join(root, "covers")
    os.makedirs(covers)
    dbm.migrate(db_path, backup=False)
    app = Flask(__name__)
    app.config.update(TESTING=True, DB_PATH=db_path, COVERS_DIR=covers, STORAGE_ROOT=root)

    @app.delete("/api/games/<int:gid>")
    def fake_delete(gid):          # stands in for the real delete handler
        conn = dbm.connect(db_path)
        conn.execute("DELETE FROM sessions WHERE game_id=?", (gid,))
        conn.execute("DELETE FROM games WHERE id=?", (gid,))
        conn.commit()
        conn.close()
        for f in os.listdir(covers):
            os.remove(os.path.join(covers, f))
        return jsonify({"deleted": gid})

    addons.register(app)
    conn = dbm.connect(db_path)
    return app, app.test_client(), conn, root, covers


def add_game(conn, covers, title="Hades", **kw):
    fields = {"title": title, "list": "backlog", "cover": "rawg-1.jpg", "rawg_id": 1}
    fields.update(kw)
    cur = conn.execute(f"INSERT INTO games ({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
                       list(fields.values()))
    conn.execute("INSERT INTO sessions (game_id, date, minutes, note) VALUES (?,?,?,?)", (cur.lastrowid, "2026-12-01", 90, "n"))
    conn.commit()
    if fields.get("cover"):
        with open(os.path.join(covers, fields["cover"]), "wb") as f:
            f.write(b"img")
    return cur.lastrowid


def test_ensure_schema_is_idempotent_and_adds_columns(env):
    _, _, conn, _, _ = env
    addons.ensure_schema(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(games)")}
    assert {"purchase_date", "store", "format"} <= cols


def test_delete_goes_to_trash_and_restores_with_sessions_and_cover(env):
    _, client, conn, root, covers = env
    gid = add_game(conn, covers)
    assert client.delete(f"/api/games/{gid}").status_code == 200
    assert conn.execute("SELECT COUNT(*) FROM games").fetchone()[0] == 0
    assert not os.path.exists(os.path.join(covers, "rawg-1.jpg"))
    items = client.get("/api/trash").get_json()["items"]
    assert [i["title"] for i in items] == ["Hades"] and items[0]["played_minutes"] == 90
    r = client.post(f"/api/trash/{items[0]['id']}/restore")
    assert r.status_code == 200
    row = conn.execute("SELECT * FROM games").fetchone()
    assert row["title"] == "Hades" and row["id"] == gid
    assert conn.execute("SELECT SUM(minutes) FROM sessions WHERE game_id=?", (row["id"],)).fetchone()[0] == 90
    assert os.path.exists(os.path.join(covers, "rawg-1.jpg"))
    assert client.get("/api/trash").get_json()["items"] == []
    assert not os.path.exists(os.path.join(root, "trash-covers", "rawg-1.jpg"))


def test_restore_conflicts_and_missing(env):
    _, client, conn, _, covers = env
    gid = add_game(conn, covers)
    client.delete(f"/api/games/{gid}")
    add_game(conn, covers, title="Hades again")          # same rawg_id now in use
    tid = client.get("/api/trash").get_json()["items"][0]["id"]
    assert client.post(f"/api/trash/{tid}/restore").status_code == 409
    assert client.post("/api/trash/999/restore").status_code == 404
    assert client.delete("/api/trash/999").status_code == 404


def test_restore_drops_missing_event(env):
    _, client, conn, _, covers = env
    conn.execute("INSERT INTO events (id, name) VALUES (5, 'SGF')")
    gid = add_game(conn, covers, event_id=5, list="wishlist")
    client.delete(f"/api/games/{gid}")
    conn.execute("DELETE FROM events")
    conn.commit()
    tid = client.get("/api/trash").get_json()["items"][0]["id"]
    client.post(f"/api/trash/{tid}/restore")
    assert conn.execute("SELECT event_id FROM games").fetchone()[0] is None


def test_delete_forever_empty_and_old_entries_purged(env):
    _, client, conn, root, covers = env
    a = add_game(conn, covers, title="A", rawg_id=1, cover="a.jpg")
    b = add_game(conn, covers, title="B", rawg_id=2, cover="b.jpg")
    client.delete(f"/api/games/{a}")
    client.delete(f"/api/games/{b}")
    items = client.get("/api/trash").get_json()["items"]
    assert len(items) == 2
    assert client.delete(f"/api/trash/{items[0]['id']}").status_code == 200
    assert len(os.listdir(os.path.join(root, "trash-covers"))) == 1
    old = (datetime.now() - timedelta(days=addons.TRASH_DAYS + 1)).isoformat(timespec="seconds")
    conn.execute("UPDATE trash SET deleted_at=?", (old,))
    conn.commit()
    assert client.get("/api/trash").get_json()["items"] == []
    assert os.listdir(os.path.join(root, "trash-covers")) == []
    add_game(conn, covers, title="C", rawg_id=3, cover="c.jpg")
    client.delete("/api/games/3")
    assert client.post("/api/trash/empty").get_json()["removed"] >= 0


def test_deleting_unknown_game_adds_nothing_to_trash(env):
    _, client, conn, _, _ = env
    client.delete("/api/games/42")
    assert client.get("/api/trash").get_json()["items"] == []


def test_backup_is_consistent_zip_and_pruned(env):
    app, client, conn, root, covers = env
    add_game(conn, covers)
    folder = addons.backups_dir(root)
    for day in range(1, 6):
        addons.make_backup(app.config["DB_PATH"], covers, folder, keep=3, today=date(2026, 12, day))
    names = [b["name"] for b in addons.list_backups(folder)]
    assert names == ["gametracker-2026-12-05.zip", "gametracker-2026-12-04.zip", "gametracker-2026-12-03.zip"]
    with zipfile.ZipFile(os.path.join(folder, names[0])) as z:
        assert set(z.namelist()) == {"gametracker.db", "covers/rawg-1.jpg"}
        z.extract("gametracker.db", root + "/x")
    assert sqlite3.connect(root + "/x/gametracker.db").execute("SELECT title FROM games").fetchone()[0] == "Hades"
    assert not [f for f in os.listdir(folder) if f.endswith(".tmp")]


def test_backup_without_covers_and_due_logic(env):
    app, _, conn, root, covers = env
    add_game(conn, covers)
    folder = addons.backups_dir(root)
    d = date(2026, 12, 20)
    assert addons.backup_due(folder, d)
    addons.make_backup(app.config["DB_PATH"], covers, folder, include_covers=False, today=d)
    assert not addons.backup_due(folder, d)
    assert addons.backup_due(folder, d + timedelta(days=1))
    with zipfile.ZipFile(os.path.join(folder, "gametracker-2026-12-20.zip")) as z:
        assert z.namelist() == ["gametracker.db"]


def test_backup_endpoints(env):
    app, client, conn, root, covers = env
    add_game(conn, covers)
    r = client.post("/api/backups/run")
    assert r.status_code == 200
    name = r.get_json()["name"]
    info = client.get("/api/backups").get_json()
    assert info["enabled"] and [b["name"] for b in info["backups"]] == [name] and info["last_ok"]
    dl = client.get(f"/api/backups/{name}")
    assert dl.status_code == 200 and dl.data[:2] == b"PK"
    for bad in ("../gametracker.db", "gametracker-2026-12-20.zip.bak", "x.zip"):
        assert client.get(f"/api/backups/{bad}").status_code == 404
    assert client.get("/api/backups/gametracker-2000-01-01.zip").status_code == 404


def test_failed_backup_is_reported_not_raised(env):
    app, client, _, _, _ = env
    app.config["DB_PATH"] = "/nonexistent/dir/x.db"
    assert client.post("/api/backups/run").status_code == 500
    assert "last_error" in client.get("/api/backups").get_json()
    addons.STATE.update(last_error=None)


def test_demo_mode_turns_backups_off(env):
    app, client, _, _, _ = env
    app.config["DEMO_MODE"] = True
    assert client.get("/api/backups").get_json()["enabled"] is False
    assert client.post("/api/backups/run").status_code == 400


def test_purchase_fields_validation():
    f = addons.clean_purchase_fields({"purchase_date": "2026-02-03", "store": "  Steam ", "format": "digital"})
    assert f == {"purchase_date": "2026-02-03", "store": "Steam", "format": "digital"}
    assert addons.clean_purchase_fields({"store": "", "format": "", "purchase_date": ""}) == \
        {"store": None, "format": None, "purchase_date": None}
    for bad in ({"purchase_date": "03/02/2026"}, {"purchase_date": "2026-13-40"}, {"format": "disc"}):
        with pytest.raises(addons.AddonError):
            addons.clean_purchase_fields(bad)


def test_purchase_endpoint(env):
    _, client, conn, _, covers = env
    gid = add_game(conn, covers)
    r = client.patch(f"/api/games/{gid}/purchase", json={"purchase_date": "2026-11-27", "store": "Steam", "format": "digital"})
    assert r.status_code == 200 and r.get_json()["store"] == "Steam"
    assert conn.execute("SELECT format FROM games").fetchone()[0] == "digital"
    assert client.patch(f"/api/games/{gid}/purchase", json={"format": "x"}).status_code == 400
    assert client.patch("/api/games/99/purchase", json={"store": "x"}).status_code == 404
    assert client.patch(f"/api/games/{gid}/purchase", data="nope").status_code == 400


def test_spending_stats():
    rows = [
        {"list": "completed", "price_paid": 59.99, "purchase_date": "2026-12-01", "store": "Steam", "format": "digital"},
        {"list": "backlog", "price_paid": 20.0, "purchase_date": "2025-06-10", "store": "Steam", "format": "digital"},
        {"list": "playing", "price_paid": 30.0, "purchase_date": None, "store": None, "format": "physical"},
        {"list": "preorder", "price_paid": 70.0, "purchase_date": None, "store": "Target", "format": "physical"},
        {"list": "wishlist", "price_paid": 10.0, "purchase_date": None, "store": None, "format": None},
        {"list": "backlog", "price_paid": None, "purchase_date": "2026-01-01", "store": "GOG", "format": None},
    ]
    s = addons.spending_stats(rows, today=date(2026, 12, 20))
    assert s["total"] == 109.99 and s["count"] == 3
    assert s["by_year"] == [{"year": "2026", "total": 59.99, "count": 1}, {"year": "2025", "total": 20.0, "count": 1}]
    assert s["by_store"][0] == {"store": "Steam", "total": 79.99, "count": 2}
    assert s["by_store"][1]["store"] == "Unknown"
    assert s["by_format"] == {"digital": 79.99, "physical": 30.0, "unknown": 0.0}
    assert s["undated"] == {"total": 30.0, "count": 1}
    assert s["preorders"] == {"total": 70.0, "count": 1}
    assert len(s["by_month"]) == 12 and s["by_month"][-1] == {"month": "2026-12", "total": 59.99}
    assert s["by_month"][0]["month"] == "2026-01"


def test_spending_endpoint(env):
    _, client, conn, _, covers = env
    gid = add_game(conn, covers, price_paid=12.5, list="completed")
    client.patch(f"/api/games/{gid}/purchase", json={"store": "GOG", "purchase_date": date.today().isoformat()})
    d = client.get("/api/stats/spending").get_json()
    assert d["total"] == 12.5 and d["stores_used"] == ["GOG"]


def test_scheduler_starts_once_per_process_and_not_when_testing(env):
    app, _, _, _, _ = env
    addons.STATE["pid"] = None
    assert addons.ensure_scheduler(app) is False       # TESTING is on
    addons.STATE["pid"] = None
    app.config["TESTING"] = False
    app.config["AUTO_BACKUP"] = False
    assert addons.ensure_scheduler(app) is False       # switched off
    assert addons.ensure_scheduler(app) is False       # already handled for this pid
