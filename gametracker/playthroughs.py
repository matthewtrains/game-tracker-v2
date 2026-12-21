"""Playthroughs: one row per run through a game (#1, then a replay #2, ...).

The game row keeps its old single-run fields (my_rating, my_review, completion, completed_at)
as a mirror of the playthroughs, so the CSV/JSON export, /api/ha and older code keep working.
Everything here takes an open connection and leaves committing to the caller unless noted.
"""
from datetime import date, datetime

STATUSES = ("playing", "completed", "abandoned")
COMPLETIONS = ("main", "extras", "complete")
FINISHED = ("completed", "abandoned")
SCHEMA_VERSION = 1          # PRAGMA user_version once the one-time backfill has run


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _today():
    return date.today().isoformat()


def as_dict(row, minutes=None):
    d = {k: row[k] for k in ("id", "game_id", "number", "label", "started_on", "finished_on", "status",
                             "completion", "rating", "review")}
    if minutes is not None:
        d["minutes"] = minutes
    return d


def list_for_game(conn, game_id):
    """Playthroughs of one game, newest first, each with the minutes logged against it."""
    rows = conn.execute(
        "SELECT p.*, COALESCE((SELECT SUM(minutes) FROM sessions s WHERE s.playthrough_id = p.id), 0) AS minutes "
        "FROM playthroughs p WHERE p.game_id=? ORDER BY p.number DESC", (game_id,)).fetchall()
    return [as_dict(r, r["minutes"]) for r in rows]


def latest(conn, game_id):
    return conn.execute("SELECT * FROM playthroughs WHERE game_id=? ORDER BY number DESC LIMIT 1",
                        (game_id,)).fetchone()


def active(conn, game_id):
    """The run in progress: the newest playthrough whose status is 'playing'."""
    return conn.execute("SELECT * FROM playthroughs WHERE game_id=? AND status='playing' ORDER BY number DESC LIMIT 1",
                        (game_id,)).fetchone()


def get(conn, playthrough_id):
    return conn.execute("SELECT * FROM playthroughs WHERE id=?", (playthrough_id,)).fetchone()


def create(conn, game_id, status="playing", started_on=None, finished_on=None, completion=None, rating=None,
           review=None, label=None, attach_loose=False):
    """Add playthrough #n+1. With attach_loose, sessions not yet in any run are moved into it."""
    number = conn.execute("SELECT COALESCE(MAX(number), 0) + 1 FROM playthroughs WHERE game_id=?",
                          (game_id,)).fetchone()[0]
    stamp = _now()
    cur = conn.execute(
        "INSERT INTO playthroughs (game_id, number, label, started_on, finished_on, status, completion, rating, review, "
        "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (game_id, number, label, started_on, finished_on, status, completion, rating, review, stamp, stamp))
    if attach_loose:
        conn.execute("UPDATE sessions SET playthrough_id=? WHERE game_id=? AND playthrough_id IS NULL",
                     (cur.lastrowid, game_id))
    return get(conn, cur.lastrowid)


def update(conn, playthrough_id, fields):
    if fields:
        fields = dict(fields, updated_at=_now())
        sets = ", ".join(f'"{k}"=?' for k in fields)
        conn.execute(f"UPDATE playthroughs SET {sets} WHERE id=?", [*fields.values(), playthrough_id])


def _first_session_day(conn, game_id, loose_only=False):
    extra = " AND playthrough_id IS NULL" if loose_only else ""
    return conn.execute(f"SELECT MIN(date) FROM sessions WHERE game_id=? AND date IS NOT NULL{extra}",
                        (game_id,)).fetchone()[0]


# --------------------------------------------------------------- backfill --
def qualifies(conn, game):
    """Whether a game with no playthroughs yet has anything that makes up a first run."""
    if game["my_rating"] is not None or game["my_review"] or game["completion"]:
        return True
    if game["list"] == "completed" or game["completed_at"]:
        return True
    return conn.execute("SELECT 1 FROM sessions WHERE game_id=? LIMIT 1", (game["id"],)).fetchone() is not None


def first_from_game(conn, game):
    """Build playthrough #1 from the game's own fields and attach all its sessions to it."""
    old = game["completion"]
    if old == "abandoned":
        status = "abandoned"
    elif old in COMPLETIONS or game["list"] == "completed":
        status = "completed"
    else:
        status = "playing"
    started = _first_session_day(conn, game["id"]) or (str(game["created_at"] or "")[:10] or None)
    finished = (str(game["completed_at"] or "")[:10] or None) if status in FINISHED else None
    return create(conn, game["id"], status=status, started_on=started, finished_on=finished,
                  completion=old if old in COMPLETIONS else None, rating=game["my_rating"],
                  review=game["my_review"], attach_loose=True)


def backfill(conn, game_id=None):
    """Create playthrough #1 for every game (or just `game_id`) that has none yet and qualifies.

    Never changes or removes existing columns or rows other than setting sessions.playthrough_id
    where it is still NULL. Returns how many playthroughs were created.
    """
    sql = "SELECT * FROM games WHERE NOT EXISTS (SELECT 1 FROM playthroughs p WHERE p.game_id = games.id)"
    args = ()
    if game_id is not None:
        sql += " AND id=?"
        args = (game_id,)
    made = 0
    for game in conn.execute(sql, args).fetchall():
        if qualifies(conn, game):
            first_from_game(conn, game)
            made += 1
    return made


def run_migration(conn):
    """One-time backfill for databases from before playthroughs. Safe with several workers starting at once.

    Commits. Returns how many playthroughs were created (0 when it had already run).
    """
    if conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
        return 0
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
            conn.rollback()
            return 0
        made = backfill(conn)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        return made
    except Exception:
        conn.rollback()
        raise


# ----------------------------------------------------------------- mirror --
def sync_game(conn, game_id):
    """Copy the playthroughs back onto the game's old single-run fields.

    completion and the review/rating follow the newest playthrough. While a replay is in progress and has
    no rating or review of its own yet, the most recent earlier one is kept, so starting a replay does not
    blank the game's score. completed_at is the newest finish date. Games without playthroughs are left alone.
    """
    rows = conn.execute("SELECT * FROM playthroughs WHERE game_id=? ORDER BY number DESC", (game_id,)).fetchall()
    if not rows:
        return
    top = rows[0]
    completion = "abandoned" if top["status"] == "abandoned" else top["completion"]

    def pick(field):
        if top[field] not in (None, "") or top["status"] != "playing":
            return top[field] if top[field] != "" else None
        for r in rows[1:]:
            if r[field] not in (None, ""):
                return r[field]
        return None

    fields = {"completion": completion, "my_rating": pick("rating"), "my_review": pick("review")}
    finished = [r["finished_on"] for r in rows if r["status"] in FINISHED and r["finished_on"]]
    if finished:
        fields["completed_at"] = max(finished)
    sets = ", ".join(f'"{k}"=?' for k in fields)
    conn.execute(f"UPDATE games SET {sets} WHERE id=?", [*fields.values(), game_id])


def apply_game_fields(conn, game_id, fields):
    """Edits to the game's rating, review or completion go to its newest playthrough (#1 is made if needed)."""
    keys = {"my_rating", "my_review", "completion"} & set(fields)
    if not keys:
        return
    top = latest(conn, game_id)
    if top is None:
        game = conn.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
        if game is not None and qualifies(conn, game):
            first_from_game(conn, game)      # built from the values just saved on the game
        return
    change = {}
    if "my_rating" in keys:
        change["rating"] = fields["my_rating"]
    if "my_review" in keys:
        change["review"] = fields["my_review"]
    if "completion" in keys:
        value = fields["completion"]
        if value == "abandoned":
            change.update(status="abandoned", completion=None, finished_on=top["finished_on"] or _today())
        else:
            change["completion"] = value
            if top["status"] == "abandoned":
                change["status"] = "completed" if value else "playing"
                if not value:
                    change["finished_on"] = None
    update(conn, top["id"], change)


# ---------------------------------------------------------------- actions --
def finish(conn, game_id, status="completed", completion=None, finished_on=None):
    """Close the active playthrough as completed or abandoned. With none active, a new one is made and closed."""
    run = active(conn, game_id)
    if run is None:
        if latest(conn, game_id) is None:
            game = conn.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
            if qualifies(conn, game) and game["list"] != "completed" and not game["completion"]:
                # Old data from before playthroughs: let #1 carry the game's sessions and rating.
                run = first_from_game(conn, game)
        if run is None:
            run = create(conn, game_id, started_on=_first_session_day(conn, game_id, loose_only=True) or _today(),
                         attach_loose=True)
    change = {"status": status, "finished_on": finished_on or run["finished_on"] or _today()}
    if status == "abandoned":
        change["completion"] = None
    elif completion is not None:
        change["completion"] = completion
    update(conn, run["id"], change)
    return get(conn, run["id"])


def replay(conn, game_id, label=None):
    """Start playthrough #n+1. Raises ValueError when a run is already in progress."""
    backfill(conn, game_id)          # a game finished before playthroughs existed gets its #1 first
    run = active(conn, game_id)
    if run is not None:
        raise ValueError(f"Playthrough #{run['number']} is still in progress.")
    return create(conn, game_id, started_on=_today(), label=label)


def reopen(conn, game_id):
    """Undo a finish: the newest playthrough is put back in progress. Returns it, or None if there is none."""
    top = latest(conn, game_id)
    if top is None:
        return None
    if top["status"] != "playing":
        update(conn, top["id"], {"status": "playing", "finished_on": None})
    return get(conn, top["id"])


def delete(conn, playthrough_id):
    """Remove one playthrough. Its sessions are kept and become part of no run."""
    conn.execute("UPDATE sessions SET playthrough_id=NULL WHERE playthrough_id=?", (playthrough_id,))
    conn.execute("DELETE FROM playthroughs WHERE id=?", (playthrough_id,))


# ------------------------------------------------------------------ trash --
def snapshot(conn, game_id):
    return [{k: r[k] for k in r.keys()} for r in
            conn.execute("SELECT * FROM playthroughs WHERE game_id=? ORDER BY number", (game_id,))]


def restore(conn, new_game_id, saved):
    """Re-insert saved playthroughs for a restored game. Returns {old playthrough id: new id}."""
    mapping = {}
    for p in saved:
        cur = conn.execute(
            "INSERT INTO playthroughs (game_id, number, label, started_on, finished_on, status, completion, rating, "
            "review, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (new_game_id, p.get("number") or 1, p.get("label"), p.get("started_on"), p.get("finished_on"),
             p.get("status") if p.get("status") in STATUSES else "playing",
             p.get("completion") if p.get("completion") in COMPLETIONS else None, p.get("rating"), p.get("review"),
             p.get("created_at"), p.get("updated_at")))
        if p.get("id") is not None:
            mapping[p["id"]] = cur.lastrowid
    return mapping
