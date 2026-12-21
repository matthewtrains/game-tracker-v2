"""Add-ons for Game Tracker: undo for delete (trash), automatic backups, purchase details.

Everything here is self-contained. `register(app)` wires it into the Flask app
and must be called after `extras.setup_auth(...)` and after `dbm.migrate(...)`.
"""
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from datetime import date, datetime, timedelta

from flask import Blueprint, current_app, jsonify, request, send_file

from . import db as dbm

try:                        # Linux and macOS (the Docker image)
    import fcntl
except ImportError:         # Windows, e.g. running the app or its tests outside Docker
    fcntl = None
    import msvcrt
from . import playthroughs as pts

TRASH_DAYS = 30
OWNED = ("playing", "backlog", "completed")
FORMATS = ("digital", "physical")
EXTRA_GAME_COLUMNS = ("purchase_date", "store", "format")      # declared in db.SCHEMA["games"]
BACKUP_RE = re.compile(r"^gametracker-\d{4}-\d{2}-\d{2}\.zip$")
FILE_RE = re.compile(r"^[A-Za-z0-9._-]+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CHECK_SECONDS = 3600
STATE = {"last_ok": None, "last_error": None, "pid": None}
_lock = threading.Lock()


def _lock_exclusive(f):
    """Block until this process holds the lock on the open file `f`; released when `f` is closed."""
    if fcntl is not None:
        fcntl.flock(f, fcntl.LOCK_EX)
        return
    while True:             # msvcrt.LK_LOCK gives up after about 10 seconds, so keep asking
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
            return
        except OSError:
            continue


class AddonError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.message, self.status = message, status


# ------------------------------------------------------------------ schema --
def ensure_schema(conn):
    """Idempotent. Adds the trash table and the purchase columns if they are missing.

    The definitions come from db.SCHEMA, so there is only one place that says what they look like.
    """
    body = ", ".join(f'"{c}" {d}' for c, d in dbm.SCHEMA["trash"])
    conn.execute(f"CREATE TABLE IF NOT EXISTS trash ({body})")
    have = {r[1] for r in conn.execute("PRAGMA table_info(games)")}
    definitions = dict(dbm.SCHEMA["games"])
    for col in EXTRA_GAME_COLUMNS:
        if col not in have:
            conn.execute(f'ALTER TABLE games ADD COLUMN "{col}" {definitions[col]}')
    conn.commit()


# ------------------------------------------------------------------- trash --
def _trash_covers(covers_dir):
    return os.path.join(os.path.dirname(os.path.abspath(covers_dir)), "trash-covers")


def _safe_cover(name):
    return name if name and FILE_RE.match(name) else None


def snapshot_game(conn, game_id, covers_dir):
    """Copy a game (with its play sessions and playthroughs) into the trash. Returns the trash id, or None if there is no such game."""
    row = conn.execute("SELECT * FROM games WHERE id=?", (game_id,)).fetchone()
    if not row:
        return None
    game = {k: row[k] for k in row.keys()}
    sessions = [{k: r[k] for k in r.keys()} for r in
                conn.execute("SELECT * FROM sessions WHERE game_id=? ORDER BY id", (game_id,))]
    runs = pts.snapshot(conn, game_id)
    cover = _safe_cover(game.get("cover"))
    if cover and os.path.exists(os.path.join(covers_dir, cover)):
        os.makedirs(_trash_covers(covers_dir), exist_ok=True)
        try:
            shutil.copy2(os.path.join(covers_dir, cover), os.path.join(_trash_covers(covers_dir), cover))
        except OSError:
            pass
    cur = conn.execute("INSERT INTO trash (game_id, title, payload, deleted_at) VALUES (?,?,?,?)",
                       (game_id, game.get("title"), json.dumps({"game": game, "sessions": sessions, "playthroughs": runs}),
                        datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    return cur.lastrowid


def list_trash(conn):
    out = []
    for r in conn.execute("SELECT * FROM trash ORDER BY id DESC"):
        try:
            data = json.loads(r["payload"])
        except ValueError:
            continue
        g = data.get("game", {})
        out.append({"id": r["id"], "game_id": r["game_id"], "title": r["title"], "deleted_at": r["deleted_at"],
                    "list": g.get("list"), "cover": g.get("cover"),
                    "played_minutes": sum(s.get("minutes") or 0 for s in data.get("sessions", [])),
                    "playthroughs": len(data.get("playthroughs") or [])})
    return out


def restore_game(conn, trash_id, covers_dir):
    """Put a trashed game back. Returns the id of the restored game."""
    row = conn.execute("SELECT * FROM trash WHERE id=?", (trash_id,)).fetchone()
    if not row:
        raise AddonError("That item is no longer in the trash.", 404)
    data = json.loads(row["payload"])
    game, sessions = dict(data["game"]), data.get("sessions", [])
    if game.get("rawg_id") and conn.execute("SELECT 1 FROM games WHERE rawg_id=?", (game["rawg_id"],)).fetchone():
        raise AddonError("A game with the same RAWG id is already in your lists.", 409)
    if game.get("event_id") and not conn.execute("SELECT 1 FROM events WHERE id=?", (game["event_id"],)).fetchone():
        game["event_id"] = None
    if game.get("id") is not None and conn.execute("SELECT 1 FROM games WHERE id=?", (game["id"],)).fetchone():
        game.pop("id")
    columns = {r[1] for r in conn.execute("PRAGMA table_info(games)")}
    game = {k: v for k, v in game.items() if k in columns}
    cols = ", ".join(f'"{k}"' for k in game)
    cur = conn.execute(f"INSERT INTO games ({cols}) VALUES ({', '.join('?' * len(game))})", list(game.values()))
    new_id = cur.lastrowid
    runs = pts.restore(conn, new_id, data.get("playthroughs") or [])      # old playthrough id -> new id
    for s in sessions:
        conn.execute("INSERT INTO sessions (game_id, date, minutes, note, created_at, playthrough_id) VALUES (?,?,?,?,?,?)",
                     (new_id, s.get("date"), s.get("minutes") or 0, s.get("note"), s.get("created_at"),
                      runs.get(s.get("playthrough_id"))))
    if not data.get("playthroughs"):
        pts.backfill(conn, new_id)      # trashed before playthroughs existed: build #1 the way the upgrade does
    conn.execute("DELETE FROM trash WHERE id=?", (trash_id,))
    conn.commit()
    cover = _safe_cover(game.get("cover"))
    if cover and not os.path.exists(os.path.join(covers_dir, cover)):
        saved = os.path.join(_trash_covers(covers_dir), cover)
        if os.path.exists(saved):
            try:
                shutil.copy2(saved, os.path.join(covers_dir, cover))
            except OSError:
                pass
    _clean_trash_covers(conn, covers_dir)
    return new_id


def _clean_trash_covers(conn, covers_dir):
    """Delete saved cover copies that no remaining trash entry needs."""
    folder = _trash_covers(covers_dir)
    if not os.path.isdir(folder):
        return
    needed = set()
    for r in conn.execute("SELECT payload FROM trash"):
        try:
            needed.add(json.loads(r["payload"]).get("game", {}).get("cover"))
        except ValueError:
            pass
    for name in os.listdir(folder):
        if name not in needed:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def purge_trash(conn, covers_dir, days=TRASH_DAYS, everything=False, trash_id=None):
    """Remove old (or all, or one) trash entries. Returns how many were removed."""
    if trash_id is not None:
        n = conn.execute("DELETE FROM trash WHERE id=?", (trash_id,)).rowcount
    elif everything:
        n = conn.execute("DELETE FROM trash").rowcount
    else:
        cutoff = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        n = conn.execute("DELETE FROM trash WHERE deleted_at < ?", (cutoff,)).rowcount
    conn.commit()
    _clean_trash_covers(conn, covers_dir)
    return n


# ----------------------------------------------------------------- backups --
def backups_dir(root):
    return os.path.join(root, "backups")


def make_backup(db_path, covers_dir, folder, include_covers=True, keep=7, today=None):
    """Write backups/gametracker-YYYY-MM-DD.zip with a consistent copy of the database. Returns the file name."""
    today = today or date.today()
    os.makedirs(folder, exist_ok=True)
    name = f"gametracker-{today.isoformat()}.zip"
    final = os.path.join(folder, name)
    tmp_zip = os.path.join(folder, f".{name}.{os.getpid()}.tmp")
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        copy = os.path.join(scratch, "gametracker.db")
        src, dst = sqlite3.connect(db_path), sqlite3.connect(copy)
        try:
            src.backup(dst)         # consistent even while the app is writing
        finally:
            dst.close()
            src.close()
        try:
            with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(copy, "gametracker.db")
                if include_covers and os.path.isdir(covers_dir):
                    for fn in sorted(os.listdir(covers_dir)):
                        p = os.path.join(covers_dir, fn)
                        if os.path.isfile(p):
                            z.write(p, f"covers/{fn}")
            os.replace(tmp_zip, final)
        finally:
            if os.path.exists(tmp_zip):
                os.remove(tmp_zip)
    prune_backups(folder, keep)
    return name


def prune_backups(folder, keep):
    files = sorted(f for f in os.listdir(folder) if BACKUP_RE.match(f))
    for f in files[:-max(1, int(keep))]:
        try:
            os.remove(os.path.join(folder, f))
        except OSError:
            pass


def list_backups(folder):
    if not os.path.isdir(folder):
        return []
    out = []
    for f in sorted((f for f in os.listdir(folder) if BACKUP_RE.match(f)), reverse=True):
        st = os.stat(os.path.join(folder, f))
        out.append({"name": f, "size": st.st_size,
                    "created": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")})
    return out


def backup_file(folder, name):
    """Full path of a backup, or None. Only exact backup names are accepted."""
    if not BACKUP_RE.match(name or ""):
        return None
    p = os.path.join(folder, name)
    return p if os.path.isfile(p) else None


def backup_due(folder, today=None):
    today = today or date.today()
    return not os.path.exists(os.path.join(folder, f"gametracker-{today.isoformat()}.zip"))


def _flag(value, default):
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def backup_settings(app):
    cfg = app.config
    keep = cfg.get("BACKUP_KEEP", os.environ.get("BACKUP_KEEP", 7))
    try:
        keep = max(1, int(keep))
    except (TypeError, ValueError):
        keep = 7
    return {
        "enabled": _flag(cfg.get("AUTO_BACKUP", os.environ.get("AUTO_BACKUP")), True) and not cfg.get("DEMO_MODE"),
        "covers": _flag(cfg.get("BACKUP_COVERS", os.environ.get("BACKUP_COVERS")), True),
        "keep": keep,
    }


def _status_path(app):
    return os.path.join(backups_dir(app.config["STORAGE_ROOT"]), ".status.json")


def read_status(app):
    """Last success / last error. Kept in a file so every gunicorn worker reports the same thing."""
    out = {"last_ok": STATE["last_ok"], "last_error": STATE["last_error"]}
    try:
        with open(_status_path(app), encoding="utf-8") as f:
            saved = json.load(f)
        out.update({k: saved.get(k) for k in ("last_ok", "last_error")})
    except (OSError, ValueError, AttributeError):
        pass
    return out


def _write_status(app, **changes):
    STATE.update(changes)
    try:
        status = read_status(app)
        status.update(changes)
        os.makedirs(backups_dir(app.config["STORAGE_ROOT"]), exist_ok=True)
        tmp = _status_path(app) + f".{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(status, f)
        os.replace(tmp, _status_path(app))
    except OSError:
        pass


def run_backup(app, only_if_due=False):
    """Run one backup now and remember how it went. Never raises.

    A lock file makes sure two gunicorn workers never write a backup at the same time;
    with only_if_due, a worker that finds today's backup already made does nothing.
    """
    s = backup_settings(app)
    folder = backups_dir(app.config["STORAGE_ROOT"])
    try:
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, ".lock"), "w") as lock:
            _lock_exclusive(lock)
            if only_if_due and not backup_due(folder):
                return None
            name = make_backup(app.config["DB_PATH"], app.config["COVERS_DIR"], folder,
                               include_covers=s["covers"], keep=s["keep"])
        _write_status(app, last_ok=datetime.now().isoformat(timespec="seconds"), last_error=None)
        return name
    except Exception as e:      # a failing backup must never take the app down
        app.logger.exception("Backup failed")
        _write_status(app, last_error=f"{datetime.now().isoformat(timespec='seconds')}  {e}")
        return None


def _scheduler(app, stop, wait=CHECK_SECONDS):
    stop.wait(60)               # let the app settle after start-up
    while not stop.is_set():
        s = backup_settings(app)
        if s["enabled"] and backup_due(backups_dir(app.config["STORAGE_ROOT"])):
            run_backup(app, only_if_due=True)
        stop.wait(wait)


def ensure_scheduler(app):
    """Start the daily backup thread once per worker process (threads do not survive a fork)."""
    with _lock:
        if STATE["pid"] == os.getpid():
            return False
        STATE["pid"] = os.getpid()
    if app.config.get("TESTING") or not backup_settings(app)["enabled"]:
        return False
    threading.Thread(target=_scheduler, args=(app, threading.Event()), daemon=True).start()
    return True


# --------------------------------------------------------------- purchases --
def clean_purchase_fields(data):
    """Validate purchase_date / store / format. Returns only the fields present. Raises AddonError."""
    out = {}
    if "purchase_date" in data:
        v = data["purchase_date"]
        if v in (None, ""):
            out["purchase_date"] = None
        else:
            v = str(v).strip()
            try:
                if not DATE_RE.match(v):
                    raise ValueError
                date.fromisoformat(v)
            except ValueError:
                raise AddonError("Purchase date must be a date like 2026-01-31.")
            out["purchase_date"] = v
    if "store" in data:
        v = "" if data["store"] is None else str(data["store"]).strip()[:300]
        out["store"] = v or None
    if "format" in data:
        v = data["format"] or None
        if v is not None and v not in FORMATS:
            raise AddonError(f"Format must be one of: {', '.join(FORMATS)}.")
        out["format"] = v
    return out


def _round(x):
    return round(x + 1e-9, 2)


def spending_stats(rows, today=None):
    """Spending summaries from game rows (dicts). Pre-orders are reported separately."""
    today = today or date.today()
    owned = [r for r in rows if r.get("list") in OWNED and r.get("price_paid") is not None]
    pre = [r for r in rows if r.get("list") == "preorder" and r.get("price_paid") is not None]
    months = []
    y, m = today.year, today.month
    for _ in range(12):
        months.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    months.reverse()
    by_year, by_month, by_store = {}, {k: 0.0 for k in months}, {}
    by_format = {"digital": 0.0, "physical": 0.0, "unknown": 0.0}
    undated_total, undated_count = 0.0, 0
    for r in owned:
        p = float(r["price_paid"])
        d = r.get("purchase_date")
        if d:
            y = d[:4]
            by_year.setdefault(y, [0.0, 0])
            by_year[y][0] += p
            by_year[y][1] += 1
            if d[:7] in by_month:
                by_month[d[:7]] += p
        else:
            undated_total += p
            undated_count += 1
        s = r.get("store") or "Unknown"
        by_store.setdefault(s, [0.0, 0])
        by_store[s][0] += p
        by_store[s][1] += 1
        by_format[r.get("format") if r.get("format") in FORMATS else "unknown"] += p
    return {
        "total": _round(sum(float(r["price_paid"]) for r in owned)),
        "count": len(owned),
        "by_year": [{"year": y, "total": _round(v[0]), "count": v[1]} for y, v in sorted(by_year.items(), reverse=True)],
        "by_month": [{"month": k, "total": _round(v)} for k, v in by_month.items()],
        "by_store": [{"store": s, "total": _round(v[0]), "count": v[1]}
                     for s, v in sorted(by_store.items(), key=lambda kv: (-kv[1][0], kv[0]))],
        "by_format": {k: _round(v) for k, v in by_format.items()},
        "undated": {"total": _round(undated_total), "count": undated_count},
        "preorders": {"total": _round(sum(float(r["price_paid"]) for r in pre)), "count": len(pre)},
    }


# ------------------------------------------------------------------ routes --
bp = Blueprint("addons", __name__)


def _conn():
    conn = dbm.connect(current_app.config["DB_PATH"])
    ensure_schema(conn)
    return conn


@bp.errorhandler(AddonError)
def _addon_error(e):
    return jsonify({"error": e.message}), e.status


@bp.get("/api/trash")
def trash_list():
    conn = _conn()
    try:
        purge_trash(conn, current_app.config["COVERS_DIR"])
        return jsonify({"items": list_trash(conn), "keep_days": TRASH_DAYS})
    finally:
        conn.close()


@bp.post("/api/trash/empty")
def trash_empty():
    conn = _conn()
    try:
        return jsonify({"removed": purge_trash(conn, current_app.config["COVERS_DIR"], everything=True)})
    finally:
        conn.close()


@bp.post("/api/trash/<int:trash_id>/restore")
def trash_restore(trash_id):
    conn = _conn()
    try:
        return jsonify({"restored_game_id": restore_game(conn, trash_id, current_app.config["COVERS_DIR"])})
    finally:
        conn.close()


@bp.delete("/api/trash/<int:trash_id>")
def trash_delete(trash_id):
    conn = _conn()
    try:
        if not purge_trash(conn, current_app.config["COVERS_DIR"], trash_id=trash_id):
            raise AddonError("That item is no longer in the trash.", 404)
        return jsonify({"deleted": trash_id})
    finally:
        conn.close()


@bp.get("/api/backups")
def backups_list():
    s = backup_settings(current_app)
    if current_app.config.get("DEMO_MODE"):
        return jsonify({"backups": [], "enabled": False, "demo": True, "keep": s["keep"], "include_covers": s["covers"],
                        "last_ok": None, "last_error": None})
    return jsonify({"backups": list_backups(backups_dir(current_app.config["STORAGE_ROOT"])), "enabled": s["enabled"],
                    "keep": s["keep"], "include_covers": s["covers"], **read_status(current_app)})


@bp.post("/api/backups/run")
def backups_run():
    if current_app.config.get("DEMO_MODE"):
        raise AddonError("Backups are switched off in demo mode.", 400)
    name = run_backup(current_app)
    if not name:
        raise AddonError("The backup failed. Check the container log.", 500)
    return jsonify({"name": name})


@bp.get("/api/backups/<name>")
def backups_download(name):
    p = backup_file(backups_dir(current_app.config["STORAGE_ROOT"]), name)
    if not p:
        raise AddonError("Backup not found.", 404)
    return send_file(p, as_attachment=True, download_name=name, mimetype="application/zip")


@bp.patch("/api/games/<int:game_id>/purchase")
def purchase_patch(game_id):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise AddonError("Expected a JSON object.")
    fields = clean_purchase_fields(data)
    conn = _conn()
    try:
        if not conn.execute("SELECT 1 FROM games WHERE id=?", (game_id,)).fetchone():
            raise AddonError("Game not found.", 404)
        if fields:
            sets = ", ".join(f'"{k}"=?' for k in fields)
            conn.execute(f"UPDATE games SET {sets}, updated_at=? WHERE id=?",
                         [*fields.values(), datetime.now().isoformat(timespec="seconds"), game_id])
            conn.commit()
        row = conn.execute("SELECT purchase_date, store, format FROM games WHERE id=?", (game_id,)).fetchone()
        return jsonify({k: row[k] for k in ("purchase_date", "store", "format")})
    finally:
        conn.close()


@bp.get("/api/stats/spending")
def spending():
    conn = _conn()
    try:
        rows = [dict(r) for r in conn.execute("SELECT list, price_paid, purchase_date, store, format FROM games")]
        stores = [r[0] for r in conn.execute("SELECT DISTINCT store FROM games WHERE store IS NOT NULL ORDER BY store")]
    finally:
        conn.close()
    out = spending_stats(rows)
    out["stores_used"] = stores
    return jsonify(out)


def _before_request():
    ensure_scheduler(current_app)
    # Snapshot a game into the trash just before the normal delete handler removes it.
    if request.method == "DELETE" and request.path.startswith("/api/games/"):
        tail = request.path[len("/api/games/"):].strip("/")
        if tail.isdigit():
            conn = _conn()
            try:
                snapshot_game(conn, int(tail), current_app.config["COVERS_DIR"])
            except Exception:
                current_app.logger.exception("Could not copy the game to the trash")
            finally:
                conn.close()


def register(app):
    """Wire the add-ons into the app. Call after auth setup and database migration."""
    conn = dbm.connect(app.config["DB_PATH"])
    try:
        ensure_schema(conn)
        purge_trash(conn, app.config["COVERS_DIR"])
    finally:
        conn.close()
    app.register_blueprint(bp)
    app.before_request(_before_request)
