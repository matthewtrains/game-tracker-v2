"""SQLite storage with automatic, additive schema migration.

The schema is declared once in SCHEMA. On every start-up `migrate()` creates
missing tables and adds missing columns with ALTER TABLE, so upgrading the
image never drops or rewrites existing data. Columns are never removed.
"""
import os
import shutil
import sqlite3
from datetime import datetime

# table -> ordered list of (column, SQL definition).
# Rules for adding a column later: append it here, and give it either no
# constraint or a constant DEFAULT (SQLite cannot add NOT NULL columns
# without a default, nor PRIMARY KEY columns).
SCHEMA = {
    "events": [
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
        ("name", "TEXT NOT NULL DEFAULT ''"),
        ("date", "TEXT"),
        ("notes", "TEXT"),
        ("created_at", "TEXT"),
    ],
    "games": [
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
        ("title", "TEXT NOT NULL DEFAULT ''"),
        ("list", "TEXT NOT NULL DEFAULT 'backlog'"),
        ("priority", "INTEGER NOT NULL DEFAULT 0"),
        ("rawg_id", "INTEGER"),
        ("rawg_slug", "TEXT"),
        ("cover", "TEXT"),
        ("release_date", "TEXT"),
        ("platforms", "TEXT"),          # JSON array of every platform the game exists on
        ("genres", "TEXT"),             # JSON array
        ("metacritic", "INTEGER"),
        ("description", "TEXT"),
        ("notes", "TEXT"),
        ("event_id", "INTEGER"),
        ("platform", "TEXT"),           # the platform *I* own / pre-ordered it on
        ("edition", "TEXT"),
        ("price_paid", "REAL"),
        ("base_price", "REAL"),
        ("steam_appid", "INTEGER"),
        ("rawg_playtime", "REAL"),
        ("hltb_id", "INTEGER"),
        ("hltb_name", "TEXT"),
        ("hltb_main", "REAL"),
        ("hltb_extra", "REAL"),
        ("hltb_complete", "REAL"),
        ("hltb_status", "TEXT"),
        ("hltb_checked_at", "TEXT"),
        ("user_score", "REAL"),         # Metacritic user score, 0-10
        ("mc_slug", "TEXT"),
        ("mc_status", "TEXT"),
        ("mc_checked_at", "TEXT"),
        ("my_rating", "REAL"),          # my own score, 0-10
        ("my_review", "TEXT"),
        ("completion", "TEXT"),         # main | extras | complete | abandoned
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
        ("completed_at", "TEXT"),
        ("purchase_date", "TEXT"),
        ("store", "TEXT"),
        ("format", "TEXT"),             # digital | physical
    ],
    "sessions": [
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
        ("game_id", "INTEGER NOT NULL DEFAULT 0"),
        ("date", "TEXT"),
        ("minutes", "INTEGER NOT NULL DEFAULT 0"),
        ("note", "TEXT"),
        ("created_at", "TEXT"),
        ("playthrough_id", "INTEGER"),  # the run this session belongs to; NULL = not part of any run
    ],
    # One row per run through a game (#1, a replay #2, ...). Foreign keys are not enforced in this
    # database, so deleting a game removes its playthroughs explicitly (see games_delete).
    "playthroughs": [
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
        ("game_id", "INTEGER NOT NULL DEFAULT 0"),
        ("number", "INTEGER NOT NULL DEFAULT 1"),
        ("label", "TEXT"),
        ("started_on", "TEXT"),
        ("finished_on", "TEXT"),
        ("status", "TEXT NOT NULL DEFAULT 'playing'"),     # playing | completed | abandoned
        ("completion", "TEXT"),                            # main | extras | complete
        ("rating", "REAL"),
        ("review", "TEXT"),
        ("created_at", "TEXT"),
        ("updated_at", "TEXT"),
    ],
    "trash": [                          # deleted games, kept for 30 days so a delete can be undone
        ("id", "INTEGER PRIMARY KEY AUTOINCREMENT"),
        ("game_id", "INTEGER"),
        ("title", "TEXT"),
        ("payload", "TEXT NOT NULL DEFAULT '{}'"),
        ("deleted_at", "TEXT"),
    ],
    "source_health": [                  # how the outside lookups have been going
        ("source", "TEXT PRIMARY KEY"),
        ("last_ok_at", "TEXT"),
        ("last_error_at", "TEXT"),
        ("last_error", "TEXT"),
        ("ok_count", "INTEGER NOT NULL DEFAULT 0"),
        ("fail_count", "INTEGER NOT NULL DEFAULT 0"),
    ],
}

INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_games_list ON games(list)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_game ON sessions(game_id)",
    "CREATE INDEX IF NOT EXISTS idx_sessions_playthrough ON sessions(playthrough_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_playthroughs_game_number ON playthroughs(game_id, number)",
]


def connect(path):
    conn = sqlite3.connect(path, timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 20000")
    return conn


KEEP_BACKUPS = 5


def prune_backups(path, keep=KEEP_BACKUPS):
    """Keep only the newest few pre-upgrade copies so they don't pile up in the data folder."""
    import glob
    old = sorted(glob.glob(f"{glob.escape(path)}.pre-upgrade-*.bak"))[:-keep]
    for f in old:
        try:
            os.remove(f)
        except OSError:
            pass
    return len(old)


def migrate(path, schema=None, backup=True):
    """Create/upgrade the database at `path`. Returns a list of changes made."""
    schema = schema or SCHEMA
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    existed = os.path.exists(path) and os.path.getsize(path) > 0
    changes = []
    conn = connect(path)
    try:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        pending = []
        for table, cols in schema.items():
            if table not in tables:
                body = ", ".join(f'"{c}" {d}' for c, d in cols)
                pending.append((f"create table {table}", f'CREATE TABLE "{table}" ({body})'))
                continue
            have = {r["name"] for r in conn.execute(f'PRAGMA table_info("{table}")')}
            for col, definition in cols:
                if col not in have:
                    pending.append((f"add column {table}.{col}",
                                    f'ALTER TABLE "{table}" ADD COLUMN "{col}" {definition}'))
        if pending and existed and backup:
            # Keep one safety copy of the pre-upgrade database.
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            conn.commit()
            shutil.copy2(path, f"{path}.pre-upgrade-{stamp}.bak")
            prune_backups(path)
        for label, sql in pending:
            conn.execute(sql)
            changes.append(label)
        for sql in INDEXES:
            conn.execute(sql)
        conn.commit()
    finally:
        conn.close()
    return changes


def import_legacy(path, legacy_path):
    """One-time import from the first Game Tracker (github.com/matthewtrains/game-tracker, `games.db`).

    Only called when this app's database has just been created. The old file is
    opened read-only and is never modified. Returns the number of games imported.
    """
    import json

    def names(value):
        if not value:
            return "[]"
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return json.dumps([str(x) for x in parsed])
        except (ValueError, TypeError):
            pass
        return json.dumps([p.strip() for p in str(value).split(",") if p.strip()])

    old = sqlite3.connect(f"file:{legacy_path}?mode=ro", uri=True)
    old.row_factory = sqlite3.Row
    new = connect(path)
    try:
        def rows(table):
            try:
                return [dict(r) for r in old.execute(f"SELECT * FROM {table}")]
            except sqlite3.Error:
                return []

        valid_lists = {"playing", "backlog", "preorder", "wishlist", "completed"}
        games = rows("games")
        for g in games:
            cover = g.get("cover") or ""
            cover = os.path.basename(cover) if cover.startswith("/covers/") else None
            has_hltb = any(g.get(k) for k in ("hltb_main", "hltb_extra", "hltb_completionist"))
            status = g.get("status") if g.get("status") in valid_lists else "backlog"
            release = (g.get("preorder_date") if status == "preorder" else None) or g.get("released") or None
            stamp = g.get("added_at")
            new.execute(
                "INSERT INTO games (id, title, list, priority, rawg_id, cover, release_date, platforms, genres, "
                "metacritic, description, notes, event_id, platform, edition, price_paid, base_price, rawg_playtime, "
                "hltb_id, hltb_name, hltb_main, hltb_extra, hltb_complete, hltb_status, hltb_checked_at, "
                "created_at, updated_at, completed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (g["id"], g.get("title") or "Untitled", status, 1 if g.get("priority") else 0, g.get("rawg_id"), cover,
                 release[:10] if release else None, names(g.get("platforms")), names(g.get("genres")),
                 g.get("metacritic"), g.get("description"), g.get("notes"), g.get("event_id"), g.get("platform"),
                 g.get("edition"), g.get("price"), g.get("base_price"), g.get("rawg_playtime"), g.get("hltb_id"),
                 g.get("hltb_name"), g.get("hltb_main"), g.get("hltb_extra"), g.get("hltb_completionist"),
                 "ok" if has_hltb else None, g.get("hltb_checked") if has_hltb else None,
                 stamp, stamp, g.get("completed_at")))
        for e in rows("events"):
            new.execute("INSERT INTO events (id, name, date, notes) VALUES (?,?,?,?)",
                        (e["id"], e.get("name") or "Event", (e.get("event_date") or None), e.get("notes")))
        for s in rows("sessions"):
            new.execute("INSERT INTO sessions (id, game_id, date, minutes, note) VALUES (?,?,?,?,?)",
                        (s["id"], s.get("game_id"), s.get("played_on"), s.get("minutes") or 0, s.get("note")))
        new.commit()
        return len(games)
    except Exception:
        new.rollback()
        raise
    finally:
        new.close()
        old.close()
