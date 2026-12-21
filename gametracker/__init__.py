"""Game Tracker: a small self-hosted Flask + SQLite app."""
import json
import os
import re
import shutil
import tempfile
import threading
from datetime import date, datetime, timedelta

from flask import Flask, g, jsonify, request, send_from_directory

from . import db as dbm
from . import addons, demo, extras, health, sources, version
from . import playthroughs as pts

LISTS = ["playing", "backlog", "preorder", "wishlist", "completed"]
OWNED = ("playing", "backlog", "completed")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TEXT_FIELDS = ("title", "description", "notes", "platform", "edition", "my_review")
COMPLETIONS = ("main", "extras", "complete", "abandoned")
COVER_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _truthy(v):
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


class ApiError(Exception):
    def __init__(self, message, status=400, code=None):
        super().__init__(message)
        self.message, self.status, self.code = message, status, code


def _prepare_demo_dir(data_dir):
    """A fresh throwaway directory for demo mode that is guaranteed to be outside the real data dir."""
    wanted = os.path.realpath(os.environ.get("DEMO_DIR") or os.path.join(tempfile.gettempdir(), "gametracker-demo"))
    real = os.path.realpath(data_dir)
    overlaps = wanted == real or wanted.startswith(real + os.sep) or real.startswith(wanted + os.sep)
    if overlaps:
        return tempfile.mkdtemp(prefix="gametracker-demo-")
    shutil.rmtree(wanted, ignore_errors=True)
    os.makedirs(wanted, exist_ok=True)
    return wanted


def create_app(config=None):
    app = Flask(__name__, static_folder="static", static_url_path="/static")
    cfg = {
        "DATA_DIR": os.environ.get("DATA_DIR", "/data"),
        "DEMO_MODE": _truthy(os.environ.get("DEMO_MODE")),
        "RAWG_API_KEY": (os.environ.get("RAWG_API_KEY") or "").strip(),
        "STEAM_COUNTRY": (os.environ.get("STEAM_COUNTRY") or "US").strip().upper()[:2] or "US",
        "CURRENCY_SYMBOL": os.environ.get("CURRENCY_SYMBOL", "$"),
        "APP_PASSWORD": os.environ.get("APP_PASSWORD") or "",                   # empty = no login
        "STEAM_API_KEY": (os.environ.get("STEAM_API_KEY") or "").strip(),       # only for "Import Steam library"
        "HLTB_AUTO": True,      # look up time-to-beat in the background when a game is added
    }
    cfg.update(config or {})
    app.config.update(cfg)

    if cfg["DEMO_MODE"]:
        root = _prepare_demo_dir(cfg["DATA_DIR"])
        db_path = os.path.join(root, "demo.db")
    else:
        root = cfg["DATA_DIR"]
        db_path = os.path.join(root, "gametracker.db")
    covers_dir = os.path.join(root, "covers")
    os.makedirs(covers_dir, exist_ok=True)
    app.config.update(DB_PATH=db_path, COVERS_DIR=covers_dir, STORAGE_ROOT=root,
                      MAX_CONTENT_LENGTH=16 * 1024 * 1024)
    auth = extras.setup_auth(app, cfg, root)

    fresh = not os.path.exists(db_path)
    changes = dbm.migrate(db_path, backup=not cfg["DEMO_MODE"])
    if changes:
        app.logger.warning("Database upgraded: %s", ", ".join(changes))
    legacy = os.path.join(root, "games.db")     # database of the earlier matthewtrains/game-tracker app
    if fresh and not cfg["DEMO_MODE"] and os.path.exists(legacy):
        try:
            count = dbm.import_legacy(db_path, legacy)
            app.logger.warning("Imported %d games from the earlier games.db (left untouched).", count)
        except Exception:
            app.logger.exception("Could not import the earlier games.db; starting empty. The old file is untouched.")
    if cfg["DEMO_MODE"]:
        conn = dbm.connect(db_path)
        try:
            demo.seed(conn, covers_dir)
        finally:
            conn.close()
    # One-time: older games get playthrough #1 from their rating, review, completion and sessions.
    # Runs after the legacy import and the demo seed so their games are included.
    conn = dbm.connect(db_path)
    try:
        made = pts.run_migration(conn)
        if made:
            app.logger.warning("Created playthrough #1 for %d existing games.", made)
    finally:
        conn.close()
    addons.register(app)        # trash / undo delete, automatic backups, purchase details
    # Lookup results are recorded for the source health panel. Demo mode never records (and never looks anything up).
    health.configure(None if cfg["DEMO_MODE"] else db_path)

    # ------------------------------------------------------------ helpers --
    def get_db():
        if "db" not in g:
            g.db = dbm.connect(db_path)
        return g.db

    @app.teardown_appcontext
    def _close_db(_exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.errorhandler(ApiError)
    def _api_error(e):
        body = {"error": e.message}
        if e.code:
            body["code"] = e.code
        return jsonify(body), e.status

    @app.errorhandler(404)
    def _not_found(_e):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Not found."}), 404
        return "Not found", 404

    @app.errorhandler(413)
    def _too_big(_e):
        return jsonify({"error": "That upload is too large (12 MB at most)."}), 413

    @app.errorhandler(405)
    def _bad_method(_e):
        return jsonify({"error": "Method not allowed."}), 405

    @app.errorhandler(500)
    def _server_error(_e):
        return jsonify({"error": "Something went wrong on the server. Check the container log."}), 500

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        if request.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def now():
        return datetime.now().isoformat(timespec="seconds")

    def body():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ApiError("Expected a JSON object.")
        return data

    def as_list(v):
        if v is None:
            return []
        if isinstance(v, str):
            v = v.split(",")
        if not isinstance(v, (list, tuple)):
            raise ApiError("Expected a list.")
        out = []
        for item in v:
            item = str(item).strip()
            if item and item not in out:
                out.append(item[:80])
        return out

    def clean_money(v, label):
        if v is None or v == "":
            return None
        try:
            n = round(float(v), 2)
        except (TypeError, ValueError):
            raise ApiError(f"{label} must be a number.")
        if not (0 <= n < 1_000_000):
            raise ApiError(f"{label} must be between 0 and 999999.")
        return n

    def clean_date(v, label):
        if v is None or v == "":
            return None
        v = str(v).strip()
        try:
            if not DATE_RE.match(v):
                raise ValueError
            date.fromisoformat(v)
        except ValueError:
            raise ApiError(f"{label} must be a date like 2026-01-31.")
        return v

    def clean_fields(data):
        """Validate the user-editable game fields present in `data`."""
        out = {}
        for f in TEXT_FIELDS:
            if f in data:
                v = data[f]
                v = "" if v is None else str(v).strip()
                out[f] = v[:20000] if f in ("description", "notes", "my_review") else v[:300]
        if "title" in out and not out["title"]:
            raise ApiError("Title is required.")
        for f in ("description", "notes", "platform", "edition", "my_review"):
            if f in out and out[f] == "":
                out[f] = None
        if "list" in data:
            if data["list"] not in LISTS:
                raise ApiError(f"List must be one of: {', '.join(LISTS)}.")
            out["list"] = data["list"]
        if "priority" in data:
            out["priority"] = 1 if data["priority"] else 0
        if "release_date" in data:
            out["release_date"] = clean_date(data["release_date"], "Release date")
        for f in ("platforms", "genres"):
            if f in data:
                out[f] = json.dumps(as_list(data[f]))
        if "metacritic" in data:
            v = data["metacritic"]
            if v is None or v == "":
                out["metacritic"] = None
            else:
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise ApiError("Metacritic score must be a whole number.")
                if not 0 <= v <= 100:
                    raise ApiError("Metacritic score must be between 0 and 100.")
                out["metacritic"] = v
        if "user_score" in data:
            v = data["user_score"]
            if v is None or v == "":
                out["user_score"] = None
            else:
                try:
                    v = round(float(v), 1)
                except (TypeError, ValueError):
                    raise ApiError("User score must be a number.")
                if not 0 <= v <= 10:
                    raise ApiError("User score must be between 0 and 10.")
                out["user_score"] = v
        if "my_rating" in data:
            v = data["my_rating"]
            if v is None or v == "":
                out["my_rating"] = None
            else:
                try:
                    v = round(float(v), 1)
                except (TypeError, ValueError):
                    raise ApiError("My rating must be a number.")
                if not 0 <= v <= 10:
                    raise ApiError("My rating must be between 0 and 10.")
                out["my_rating"] = v
        if "completion" in data:
            v = data["completion"] or None
            if v is not None and v not in COMPLETIONS:
                raise ApiError(f"Completion must be one of: {', '.join(COMPLETIONS)}.")
            out["completion"] = v
        if "price_paid" in data:
            out["price_paid"] = clean_money(data["price_paid"], "Price paid")
        if "base_price" in data:
            out["base_price"] = clean_money(data["base_price"], "Base price")
        if "steam_appid" in data:
            v = data["steam_appid"]
            try:
                out["steam_appid"] = int(v) if v not in (None, "") else None
            except (TypeError, ValueError):
                raise ApiError("Steam app id must be a number.")
        try:
            out.update(addons.clean_purchase_fields(data))
        except addons.AddonError as e:
            raise ApiError(e.message, e.status)
        if "event_id" in data:
            v = data["event_id"]
            if v in (None, "", 0, "0"):
                out["event_id"] = None
            else:
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise ApiError("Unknown event.")
                if not get_db().execute("SELECT 1 FROM events WHERE id=?", (v,)).fetchone():
                    raise ApiError("Unknown event.")
                out["event_id"] = v
        return out

    def loads(s):
        try:
            v = json.loads(s) if s else []
            return v if isinstance(v, list) else []
        except ValueError:
            return []

    def time_to_beat(row):
        main, extra, comp = row["hltb_main"], row["hltb_extra"], row["hltb_complete"]
        if main or extra or comp:
            return {"source": "demo" if row["hltb_status"] == "demo" else "hltb", "main": main, "extra": extra, "complete": comp,
                    "matched_name": row["hltb_name"], "hltb_id": row["hltb_id"],
                    "status": row["hltb_status"], "checked_at": row["hltb_checked_at"]}
        if row["rawg_playtime"]:
            return {"source": "rawg", "main": row["rawg_playtime"], "extra": None, "complete": None,
                    "status": row["hltb_status"], "checked_at": row["hltb_checked_at"]}
        return {"source": None, "main": None, "extra": None, "complete": None,
                "status": row["hltb_status"], "checked_at": row["hltb_checked_at"]}

    def game_json(row):
        d = {k: row[k] for k in row.keys() if not k.startswith("hltb_") and k != "rawg_playtime"}
        d["platforms"] = loads(row["platforms"])
        d["genres"] = loads(row["genres"])
        d["priority"] = bool(row["priority"])
        d["cover_url"] = f"/covers/{row['cover']}" if row["cover"] else "/static/placeholder.svg"
        d["played_minutes"] = row["played_minutes"] if "played_minutes" in row.keys() else 0
        keys = row.keys()
        if "playthrough_count" in keys:
            # current_minutes: time not part of a finished run (what progress and "hours left" use).
            # latest_minutes: time in the newest run ("Completed in 9h"); all time when there are no runs.
            d["latest_minutes"] = row["latest_minutes"] if row["latest_playthrough_id"] else d["played_minutes"]
            d["active_playthrough"] = ({"id": row["active_playthrough_id"], "number": row["active_playthrough_number"]}
                                       if row["active_playthrough_id"] else None)
        d["time_to_beat"] = time_to_beat(row)
        return d

    GAME_SQL = (
        "SELECT games.*, COALESCE((SELECT SUM(minutes) FROM sessions WHERE game_id = games.id), 0) AS played_minutes, "
        "(SELECT COUNT(*) FROM playthroughs p WHERE p.game_id = games.id) AS playthrough_count, "
        "(SELECT COUNT(*) FROM playthroughs p WHERE p.game_id = games.id AND p.status = 'completed') AS completion_count, "
        "(SELECT p.id FROM playthroughs p WHERE p.game_id = games.id AND p.status = 'playing' "
        " ORDER BY p.number DESC LIMIT 1) AS active_playthrough_id, "
        "(SELECT p.number FROM playthroughs p WHERE p.game_id = games.id AND p.status = 'playing' "
        " ORDER BY p.number DESC LIMIT 1) AS active_playthrough_number, "
        "(SELECT p.id FROM playthroughs p WHERE p.game_id = games.id ORDER BY p.number DESC LIMIT 1) "
        " AS latest_playthrough_id, "
        "COALESCE((SELECT SUM(s.minutes) FROM sessions s WHERE s.playthrough_id = (SELECT p.id FROM playthroughs p "
        " WHERE p.game_id = games.id ORDER BY p.number DESC LIMIT 1)), 0) AS latest_minutes, "
        "COALESCE((SELECT SUM(s.minutes) FROM sessions s LEFT JOIN playthroughs p ON p.id = s.playthrough_id "
        " WHERE s.game_id = games.id AND (p.id IS NULL OR p.status = 'playing')), 0) AS current_minutes "
        "FROM games")

    def load_game(game_id):
        row = get_db().execute(GAME_SQL + " WHERE id=?", (game_id,)).fetchone()
        if not row:
            raise ApiError("Game not found.", 404)
        return row

    def update_game(game_id, fields):
        if not fields:
            return
        fields = dict(fields, updated_at=now())
        sets = ", ".join(f'"{k}"=?' for k in fields)
        get_db().execute(f"UPDATE games SET {sets} WHERE id=?", [*fields.values(), game_id])
        get_db().commit()

    def session_json(row):
        return {k: row[k] for k in ("id", "game_id", "date", "minutes", "note", "playthrough_id")}

    def playthrough_fields(data):
        """Validate the user-editable playthrough fields present in `data`."""
        out = {}
        if "label" in data:
            out["label"] = str(data["label"] or "").strip()[:100] or None
        if "review" in data:
            out["review"] = str(data["review"] or "").strip()[:20000] or None
        for f, label in (("started_on", "Start date"), ("finished_on", "Finish date")):
            if f in data:
                out[f] = clean_date(data[f], label)
        if "status" in data:
            if data["status"] not in pts.STATUSES:
                raise ApiError(f"Status must be one of: {', '.join(pts.STATUSES)}.")
            out["status"] = data["status"]
        if "completion" in data:
            v = data["completion"] or None
            if v is not None and v not in pts.COMPLETIONS:
                raise ApiError(f"Completion must be one of: {', '.join(pts.COMPLETIONS)}.")
            out["completion"] = v
        if "rating" in data:
            v = data["rating"]
            if v is None or v == "":
                out["rating"] = None
            else:
                try:
                    v = round(float(v), 1)
                except (TypeError, ValueError):
                    raise ApiError("Rating must be a number.")
                if not 0 <= v <= 10:
                    raise ApiError("Rating must be between 0 and 10.")
                out["rating"] = v
        if out.get("status") == "playing":
            out.setdefault("finished_on", None)
        if out.get("status") == "abandoned":
            out["completion"] = None
        return out

    def game_with_playthroughs(game_id):
        return {"game": game_json(load_game(game_id)), "playthroughs": pts.list_for_game(get_db(), game_id)}

    def store_hltb(conn, game_id, result):
        stamp = now()
        if result["status"] == "ok":
            conn.execute("UPDATE games SET hltb_id=?, hltb_name=?, hltb_main=?, hltb_extra=?, hltb_complete=?, "
                         "hltb_status='ok', hltb_checked_at=? WHERE id=?",
                         (result.get("hltb_id"), result.get("hltb_name"), result.get("main"), result.get("extra"),
                          result.get("complete"), stamp, game_id))
        elif result["status"] == "not_found":
            # Remember that we looked (so we don't ask again on every open) but keep any earlier times.
            conn.execute("UPDATE games SET hltb_status = CASE WHEN hltb_status='demo' THEN 'demo' ELSE 'not_found' END, "
                         "hltb_checked_at=? WHERE id=?", (stamp, game_id))
        else:
            conn.execute("UPDATE games SET hltb_status = CASE WHEN hltb_status='demo' THEN 'demo' ELSE 'error' END "
                         "WHERE id=?", (game_id,))
        conn.commit()

    def hltb_in_background(game_id, title):
        def work():
            result = sources.hltb_lookup(title)
            conn = dbm.connect(db_path)
            try:
                store_hltb(conn, game_id, result)
            except Exception:  # pragma: no cover - best effort
                app.logger.exception("Could not store time-to-beat")
            finally:
                conn.close()
        threading.Thread(target=work, daemon=True).start()

    # -------------------------------------------------------------- pages --
    @app.get("/")
    def index():
        resp = send_from_directory(app.static_folder, "index.html")
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/sw.js")
    def service_worker():
        """Served from the root so it can control the whole app. The cache name follows the app version."""
        with open(os.path.join(app.static_folder, "sw.js"), encoding="utf-8") as f:
            text = f.read()
        notes = version.local_changelog()
        ver = (notes[0]["version"] if notes else "dev") + "-" + version.build_info()["short"]
        resp = app.response_class(text.replace("__APP_VERSION__", ver), mimetype="text/javascript")
        resp.headers["Service-Worker-Allowed"] = "/"
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/covers/<path:name>")
    def covers(name):
        if not COVER_NAME_RE.match(name):
            raise ApiError("Not found.", 404)
        resp = send_from_directory(covers_dir, name, max_age=86400)
        resp.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
        return resp

    # ---------------------------------------------------------------- api --
    @app.get("/api/health")
    def health_check():
        get_db().execute("SELECT 1").fetchone()
        return jsonify({"status": "ok", "demo_mode": cfg["DEMO_MODE"]})

    @app.get("/api/config")
    def config_():
        return jsonify({
            "demo_mode": cfg["DEMO_MODE"],
            "rawg_enabled": bool(cfg["RAWG_API_KEY"]),
            "currency_symbol": cfg["CURRENCY_SYMBOL"],
            "steam_country": cfg["STEAM_COUNTRY"],
            "lists": LISTS,
            "auth_required": auth["required"],
            "feed_token": auth["token"],            # only set when a password protects the app
            "steam_import": bool(cfg["STEAM_API_KEY"]),
        })

    @app.get("/api/health/sources")
    def sources_health():
        if cfg["DEMO_MODE"]:
            return jsonify({"sources": health.demo_status(), "demo": True})
        return jsonify({"sources": health.status(get_db(), rawg_key=bool(cfg["RAWG_API_KEY"]),
                                                 update_check=version.update_check_enabled())})

    @app.post("/api/health/sources/test")
    def sources_health_test():
        if cfg["DEMO_MODE"]:
            return jsonify({"results": health.demo_probe(), "sources": health.demo_status(), "demo": True})
        results = health.probe(cfg)
        return jsonify({"results": results, "sources": health.status(get_db(), rawg_key=bool(cfg["RAWG_API_KEY"]),
                                                                      update_check=version.update_check_enabled())})

    @app.get("/api/version")
    def version_():
        return jsonify(version.version_info())

    @app.get("/api/search")
    def search():
        q = (request.args.get("q") or "").strip()
        if request.args.get("source") == "steam":       # the Steam store needs no key
            if len(q) < 2:
                return jsonify({"results": []})
            try:
                return jsonify({"results": sources.steam_search(q, cfg["STEAM_COUNTRY"])})
            except sources.SourceError as e:
                raise ApiError(str(e), 502, "steam_error")
        if not cfg["RAWG_API_KEY"]:
            raise ApiError("RAWG search is off because no RAWG_API_KEY is set. You can still search Steam or add games manually.",
                           503, "no_key")
        if len(q) < 2:
            return jsonify({"results": []})
        try:
            return jsonify({"results": sources.rawg_search(q, cfg["RAWG_API_KEY"])})
        except sources.SourceError as e:
            raise ApiError(str(e), 502, "rawg_error")

    @app.get("/api/games")
    def games_list():
        rows = get_db().execute(GAME_SQL + " ORDER BY priority DESC, title COLLATE NOCASE").fetchall()
        return jsonify({"games": [game_json(r) for r in rows]})

    @app.post("/api/games")
    def games_add():
        data = body()
        fields = {"list": "backlog"}
        warning = None
        rawg_id = data.get("rawg_id")
        title = str(data.get("title") or "").strip()
        if data.get("skip_duplicate") and rawg_id in (None, ""):
            # Used by bulk import: adding the same title or Steam app twice returns the existing game.
            for r in get_db().execute(GAME_SQL).fetchall():
                same_app = data.get("steam_appid") not in (None, "") and str(r["steam_appid"]) == str(data["steam_appid"])
                if same_app or (title and sources._norm(r["title"]) == sources._norm(title)):
                    return jsonify({"game": game_json(r), "duplicate": True})
        if data.get("match") and rawg_id in (None, "") and title and cfg["RAWG_API_KEY"]:
            try:        # bulk import: use RAWG's details when a result clearly matches the title
                rawg_id = sources.rawg_best_match(title, cfg["RAWG_API_KEY"])
            except sources.SourceError:
                rawg_id = None
            if rawg_id and get_db().execute("SELECT 1 FROM games WHERE rawg_id=?", (rawg_id,)).fetchone() \
                    and data.get("skip_duplicate"):
                row = get_db().execute(GAME_SQL + " WHERE rawg_id=?", (rawg_id,)).fetchone()
                return jsonify({"game": game_json(row), "duplicate": True})
            if rawg_id:
                data = {k: v for k, v in data.items() if k != "title"}     # keep RAWG's spelling of the name
        if rawg_id not in (None, ""):
            if not cfg["RAWG_API_KEY"]:
                raise ApiError("No RAWG_API_KEY is set, so games can only be added manually.", 503, "no_key")
            try:
                rawg_id = int(rawg_id)
            except (TypeError, ValueError):
                raise ApiError("Invalid RAWG id.")
            try:
                info = sources.rawg_details(rawg_id, cfg["RAWG_API_KEY"])
            except sources.SourceError as e:
                raise ApiError(str(e), 502, "rawg_error")
            cover = sources.cache_cover(info.get("cover_url"), covers_dir, f"rawg-{rawg_id}")
            if info.get("cover_url") and not cover:
                warning = "The cover image could not be downloaded, so a placeholder is shown."
            fields.update(
                title=info["title"] or "Untitled", rawg_id=rawg_id, rawg_slug=info.get("rawg_slug"), cover=cover,
                release_date=info.get("release_date"), platforms=json.dumps(info.get("platforms") or []),
                genres=json.dumps(info.get("genres") or []), metacritic=info.get("metacritic"),
                description=info.get("description"), rawg_playtime=info.get("rawg_playtime"))
        elif data.get("steam_lookup") not in (None, ""):
            # Added from a Steam store search: details, list price and cover all come from Steam.
            try:
                info = sources.steam_details(int(data["steam_lookup"]), cfg["STEAM_COUNTRY"])
            except (TypeError, ValueError):
                raise ApiError("Invalid Steam app id.")
            except sources.SourceError as e:
                raise ApiError(str(e), 502, "steam_error")
            cover = sources.steam_cover(info["steam_appid"], covers_dir)
            if not cover:
                warning = "The cover image could not be downloaded, so a placeholder is shown."
            fields.update(
                title=info["title"], steam_appid=info["steam_appid"], cover=cover, release_date=info["release_date"],
                platforms=json.dumps(info["platforms"]), genres=json.dumps(info["genres"]), metacritic=info["metacritic"],
                description=info["description"], base_price=info["base_price"], platform="PC",
                store="Steam", format="digital")
        fields.update(clean_fields(data))     # anything the user typed wins over RAWG
        if not fields.get("title"):
            raise ApiError("Title is required.")
        stamp = now()
        fields.update(created_at=stamp, updated_at=stamp)
        if fields["list"] == "completed":
            fields["completed_at"] = date.today().isoformat()
        cols = ", ".join(f'"{k}"' for k in fields)
        cur = get_db().execute(f"INSERT INTO games ({cols}) VALUES ({', '.join('?' * len(fields))})",
                               list(fields.values()))
        get_db().commit()
        game_id = cur.lastrowid
        if data.get("steam_cover") and fields.get("steam_appid") and not fields.get("cover"):
            name = sources.steam_cover(fields["steam_appid"], covers_dir)
            if name:
                get_db().execute("UPDATE games SET cover=? WHERE id=?", (name, game_id))
                get_db().commit()
        try:
            minutes = int(data.get("played_minutes") or 0)
        except (TypeError, ValueError):
            minutes = 0
        if 0 < minutes < 10_000_000:
            # A total brought over from elsewhere has no date, so it never distorts the monthly or yearly charts.
            get_db().execute("INSERT INTO sessions (game_id, date, minutes, note, created_at) VALUES (?,?,?,?,?)",
                             (game_id, None, minutes, str(data.get("played_note") or "Imported total")[:500], stamp))
            get_db().commit()
        if pts.backfill(get_db(), game_id):      # added as completed, rated, or with imported time: that is run #1
            get_db().commit()
        if app.config["HLTB_AUTO"] and not data.get("skip_lookup"):
            hltb_in_background(cur.lastrowid, fields["title"])
        out = {"game": game_json(load_game(cur.lastrowid))}
        if warning:
            out["warning"] = warning
        return jsonify(out), 201

    @app.get("/api/games/<int:game_id>")
    def games_get(game_id):
        row = load_game(game_id)
        sess = get_db().execute("SELECT * FROM sessions WHERE game_id=? ORDER BY date DESC, id DESC",
                                (game_id,)).fetchall()
        return jsonify({"game": game_json(row), "sessions": [session_json(s) for s in sess],
                        "playthroughs": pts.list_for_game(get_db(), game_id)})

    def change_list(game_id, row, target):
        """Moving to Completed closes the active playthrough; leaving Completed for Now Playing reopens the newest
        one (Reopen / undo); moving a game with finished runs to Now Playing from elsewhere starts a new one."""
        conn = get_db()
        if target == row["list"]:
            return
        if target == "completed":
            pts.finish(conn, game_id, completion=row["completion"] if row["completion"] in pts.COMPLETIONS else None)
        elif target == "playing":
            if row["list"] == "completed":
                pts.reopen(conn, game_id)
            elif pts.latest(conn, game_id) is not None and pts.active(conn, game_id) is None:
                pts.create(conn, game_id, started_on=date.today().isoformat(), attach_loose=True)
        pts.sync_game(conn, game_id)

    @app.patch("/api/games/<int:game_id>")
    def games_patch(game_id):
        row = load_game(game_id)
        fields = clean_fields(body())
        if fields.get("list") == "completed" and row["list"] != "completed":
            fields["completed_at"] = date.today().isoformat()
        update_game(game_id, fields)
        conn = get_db()
        pts.apply_game_fields(conn, game_id, fields)
        if "list" in fields:
            change_list(game_id, row, fields["list"])
        pts.sync_game(conn, game_id)
        conn.commit()
        return jsonify({"game": game_json(load_game(game_id))})

    @app.post("/api/games/<int:game_id>/move")
    def games_move(game_id):
        row = load_game(game_id)
        target = body().get("list")
        if target not in LISTS:
            raise ApiError(f"List must be one of: {', '.join(LISTS)}.")
        fields = {"list": target}
        if target == "completed" and row["list"] != "completed":
            fields["completed_at"] = date.today().isoformat()
        update_game(game_id, fields)
        change_list(game_id, row, target)
        get_db().commit()
        return jsonify({"game": game_json(load_game(game_id))})

    # ------------------------------------------------------ playthroughs --
    @app.get("/api/games/<int:game_id>/playthroughs")
    def playthroughs_list(game_id):
        load_game(game_id)
        return jsonify({"playthroughs": pts.list_for_game(get_db(), game_id)})

    @app.post("/api/games/<int:game_id>/replay")
    def games_replay(game_id):
        """Start playthrough #n+1 and move the game to Now Playing."""
        load_game(game_id)
        data = request.get_json(silent=True) or {}
        conn = get_db()
        try:
            pts.replay(conn, game_id, label=(str(data.get("label") or "").strip()[:100] or None))
        except ValueError as e:
            conn.rollback()
            raise ApiError(str(e), 409)
        conn.execute("UPDATE games SET list='playing', updated_at=? WHERE id=?", (now(), game_id))
        pts.sync_game(conn, game_id)
        conn.commit()
        return jsonify(game_with_playthroughs(game_id))

    @app.post("/api/games/<int:game_id>/finish")
    def games_finish(game_id):
        """Close the active playthrough (completed or abandoned) and move the game to Completed."""
        load_game(game_id)
        data = request.get_json(silent=True) or {}
        status = data.get("status") or "completed"
        if status not in pts.FINISHED:
            raise ApiError("Status must be completed or abandoned.")
        completion = data.get("completion") or None
        if completion is not None and completion not in pts.COMPLETIONS:
            raise ApiError(f"Completion must be one of: {', '.join(pts.COMPLETIONS)}.")
        day = clean_date(data.get("finished_on"), "Finish date") or date.today().isoformat()
        conn = get_db()
        pts.finish(conn, game_id, status=status, completion=completion, finished_on=day)
        conn.execute("UPDATE games SET list='completed', completed_at=?, updated_at=? WHERE id=?", (day, now(), game_id))
        pts.sync_game(conn, game_id)
        conn.commit()
        return jsonify(game_with_playthroughs(game_id))

    @app.post("/api/games/<int:game_id>/reopen")
    def games_reopen(game_id):
        """Undo a finish: the newest playthrough is in progress again and the game moves to `list` (Now Playing)."""
        load_game(game_id)
        target = (request.get_json(silent=True) or {}).get("list") or "playing"
        if target not in LISTS or target == "completed":
            raise ApiError("Reopen moves the game to a list other than Completed.")
        conn = get_db()
        pts.reopen(conn, game_id)
        conn.execute("UPDATE games SET list=?, updated_at=? WHERE id=?", (target, now(), game_id))
        pts.sync_game(conn, game_id)      # completed_at is kept, as Reopen always did
        conn.commit()
        return jsonify(game_with_playthroughs(game_id))

    @app.patch("/api/playthroughs/<int:playthrough_id>")
    def playthroughs_patch(playthrough_id):
        conn = get_db()
        run = pts.get(conn, playthrough_id)
        if not run:
            raise ApiError("Playthrough not found.", 404)
        fields = playthrough_fields(body())
        if fields.get("status") in pts.FINISHED and not (fields.get("finished_on") or run["finished_on"]):
            fields["finished_on"] = date.today().isoformat()
        pts.update(conn, playthrough_id, fields)
        pts.sync_game(conn, run["game_id"])
        conn.execute("UPDATE games SET updated_at=? WHERE id=?", (now(), run["game_id"]))
        conn.commit()
        return jsonify(game_with_playthroughs(run["game_id"]))

    @app.delete("/api/playthroughs/<int:playthrough_id>")
    def playthroughs_delete(playthrough_id):
        conn = get_db()
        run = pts.get(conn, playthrough_id)
        if not run:
            raise ApiError("Playthrough not found.", 404)
        pts.delete(conn, playthrough_id)
        pts.sync_game(conn, run["game_id"])
        conn.commit()
        return jsonify(game_with_playthroughs(run["game_id"]))

    @app.delete("/api/games/<int:game_id>")
    def games_delete(game_id):
        row = load_game(game_id)
        conn = get_db()
        conn.execute("DELETE FROM sessions WHERE game_id=?", (game_id,))
        conn.execute("DELETE FROM playthroughs WHERE game_id=?", (game_id,))
        conn.execute("DELETE FROM games WHERE id=?", (game_id,))
        conn.commit()
        ctx["drop_cover_file"](row["cover"])
        return jsonify({"deleted": game_id})

    @app.post("/api/games/<int:game_id>/timetobeat")
    def games_ttb(game_id):
        row = load_game(game_id)
        refresh = bool((request.get_json(silent=True) or {}).get("refresh"))
        message = None
        if refresh or not row["hltb_checked_at"]:
            result = sources.hltb_lookup(row["title"])
            store_hltb(get_db(), game_id, result)
            if result["status"] != "ok":
                message = result.get("message")
                had = row["hltb_main"] or row["hltb_extra"] or row["hltb_complete"]
                if had:
                    message += " Keeping the times already saved."
                elif row["rawg_playtime"]:
                    message += " Showing RAWG's average playtime instead."
            row = load_game(game_id)
        out = {"time_to_beat": time_to_beat(row), "fetched": refresh or message is not None}
        if message:
            out["message"] = message
        return jsonify(out)

    @app.post("/api/games/<int:game_id>/userscore")
    def games_userscore(game_id):
        """Metacritic user score. Looked up once per game, then cached until refresh is asked for."""
        row = load_game(game_id)
        refresh = bool((request.get_json(silent=True) or {}).get("refresh"))
        message = None
        if row["mc_status"] == "demo":
            message = "This is a fictional demo game, so there is nothing to look up."
        elif refresh or not row["mc_checked_at"]:
            result = sources.metacritic_lookup(row["title"])
            conn = get_db()
            if result["status"] == "ok":
                # A score typed in by hand is only replaced when Metacritic actually has one.
                conn.execute("UPDATE games SET mc_slug=?, mc_status='ok', mc_checked_at=?, "
                             "user_score=COALESCE(?, user_score), metacritic=COALESCE(metacritic, ?) WHERE id=?",
                             (result["slug"], now(), result["user_score"], result["critic_score"], game_id))
            elif result["status"] == "not_found":
                conn.execute("UPDATE games SET mc_status='not_found', mc_checked_at=? WHERE id=?", (now(), game_id))
            else:   # network trouble: do not mark as checked, so it is tried again later
                conn.execute("UPDATE games SET mc_status='error' WHERE id=?", (game_id,))
            conn.commit()
            message = result.get("message")
            row = load_game(game_id)
        out = {"game": game_json(row)}
        if message:
            out["message"] = message
        return jsonify(out)

    @app.get("/api/games/<int:game_id>/base-price")
    def games_base_price(game_id):
        row = load_game(game_id)
        title = (request.args.get("title") or "").strip() or row["title"]
        try:
            result = sources.steam_base_price(title, cfg["STEAM_COUNTRY"])
        except sources.SourceError as e:
            raise ApiError(str(e), 502, "steam_error")
        result["note"] = "Steam storefront price. Only works for games sold on Steam (PC)."
        return jsonify(result)     # nothing is saved here; the UI saves when the user presses Save

    @app.get("/api/games/<int:game_id>/sessions")
    def sessions_list(game_id):
        load_game(game_id)
        rows = get_db().execute("SELECT * FROM sessions WHERE game_id=? ORDER BY date DESC, id DESC",
                                (game_id,)).fetchall()
        return jsonify({"sessions": [session_json(r) for r in rows], "total_minutes": sum(r["minutes"] for r in rows)})

    @app.post("/api/games/<int:game_id>/sessions")
    def sessions_add(game_id):
        load_game(game_id)
        data = body()
        try:
            minutes = int(round(float(data.get("hours") or 0) * 60 + float(data.get("minutes") or 0)))
        except (TypeError, ValueError):
            raise ApiError("Hours and minutes must be numbers.")
        if minutes <= 0:
            raise ApiError("Enter how long you played.")
        if minutes > 24 * 60:
            raise ApiError("A single session can't be longer than 24 hours.")
        day = clean_date(data.get("date"), "Date") or date.today().isoformat()
        note = (str(data.get("note") or "").strip() or None)
        run = pts.active(get_db(), game_id)       # new sessions belong to the run in progress, if any
        cur = get_db().execute("INSERT INTO sessions (game_id, date, minutes, note, created_at, playthrough_id) "
                               "VALUES (?,?,?,?,?,?)", (game_id, day, minutes, note[:500] if note else None, now(),
                                                        run["id"] if run else None))
        get_db().commit()
        row = get_db().execute("SELECT * FROM sessions WHERE id=?", (cur.lastrowid,)).fetchone()
        return jsonify({"session": session_json(row)}), 201

    @app.delete("/api/sessions/<int:session_id>")
    def sessions_delete(session_id):
        cur = get_db().execute("DELETE FROM sessions WHERE id=?", (session_id,))
        get_db().commit()
        if not cur.rowcount:
            raise ApiError("Session not found.", 404)
        return jsonify({"deleted": session_id})

    def event_fields(data, partial):
        out = {}
        if "name" in data or not partial:
            name = str(data.get("name") or "").strip()
            if not name:
                raise ApiError("Event name is required.")
            out["name"] = name[:200]
        if "date" in data:
            out["date"] = clean_date(data["date"], "Event date")
        if "notes" in data:
            out["notes"] = (str(data["notes"] or "").strip() or None)
        return out

    def event_json(row):
        return {k: row[k] for k in ("id", "name", "date", "notes")}

    @app.get("/api/events")
    def events_list():
        rows = get_db().execute("SELECT * FROM events ORDER BY date IS NULL, date, name COLLATE NOCASE").fetchall()
        return jsonify({"events": [event_json(r) for r in rows]})

    @app.post("/api/events")
    def events_add():
        f = event_fields(body(), partial=False)
        cur = get_db().execute("INSERT INTO events (name, date, notes, created_at) VALUES (?,?,?,?)",
                               (f["name"], f.get("date"), f.get("notes"), now()))
        get_db().commit()
        return jsonify({"event": event_json(get_db().execute("SELECT * FROM events WHERE id=?",
                                                              (cur.lastrowid,)).fetchone())}), 201

    @app.patch("/api/events/<int:event_id>")
    def events_patch(event_id):
        if not get_db().execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone():
            raise ApiError("Event not found.", 404)
        f = event_fields(body(), partial=True)
        if f:
            sets = ", ".join(f'"{k}"=?' for k in f)
            get_db().execute(f"UPDATE events SET {sets} WHERE id=?", [*f.values(), event_id])
            get_db().commit()
        return jsonify({"event": event_json(get_db().execute("SELECT * FROM events WHERE id=?",
                                                              (event_id,)).fetchone())})

    @app.delete("/api/events/<int:event_id>")
    def events_delete(event_id):
        conn = get_db()
        if not conn.execute("SELECT 1 FROM events WHERE id=?", (event_id,)).fetchone():
            raise ApiError("Event not found.", 404)
        conn.execute("UPDATE games SET event_id=NULL WHERE event_id=?", (event_id,))  # games are kept
        conn.execute("DELETE FROM events WHERE id=?", (event_id,))
        conn.commit()
        return jsonify({"deleted": event_id})

    @app.get("/api/stats")
    def stats():
        conn = get_db()
        games = conn.execute(GAME_SQL).fetchall()
        today = date.today()

        counts = {name: 0 for name in LISTS}
        for r in games:
            if r["list"] in counts:
                counts[r["list"]] += 1

        owned = [r for r in games if r["list"] in OWNED]
        priced = [r for r in owned if r["price_paid"] is not None]
        spent = round(sum(r["price_paid"] for r in priced), 2)
        compared = [r for r in priced if r["base_price"] is not None]
        pre = [r for r in games if r["list"] == "preorder" and r["price_paid"] is not None]

        total_minutes = conn.execute("SELECT COALESCE(SUM(minutes),0) FROM sessions").fetchone()[0]
        since = (today - timedelta(days=29)).isoformat()
        last30 = conn.execute("SELECT COALESCE(SUM(minutes),0) FROM sessions WHERE date >= ? AND date <= ?",
                              (since, today.isoformat())).fetchone()[0]

        months, y, m = [], today.year, today.month
        for _ in range(6):
            months.append(f"{y:04d}-{m:02d}")
            m -= 1
            if m == 0:
                y, m = y - 1, 12
        months.reverse()
        by_month = dict(conn.execute("SELECT substr(date,1,7) AS ym, SUM(minutes) FROM sessions GROUP BY ym").fetchall())
        monthly = [{"month": k, "minutes": by_month.get(k, 0) or 0} for k in months]

        def remaining(rows):
            hours, unknown = 0.0, 0
            for r in rows:
                main = time_to_beat(r)["main"]
                if not main:
                    unknown += 1
                    continue
                hours += max(main - r["current_minutes"] / 60.0, 0)     # finished runs don't count toward a replay
            return {"hours": round(hours, 1), "games": len(rows), "games_without_estimate": unknown}

        def top(field, own_field=None):
            tally = {}
            for r in games:
                names = [r[own_field]] if own_field and r[own_field] else loads(r[field])
                for n in names:
                    tally[n] = tally.get(n, 0) + 1
            return [{"name": k, "count": v} for k, v in sorted(tally.items(), key=lambda t: (-t[1], t[0]))[:8]]

        played = sorted((r for r in games if r["played_minutes"] > 0), key=lambda r: -r["played_minutes"])[:10]
        most_played = []
        for r in played:
            hours = r["played_minutes"] / 60.0
            most_played.append({
                "id": r["id"], "title": r["title"], "list": r["list"], "minutes": r["played_minutes"],
                "price_paid": r["price_paid"],
                "cost_per_hour": round(r["price_paid"] / hours, 2) if r["price_paid"] is not None and hours > 0 else None,
            })

        total_completions = conn.execute(
            "SELECT COUNT(*) FROM playthroughs p JOIN games g ON g.id = p.game_id WHERE p.status = 'completed'").fetchone()[0]
        # Completed games from before playthroughs that never got one still count once.
        legacy_done = sum(1 for r in games if r["list"] == "completed" and not r["playthrough_count"]
                          and r["completion"] != "abandoned")
        total_completions += legacy_done
        games_completed = sum(1 for r in games if r["completion_count"]) + legacy_done
        return jsonify({
            "counts": counts,
            "total_games": len(games),
            "games_completed": games_completed,         # distinct games finished at least once, whatever list they are in now
            "total_completions": total_completions,     # every finished playthrough, replays included
            "money": {
                "spent_owned": spent,
                "owned_games_with_price": len(priced),
                "owned_games": len(owned),
                "average_paid": round(spent / len(priced), 2) if priced else None,
                "savings_vs_base": round(sum(r["base_price"] - r["price_paid"] for r in compared), 2) if compared else None,
                "savings_games_compared": len(compared),
                "preorders_committed": round(sum(r["price_paid"] for r in pre), 2),
                "preorders_with_price": len(pre),
            },
            "playtime": {"total_minutes": total_minutes, "last_30_days_minutes": last30, "monthly": monthly},
            "backlog": {"backlog": remaining([r for r in games if r["list"] == "backlog"]),
                        "playing": remaining([r for r in games if r["list"] == "playing"])},
            "top_platforms": top("platforms", "platform"),
            "top_genres": top("genres"),
            "most_played": most_played,
            **ctx["extra_stats"](games),
        })

    ctx = {"cfg": cfg, "get_db": get_db, "ApiError": ApiError, "game_json": game_json, "load_game": load_game,
           "update_game": update_game, "time_to_beat": time_to_beat, "loads": loads, "GAME_SQL": GAME_SQL,
           "covers_dir": covers_dir, "db_path": db_path}
    extras.register(app, ctx)
    return app
