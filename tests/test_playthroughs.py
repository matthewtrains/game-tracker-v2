"""Multiple playthroughs per game: the upgrade backfill, replay / finish / reopen, the game-level mirror,
trash and restore, stats and exports."""
import csv
import glob
import io
import json
import os
import sqlite3
from datetime import date

from gametracker import db as dbm

STATIC = os.path.join(os.path.dirname(os.path.dirname(__file__)), "gametracker", "static")


def add(client, **fields):
    fields.setdefault("list", "backlog")
    fields.setdefault("title", "Test Game")
    r = client.post("/api/games", json=fields)
    assert r.status_code == 201, r.get_json()
    return r.get_json()["game"]


def log(client, gid, hours, day="2026-12-01"):
    r = client.post(f"/api/games/{gid}/sessions", json={"hours": hours, "date": day})
    assert r.status_code == 201
    return r.get_json()["session"]


def runs(client, gid):
    return client.get(f"/api/games/{gid}/playthroughs").get_json()["playthroughs"]      # newest first


# ------------------------------------------------------------- upgrade ----
def make_old_database(path):
    """A database with the 1.7.0 layout: no playthroughs table and no sessions.playthrough_id."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    for table, cols in dbm.SCHEMA.items():
        if table == "playthroughs":
            continue
        cols = [(c, d) for c, d in cols if not (table == "sessions" and c == "playthrough_id")]
        conn.execute(f'CREATE TABLE "{table}" ({", ".join(f"{c} {d}" for c, d in cols)})')
    games = [
        # id, title, list, my_rating, my_review, completion, completed_at, created_at
        (1, "Finished", "completed", 8.0, "Loved it", "main", "2025-03-01", "2025-01-01T10:00:00"),
        (2, "Untouched", "backlog", None, None, None, None, "2025-01-02T10:00:00"),
        (3, "In progress", "playing", None, None, None, None, "2025-01-03T10:00:00"),
        (4, "Quick finish", "completed", None, None, None, "2026-12-20", "2025-01-04T10:00:00"),
        (5, "Dropped", "completed", 4.0, None, "abandoned", "2025-06-01", "2025-01-05T10:00:00"),
        (6, "Rated wish", "wishlist", 7.0, None, None, None, "2025-01-06T10:00:00"),
    ]
    conn.executemany("INSERT INTO games (id, title, list, my_rating, my_review, completion, completed_at, created_at) "
                     "VALUES (?,?,?,?,?,?,?,?)", games)
    conn.executemany("INSERT INTO sessions (game_id, date, minutes, note) VALUES (?,?,?,?)", [
        (1, "2025-02-01", 120, None), (1, "2025-02-10", 60, None), (3, "2026-11-30", 45, None), (5, None, 30, "Imported"),
    ])
    conn.commit()
    conn.close()


def test_upgrade_creates_playthrough_one_and_keeps_old_data(tmp_path, make_app):
    path = str(tmp_path / "data" / "gametracker.db")
    make_old_database(path)
    before = {r[0]: r for r in sqlite3.connect(path).execute("SELECT * FROM games ORDER BY id")}

    client = make_app().test_client()
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    pts = {r["game_id"]: r for r in conn.execute("SELECT * FROM playthroughs")}
    assert set(pts) == {1, 3, 4, 5, 6}                               # "Untouched" has nothing to make a run from
    one = pts[1]
    assert (one["number"], one["status"], one["completion"], one["rating"], one["review"]) == (1, "completed", "main", 8.0, "Loved it")
    assert (one["started_on"], one["finished_on"]) == ("2025-02-01", "2025-03-01")
    assert pts[3]["status"] == "playing" and pts[3]["finished_on"] is None
    assert pts[4]["status"] == "completed" and pts[4]["finished_on"] == "2026-12-20"
    assert pts[5]["status"] == "abandoned" and pts[5]["completion"] is None and pts[5]["rating"] == 4.0
    assert pts[6]["status"] == "playing" and pts[6]["rating"] == 7.0
    # every session belongs to its game's #1
    assert conn.execute("SELECT COUNT(*) FROM sessions WHERE playthrough_id IS NULL").fetchone()[0] == 0
    assert conn.execute("SELECT SUM(minutes) FROM sessions WHERE playthrough_id=?", (one["id"],)).fetchone()[0] == 180
    # old rows and columns are untouched, and a copy of the old database was kept
    after = {r[0]: tuple(r) for r in conn.execute("SELECT * FROM games ORDER BY id")}
    assert after == {k: tuple(v) for k, v in before.items()}
    assert glob.glob(path + ".pre-upgrade-*.bak")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
    conn.close()

    # starting again changes nothing, even after a playthrough was deleted on purpose
    client.delete(f"/api/playthroughs/{pts[6]['id']}")
    make_app()
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM playthroughs").fetchone()[0] == 4
    conn.close()
    game = client.get("/api/games/1").get_json()
    assert game["game"]["completion_count"] == 1 and len(game["playthroughs"]) == 1
    assert game["sessions"][0]["playthrough_id"] == one["id"]


def test_legacy_import_and_demo_get_playthroughs(tmp_path, make_app):
    data = tmp_path / "data"
    (data / "covers").mkdir(parents=True)
    conn = sqlite3.connect(str(data / "games.db"))
    conn.executescript("""
        CREATE TABLE games(id INTEGER PRIMARY KEY, title TEXT NOT NULL, status TEXT, completed_at TEXT, added_at TEXT);
        CREATE TABLE sessions(id INTEGER PRIMARY KEY, game_id INTEGER, played_on TEXT, minutes INTEGER, note TEXT);
        INSERT INTO games VALUES (7, 'Old Done', 'completed', '2024-05-05', '2024-01-01T00:00:00');
        INSERT INTO sessions VALUES (1, 7, '2024-05-01', 300, NULL);
    """)
    conn.commit(); conn.close()
    client = make_app().test_client()
    got = runs(client, 7)
    assert len(got) == 1 and got[0]["status"] == "completed" and got[0]["minutes"] == 300

    demo = make_app(DEMO_MODE=True).test_client()
    games = {g["title"]: g for g in demo.get("/api/games").get_json()["games"]}
    neon = games["Neon Drift Protocol"]
    assert neon["completion_count"] == 2 and neon["completion"] == "extras" and neon["my_rating"] == 8.5
    assert [r["number"] for r in runs(demo, neon["id"])] == [2, 1]
    assert games["Emberfall: Ashes of the Ninth Sun"]["active_playthrough"]["number"] == 1


# ------------------------------------------------- replay / done / reopen ----
def test_replay_finish_and_sessions_follow_the_active_run(client):
    g = add(client, title="Hades", list="completed")
    client.patch(f"/api/games/{g['id']}", json={"my_rating": 9, "completion": "main", "my_review": "First run"})
    first = runs(client, g["id"])
    assert len(first) == 1 and first[0]["status"] == "completed" and first[0]["rating"] == 9

    r = client.post(f"/api/games/{g['id']}/replay", json={"label": "Hard mode"})
    assert r.status_code == 200
    body = r.get_json()
    assert body["game"]["list"] == "playing" and body["game"]["active_playthrough"]["number"] == 2
    two = body["playthroughs"][0]
    assert (two["number"], two["status"], two["label"], two["started_on"]) == (2, "playing", "Hard mode", date.today().isoformat())
    # the game keeps its score while the replay has none of its own, but is no longer marked completed
    assert body["game"]["my_rating"] == 9 and body["game"]["completion"] is None
    assert client.post(f"/api/games/{g['id']}/replay").status_code == 409

    s = log(client, g["id"], 3)
    assert s["playthrough_id"] == two["id"]
    game = client.get(f"/api/games/{g['id']}").get_json()["game"]
    assert game["current_minutes"] == 180 and game["latest_minutes"] == 180

    r = client.post(f"/api/games/{g['id']}/finish", json={"completion": "extras"})
    game = r.get_json()["game"]
    assert game["list"] == "completed" and game["completion"] == "extras" and game["completion_count"] == 2
    assert game["completed_at"] == date.today().isoformat() and game["active_playthrough"] is None
    assert r.get_json()["playthroughs"][0]["status"] == "completed"
    assert client.post(f"/api/games/{g['id']}/finish", json={"status": "nope"}).status_code == 400

    # rating the replay is mirrored onto the game
    r = client.patch(f"/api/playthroughs/{two['id']}", json={"rating": "7.5", "review": "Harder, still great"})
    assert r.get_json()["game"]["my_rating"] == 7.5 and r.get_json()["game"]["my_review"] == "Harder, still great"


def test_reopen_and_undo_do_not_start_a_new_run(client):
    g = add(client, title="Celeste", list="playing")
    log(client, g["id"], 2)
    client.post(f"/api/games/{g['id']}/finish")
    assert [r["status"] for r in runs(client, g["id"])] == ["completed"]
    r = client.post(f"/api/games/{g['id']}/reopen", json={"list": "playing"})
    assert r.get_json()["game"]["list"] == "playing"
    assert [r["status"] for r in runs(client, g["id"])] == ["playing"]
    # the old move endpoint behaves the same way (Mark completed / Reopen in 1.7.0)
    client.post(f"/api/games/{g['id']}/move", json={"list": "completed"})
    client.post(f"/api/games/{g['id']}/move", json={"list": "playing"})
    got = runs(client, g["id"])
    assert len(got) == 1 and got[0]["status"] == "playing" and got[0]["finished_on"] is None
    assert client.post(f"/api/games/{g['id']}/reopen", json={"list": "completed"}).status_code == 400


def test_done_from_backlog_makes_one_run_with_its_sessions(client):
    g = add(client, title="Tunic")
    log(client, g["id"], 1)
    assert runs(client, g["id"]) == []                 # nothing started yet: the session is not part of a run
    client.post(f"/api/games/{g['id']}/finish", json={"status": "abandoned"})
    got = runs(client, g["id"])
    assert len(got) == 1 and got[0]["status"] == "abandoned" and got[0]["minutes"] == 60
    game = client.get(f"/api/games/{g['id']}").get_json()["game"]
    assert game["list"] == "completed" and game["completion"] == "abandoned"


def test_play_from_backlog_after_finishing_starts_a_new_run(client):
    g = add(client, title="Outer Wilds", list="completed")
    client.post(f"/api/games/{g['id']}/move", json={"list": "backlog"})
    assert [r["status"] for r in runs(client, g["id"])] == ["completed"]          # parked, not reopened
    client.post(f"/api/games/{g['id']}/move", json={"list": "playing"})
    assert [(r["number"], r["status"]) for r in runs(client, g["id"])] == [(2, "playing"), (1, "completed")]


def test_game_level_edits_go_to_the_newest_run(client):
    g = add(client, title="Inside", list="playing")
    client.patch(f"/api/games/{g['id']}", json={"my_rating": 6})
    assert runs(client, g["id"])[0]["rating"] == 6
    client.patch(f"/api/games/{g['id']}", json={"completion": "abandoned"})
    run = runs(client, g["id"])[0]
    assert run["status"] == "abandoned" and run["finished_on"]
    client.patch(f"/api/games/{g['id']}", json={"completion": "complete"})
    run = runs(client, g["id"])[0]
    assert run["status"] == "completed" and run["completion"] == "complete"
    assert client.get(f"/api/games/{g['id']}").get_json()["game"]["completion"] == "complete"


def test_playthrough_validation_and_delete(client):
    g = add(client, title="Limbo", list="completed")
    run = runs(client, g["id"])[0]
    for bad in ({"status": "paused"}, {"completion": "abandoned"}, {"rating": 11}, {"rating": "x"}, {"started_on": "soon"}):
        assert client.patch(f"/api/playthroughs/{run['id']}", json=bad).status_code == 400
    assert client.patch("/api/playthroughs/999", json={}).status_code == 404
    log(client, g["id"], 1)
    sessions_before = client.get(f"/api/games/{g['id']}/sessions").get_json()["total_minutes"]
    assert client.delete(f"/api/playthroughs/{run['id']}").status_code == 200
    assert runs(client, g["id"]) == []
    assert client.get(f"/api/games/{g['id']}/sessions").get_json()["total_minutes"] == sessions_before
    assert client.delete(f"/api/playthroughs/{run['id']}").status_code == 404


# ------------------------------------------------------- trash / restore ----
def test_trash_carries_playthroughs_and_restore_relinks_sessions(make_app):
    app = make_app()
    client = app.test_client()
    g = add(client, title="Hollow Knight", list="playing")
    log(client, g["id"], 2, "2026-11-01")
    client.post(f"/api/games/{g['id']}/finish")
    client.post(f"/api/games/{g['id']}/replay")
    log(client, g["id"], 1, "2026-12-01")
    assert client.delete(f"/api/games/{g['id']}").status_code == 200
    conn = sqlite3.connect(app.config["DB_PATH"])
    assert conn.execute("SELECT COUNT(*) FROM playthroughs WHERE game_id=?", (g["id"],)).fetchone()[0] == 0
    conn.close()

    item = client.get("/api/trash").get_json()["items"][0]
    assert item["playthroughs"] == 2 and item["played_minutes"] == 180
    new_id = client.post(f"/api/trash/{item['id']}/restore").get_json()["restored_game_id"]
    got = runs(client, new_id)
    assert [(r["number"], r["status"], r["minutes"]) for r in got] == [(2, "playing", 60), (1, "completed", 120)]
    game = client.get(f"/api/games/{new_id}").get_json()
    assert {s["playthrough_id"] for s in game["sessions"]} == {r["id"] for r in got}


def test_restoring_an_old_trash_entry_builds_playthrough_one(make_app):
    app = make_app()
    client = app.test_client()
    payload = {"game": {"id": 50, "title": "From 1.7", "list": "completed", "my_rating": 8, "completion": "main",
                        "completed_at": "2026-12-01"},
               "sessions": [{"id": 1, "game_id": 50, "date": "2026-11-30", "minutes": 90, "note": None}]}
    conn = sqlite3.connect(app.config["DB_PATH"])
    conn.execute("INSERT INTO trash (game_id, title, payload, deleted_at) VALUES (50, 'From 1.7', ?, '2099-01-01T00:00:00')",
                 (json.dumps(payload),))
    conn.commit(); conn.close()
    item = client.get("/api/trash").get_json()["items"][0]
    new_id = client.post(f"/api/trash/{item['id']}/restore").get_json()["restored_game_id"]
    got = runs(client, new_id)
    assert len(got) == 1 and got[0]["status"] == "completed" and got[0]["minutes"] == 90 and got[0]["rating"] == 8


# ---------------------------------------------------- stats and exports ----
def test_stats_count_completions_and_all_playtime(client):
    g = add(client, title="Portal", list="playing", price_paid=10)
    log(client, g["id"], 2, "2025-05-01")
    client.post(f"/api/games/{g['id']}/finish", json={"finished_on": "2025-05-02"})
    client.post(f"/api/games/{g['id']}/replay")
    log(client, g["id"], 3, "2026-12-01")
    client.post(f"/api/games/{g['id']}/finish")
    other = add(client, title="Braid", list="playing")
    client.post(f"/api/games/{other['id']}/finish", json={"status": "abandoned"})

    s = client.get("/api/stats").get_json()
    assert s["counts"]["completed"] == 2                                       # Portal and Braid are in Completed
    assert s["games_completed"] == 1                                           # only Portal was finished (Braid abandoned)
    assert s["total_completions"] == 2                                         # Portal twice
    client.post(f"/api/games/{g['id']}/replay")                                # replaying keeps both numbers
    s = client.get("/api/stats").get_json()
    assert (s["games_completed"], s["total_completions"], s["counts"]["completed"]) == (1, 2, 1)
    assert s["playtime"]["total_minutes"] == 300
    top = s["most_played"][0]
    assert top["title"] == "Portal" and top["minutes"] == 300 and top["cost_per_hour"] == 2.0
    years = {y["year"]: y for y in s["years"]}
    assert years[2025]["completed"] == 1 and years[date.today().year]["completed"] == 1
    assert years[date.today().year]["abandoned"] == 1
    assert [f["playthrough"] for f in years[date.today().year]["finished"]] == [2]


def test_hours_left_ignores_finished_runs(client):
    g = add(client, title="Long Game", list="completed")
    conn_minutes = log(client, g["id"], 5)["minutes"]
    assert conn_minutes == 300
    client.post(f"/api/games/{g['id']}/move", json={"list": "backlog"})
    game = client.get(f"/api/games/{g['id']}").get_json()["game"]
    # the 5 hours were logged with no run in progress, so they still count toward a next run
    assert game["current_minutes"] == 300 and game["played_minutes"] == 300


def test_exports_and_home_assistant_keep_working(client):
    g = add(client, title="Exported", list="completed")
    client.patch(f"/api/games/{g['id']}", json={"my_rating": 8, "completion": "main", "my_review": "ok"})
    client.post(f"/api/games/{g['id']}/replay")
    log(client, g["id"], 1)
    rows = list(csv.reader(io.StringIO(client.get("/api/export.csv").get_data(as_text=True).lstrip("\ufeff"))))
    assert rows[0] == ["id", "title", "list", "priority", "platform", "edition", "release_date", "price_paid", "base_price",
                       "metacritic_user_score", "metacritic_critic_score", "my_rating", "completion", "played_hours",
                       "main_hours", "main_extras_hours", "completionist_hours", "genres", "platforms", "event", "added",
                       "completed_at", "notes", "my_review", "description", "purchase_date", "store", "format"]
    row = dict(zip(rows[0], rows[1]))
    assert row["my_rating"] == "8.0" and row["list"] == "playing" and row["played_hours"] == "1.0"
    data = json.loads(client.get("/api/export.json").get_data(as_text=True))
    game = data["games"][0]
    assert [p["number"] for p in game["playthroughs"]] == [1, 2] and game["sessions"][0]["playthrough_id"] == game["playthroughs"][1]["id"]
    ha = client.get("/api/ha").get_json()
    assert ha["now_playing"] == ["Exported"] and ha["hours_total"] == 1.0


def test_front_end_has_playthroughs():
    js = open(os.path.join(STATIC, "app.js"), encoding="utf-8").read()
    css = open(os.path.join(STATIC, "style.css"), encoding="utf-8").read()
    for text in ("/replay", "/finish", "/reopen", "/api/playthroughs/", "Playthroughs", "Total completions", "Abandon"):
        assert text in js
    assert "details.run" in css and ".chip.run" in css
