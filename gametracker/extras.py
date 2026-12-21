"""Optional password, backup/export, cover upload, calendar feed, Home Assistant endpoint, Steam import."""
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import tempfile
import time
import zipfile
from datetime import date, datetime, timedelta, timezone

from flask import Response, jsonify, request, send_file, session

from . import sources, version

OPEN_PATHS = ("/", "/api/health", "/api/auth", "/api/login", "/api/logout", "/favicon.ico", "/sw.js")
TOKEN_PATHS = ("/calendar.ics", "/api/ha")
MAX_FAILS, LOCK_SECONDS = 5, 60
COMPLETION_LABEL = {"main": "Main story", "extras": "Main + extras", "complete": "100%", "abandoned": "Abandoned"}

RESTORE_NOTE = """Game Tracker backup
===================

gametracker.db   the whole database (games, play sessions, wishlist events)
covers/          cached and uploaded cover images

To restore:
  1. Stop the Game Tracker container.
  2. Copy gametracker.db and the covers folder into the folder that is mapped to /data,
     replacing what is there.
  3. Start the container again. Older backups are upgraded automatically.
"""


def load_secret(root):
    """A random key kept next to the database. Signs login cookies and derives the feed token."""
    path = os.path.join(root, ".secret_key")
    try:
        with open(path, encoding="ascii") as f:
            key = f.read().strip()
        if len(key) >= 32:
            return key
    except OSError:
        pass
    key = secrets.token_hex(32)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(key)
    except OSError:
        pass    # read-only data folder: logins simply reset when the container restarts
    return key


def setup_auth(app, cfg, root):
    """Password protection. Does nothing unless APP_PASSWORD is set."""
    password = cfg.get("APP_PASSWORD") or ""
    secret = load_secret(root)
    app.secret_key = secret
    app.config.update(SESSION_COOKIE_NAME="gt_session", SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      PERMANENT_SESSION_LIFETIME=timedelta(days=30))
    mark = hmac.new(secret.encode(), ("pw:" + password).encode(), hashlib.sha256).hexdigest()
    token = hmac.new(secret.encode(), b"feed-token", hashlib.sha256).hexdigest()[:32]
    fails = {}      # ip -> [failed attempts, locked until]

    def signed_in():
        return not password or hmac.compare_digest(str(session.get("auth") or ""), mark)

    def token_ok():
        given = request.args.get("token") or ""
        header = request.headers.get("Authorization") or ""
        if header.lower().startswith("bearer "):
            given = header[7:].strip()
        return bool(given) and hmac.compare_digest(given.encode(), token.encode())

    @app.before_request
    def _require_login():
        if not password or request.path in OPEN_PATHS or request.path.startswith("/static/"):
            return None
        if signed_in() or (request.path in TOKEN_PATHS and token_ok()):
            return None
        return jsonify({"error": "Sign in to continue.", "code": "auth"}), 401

    @app.get("/api/auth")
    def auth_state():
        return jsonify({"required": bool(password), "signed_in": signed_in()})

    @app.post("/api/login")
    def login():
        if not password:
            return jsonify({"signed_in": True})
        ip = request.remote_addr or "?"
        count, until = fails.get(ip, (0, 0))
        if until > time.time():
            return jsonify({"error": f"Too many wrong passwords. Try again in {int(until - time.time()) + 1} seconds.",
                            "code": "locked"}), 429
        data = request.get_json(silent=True) or {}
        given = str(data.get("password") or "")
        if hmac.compare_digest(given.encode(), password.encode()):
            fails.pop(ip, None)
            session.clear()
            session.permanent = True
            session["auth"] = mark
            return jsonify({"signed_in": True})
        count += 1
        fails[ip] = (0, time.time() + LOCK_SECONDS) if count >= MAX_FAILS else (count, 0)
        return jsonify({"error": "Wrong password.", "code": "bad_password"}), 401

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify({"signed_in": False})

    return {"required": bool(password), "token": token if password else None}


def _ics_escape(text):
    return (str(text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\n", "\\n").replace("\r", ""))


def _ics_fold(line):
    """Fold a content line at 75 bytes, as calendars expect, without splitting a character."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 74:
            out.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    out.append(cur)
    return "\r\n".join(out)


def _csv_safe(v):
    """Stop spreadsheet programs from running a cell that starts like a formula."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def register(app, ctx):
    """Routes that sit on top of the core app. `ctx` carries the helpers defined in create_app."""
    cfg, get_db, ApiError = ctx["cfg"], ctx["get_db"], ctx["ApiError"]
    game_json, load_game, update_game = ctx["game_json"], ctx["load_game"], ctx["update_game"]
    time_to_beat, loads, GAME_SQL = ctx["time_to_beat"], ctx["loads"], ctx["GAME_SQL"]
    covers_dir, db_path = ctx["covers_dir"], ctx["db_path"]

    def all_games():
        return get_db().execute(GAME_SQL + " ORDER BY title COLLATE NOCASE").fetchall()

    def upcoming(rows, today, back_days=0):
        """Unreleased (or just released) pre-orders and wishlist games that have a date, soonest first."""
        out = []
        for r in rows:
            if r["list"] not in ("preorder", "wishlist") or not r["release_date"]:
                continue
            try:
                d = date.fromisoformat(r["release_date"])
            except ValueError:
                continue
            if (d - today).days >= -back_days:
                out.append((d, r))
        return sorted(out, key=lambda t: (t[0], t[1]["title"].lower()))

    # ----------------------------------------------------- backup / export --
    def export_rows():
        conn = get_db()
        events = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM events")}
        out = []
        for r in all_games():
            t = time_to_beat(r)
            out.append({
                "id": r["id"], "title": r["title"], "list": r["list"], "priority": bool(r["priority"]),
                "platform": r["platform"], "edition": r["edition"], "release_date": r["release_date"],
                "price_paid": r["price_paid"], "base_price": r["base_price"],
                "metacritic_user_score": r["user_score"], "metacritic_critic_score": r["metacritic"],
                "my_rating": r["my_rating"], "completion": r["completion"],
                "played_hours": round(r["played_minutes"] / 60.0, 2),
                "main_hours": t["main"], "main_extras_hours": t["extra"], "completionist_hours": t["complete"],
                "genres": loads(r["genres"]), "platforms": loads(r["platforms"]),
                "event": events.get(r["event_id"]), "added": r["created_at"], "completed_at": r["completed_at"],
                "notes": r["notes"], "my_review": r["my_review"], "description": r["description"],
                "purchase_date": r["purchase_date"], "store": r["store"], "format": r["format"],
            })
        return out

    def stamp_name(prefix, ext):
        return f"{prefix}-{datetime.now().strftime('%Y%m%d-%H%M')}.{ext}"

    @app.get("/api/export.json")
    def export_json():
        conn = get_db()
        sessions, runs = {}, {}
        for s in conn.execute("SELECT * FROM sessions ORDER BY date, id"):
            sessions.setdefault(s["game_id"], []).append({"date": s["date"], "minutes": s["minutes"], "note": s["note"],
                                                          "playthrough_id": s["playthrough_id"]})
        for p in conn.execute("SELECT * FROM playthroughs ORDER BY game_id, number"):
            runs.setdefault(p["game_id"], []).append({k: p[k] for k in ("id", "number", "label", "started_on",
                                                                        "finished_on", "status", "completion",
                                                                        "rating", "review")})
        games = export_rows()
        for g in games:
            g["sessions"] = sessions.get(g["id"], [])
            g["playthroughs"] = runs.get(g["id"], [])
        payload = {"exported_at": datetime.now().isoformat(timespec="seconds"), "app": "game-tracker",
                   "version": (version.local_changelog() or [{}])[0].get("version"), "games": games,
                   "events": [{k: e[k] for k in ("id", "name", "date", "notes")} for e in conn.execute("SELECT * FROM events")]}
        resp = Response(json.dumps(payload, indent=2, ensure_ascii=False), mimetype="application/json")
        resp.headers["Content-Disposition"] = f'attachment; filename="{stamp_name("game-tracker", "json")}"'
        return resp

    @app.get("/api/export.csv")
    def export_csv():
        rows = export_rows()
        cols = [c for c in (rows[0].keys() if rows else export_columns())]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(cols)
        for r in rows:
            w.writerow([_csv_safe(", ".join(v) if isinstance(v, list) else ("" if v is None else v)) for v in
                        (r[c] for c in cols)])
        resp = Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8")   # BOM so Excel reads UTF-8
        resp.headers["Content-Disposition"] = f'attachment; filename="{stamp_name("game-tracker", "csv")}"'
        return resp

    def export_columns():
        return ["id", "title", "list", "priority", "platform", "edition", "release_date", "price_paid", "base_price",
                "metacritic_user_score", "metacritic_critic_score", "my_rating", "completion", "played_hours",
                "main_hours", "main_extras_hours", "completionist_hours", "genres", "platforms", "event", "added",
                "completed_at", "notes", "my_review", "description", "purchase_date", "store", "format"]

    @app.get("/api/backup")
    def backup():
        """A zip with a consistent copy of the database and every cover image."""
        tmpdir = tempfile.mkdtemp(prefix="gt-backup-")
        snap = os.path.join(tmpdir, "gametracker.db")
        out = tempfile.TemporaryFile()
        try:
            src = sqlite3.connect(db_path, timeout=20)
            dst = sqlite3.connect(snap)
            try:
                src.backup(dst)      # safe while the app is being used
            finally:
                dst.close()
                src.close()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(snap, "gametracker.db")
                z.writestr("README.txt", RESTORE_NOTE)
                for name in sorted(os.listdir(covers_dir)):
                    full = os.path.join(covers_dir, name)
                    if os.path.isfile(full) and not name.endswith(".part"):
                        z.write(full, f"covers/{name}", compress_type=zipfile.ZIP_STORED)
        except Exception:
            out.close()
            raise
        finally:
            try:
                os.remove(snap)
                os.rmdir(tmpdir)
            except OSError:
                pass
        out.seek(0)
        return send_file(out, mimetype="application/zip", as_attachment=True,
                         download_name=stamp_name("game-tracker-backup", "zip"), max_age=0)

    # ------------------------------------------------------- cover upload --
    def drop_cover_file(name):
        if name and not get_db().execute("SELECT 1 FROM games WHERE cover=?", (name,)).fetchone():
            try:
                os.remove(os.path.join(covers_dir, os.path.basename(name)))
            except OSError:
                pass
    ctx["drop_cover_file"] = drop_cover_file

    @app.post("/api/games/<int:game_id>/cover")
    def cover_set(game_id):
        row = load_game(game_id)
        upload = request.files.get("file")
        if upload is not None:
            data = upload.read(sources.MAX_COVER_BYTES + 1)
            if len(data) > sources.MAX_COVER_BYTES:
                raise ApiError("That image is larger than 12 MB.", 413)
            ext = sources.sniff_image(data)
            if not ext:
                raise ApiError("Choose a JPEG, PNG, GIF or WebP image.")
        else:
            url = str((request.get_json(silent=True) or {}).get("url") or "").strip()
            if not url:
                raise ApiError("Choose an image file or paste an image address.")
            try:
                data, ext = sources.fetch_image(url)
            except sources.SourceError as e:
                raise ApiError(str(e), 400, "cover_error")
        name = sources.save_cover(data, ext, covers_dir, f"custom-{game_id}-{secrets.token_hex(4)}")
        update_game(game_id, {"cover": name})
        drop_cover_file(row["cover"])
        return jsonify({"game": game_json(load_game(game_id))})

    @app.delete("/api/games/<int:game_id>/cover")
    def cover_remove(game_id):
        row = load_game(game_id)
        update_game(game_id, {"cover": None})
        drop_cover_file(row["cover"])
        return jsonify({"game": game_json(load_game(game_id))})

    # ------------------------------------------------------- Steam import --
    @app.get("/api/import/steam")
    def steam_import_preview():
        if not cfg.get("STEAM_API_KEY"):
            raise ApiError("Steam import is off because no STEAM_API_KEY is set.", 503, "no_key")
        try:
            games = sources.steam_library(request.args.get("profile") or "", cfg["STEAM_API_KEY"])
        except sources.SourceError as e:
            raise ApiError(str(e), 502, "steam_error")
        have_ids = {r["steam_appid"] for r in all_games() if r["steam_appid"]}
        have_titles = {sources._norm(r["title"]) for r in all_games()}
        for g in games:
            g["already"] = g["appid"] in have_ids or sources._norm(g["title"]) in have_titles
        return jsonify({"games": games})

    # ------------------------------------------------------ calendar feed --
    @app.get("/calendar.ics")
    def calendar():
        today = date.today()
        now_utc = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//game-tracker//releases//EN", "CALSCALE:GREGORIAN",
                 "METHOD:PUBLISH", "X-WR-CALNAME:Game releases", "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
                 "X-PUBLISHED-TTL:PT6H"]

        def event(uid, day, summary, description, alarm=None):
            lines.extend(["BEGIN:VEVENT", f"UID:{uid}@game-tracker", f"DTSTAMP:{now_utc}",
                          f"DTSTART;VALUE=DATE:{day.strftime('%Y%m%d')}",
                          f"DTEND;VALUE=DATE:{(day + timedelta(days=1)).strftime('%Y%m%d')}",
                          f"SUMMARY:{_ics_escape(summary)}", "TRANSP:TRANSPARENT"])
            if description:
                lines.append(f"DESCRIPTION:{_ics_escape(description)}")
            if alarm:
                lines.extend(["BEGIN:VALARM", "ACTION:DISPLAY", f"DESCRIPTION:{_ics_escape(alarm)}",
                              "TRIGGER:-PT12H", "END:VALARM"])    # noon the day before
            lines.append("END:VEVENT")

        for day, r in upcoming(all_games(), today, back_days=60):
            pre = r["list"] == "preorder"
            bits = [b for b in (r["platform"], r["edition"]) if b]
            summary = f"{r['title']} releases" + (f" ({', '.join(bits)})" if bits else "")
            desc = ("Pre-ordered" if pre else "On your wishlist")
            if r["price_paid"] is not None and pre:
                desc += f" for {cfg['CURRENCY_SYMBOL']}{r['price_paid']:.2f}"
            if r["notes"]:
                desc += "\n" + r["notes"][:500]
            event(f"game-{r['id']}", day, summary, desc, alarm=f"{r['title']} releases tomorrow" if pre else None)
        for e in get_db().execute("SELECT * FROM events WHERE date IS NOT NULL"):
            try:
                day = date.fromisoformat(e["date"])
            except (ValueError, TypeError):
                continue
            if (day - today).days >= -60:
                event(f"event-{e['id']}", day, e["name"], (e["notes"] or "")[:500])
        lines.append("END:VCALENDAR")
        resp = Response("\r\n".join(_ics_fold(line) for line in lines) + "\r\n", mimetype="text/calendar; charset=utf-8")
        resp.headers["Content-Disposition"] = 'inline; filename="game-releases.ics"'
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------------------------------------------------- Home Assistant --
    @app.get("/api/ha")
    def home_assistant():
        conn = get_db()
        rows = all_games()
        today = date.today()

        def minutes_since(days):
            since = (today - timedelta(days=days - 1)).isoformat()
            return conn.execute("SELECT COALESCE(SUM(minutes),0) FROM sessions WHERE date >= ? AND date <= ?",
                                (since, today.isoformat())).fetchone()[0]

        soon = [{"title": r["title"], "date": d.isoformat(), "days_until": (d - today).days, "list": r["list"],
                 "platform": r["platform"], "edition": r["edition"]} for d, r in upcoming(rows, today)]
        last = conn.execute("SELECT s.date, s.minutes, g.title FROM sessions s JOIN games g ON g.id = s.game_id "
                            "WHERE s.date IS NOT NULL ORDER BY s.date DESC, s.id DESC LIMIT 1").fetchone()
        playing = sorted((r for r in rows if r["list"] == "playing"), key=lambda r: (-r["priority"], r["title"].lower()))
        left = 0.0
        for r in rows:
            main = time_to_beat(r)["main"]
            if r["list"] == "backlog" and main:
                left += max(main - r["current_minutes"] / 60.0, 0)
        counts = {name: sum(1 for r in rows if r["list"] == name) for name in ("playing", "backlog", "preorder",
                                                                             "wishlist", "completed")}
        week, month = minutes_since(7), minutes_since(30)
        return jsonify({
            "next_release": soon[0] if soon else None,
            "next_release_title": soon[0]["title"] if soon else None,
            "next_release_days": soon[0]["days_until"] if soon else None,
            "upcoming": soon[:5],
            "now_playing": [r["title"] for r in playing],
            "current_game": (last["title"] if last else None) or (playing[0]["title"] if playing else None),
            "last_played": {"title": last["title"], "date": last["date"], "minutes": last["minutes"]} if last else None,
            "hours_last_7_days": round(week / 60.0, 1),
            "hours_last_30_days": round(month / 60.0, 1),
            "hours_total": round(conn.execute("SELECT COALESCE(SUM(minutes),0) FROM sessions").fetchone()[0] / 60.0, 1),
            "counts": counts,
            "backlog_hours_left": round(left, 1),
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        })

    # --------------------------------------------------------- what's new --
    @app.get("/api/changelog")
    def changelog():
        return jsonify(version.changelog())

    # -------------------------------------------------- stats: the extras --
    def extra_stats(rows):
        conn = get_db()
        years = {}

        def bucket(y):
            return years.setdefault(y, {"year": y, "completed": 0, "abandoned": 0, "minutes": 0, "sessions": 0,
                                        "added": 0, "spent": 0.0, "finished": [], "top_games": []})

        def year_of(value):
            y = str(value or "")[:4]
            return int(y) if y.isdigit() and 1970 <= int(y) <= 2200 else None

        for r in rows:
            y = year_of(r["created_at"])
            if y:
                b = bucket(y)
                b["added"] += 1
                if r["list"] in ("playing", "backlog", "completed") and r["price_paid"] is not None:
                    b["spent"] += r["price_paid"]
            y = year_of(r["completed_at"])
            if y and r["list"] == "completed" and not r["playthrough_count"]:     # from before playthroughs
                b = bucket(y)
                if r["completion"] == "abandoned":
                    b["abandoned"] += 1
                else:
                    b["completed"] += 1
                    b["finished"].append({"title": r["title"], "my_rating": r["my_rating"], "date": r["completed_at"][:10]})
        # Every finished playthrough counts in the year it ended, so a replay adds a second finish.
        for p in conn.execute("SELECT p.status, p.finished_on, p.rating, p.number, g.title FROM playthroughs p "
                              "JOIN games g ON g.id = p.game_id WHERE p.status IN ('completed', 'abandoned')"):
            y = year_of(p["finished_on"])
            if not y:
                continue
            b = bucket(y)
            if p["status"] == "abandoned":
                b["abandoned"] += 1
            else:
                b["completed"] += 1
                b["finished"].append({"title": p["title"], "my_rating": p["rating"], "date": p["finished_on"][:10],
                                      "playthrough": p["number"]})
        per_game = {}
        for s in conn.execute("SELECT s.game_id, s.minutes, substr(s.date,1,4) AS y, g.title FROM sessions s "
                              "LEFT JOIN games g ON g.id = s.game_id WHERE s.date IS NOT NULL"):
            y = year_of(s["y"])
            if not y:
                continue
            b = bucket(y)
            b["minutes"] += s["minutes"]
            b["sessions"] += 1
            key = (y, s["game_id"])
            per_game.setdefault(key, [s["title"] or "Deleted game", 0])[1] += s["minutes"]
        for (y, _gid), (title, minutes) in per_game.items():
            years[y]["top_games"].append({"title": title, "minutes": minutes})
        out_years = []
        for y in sorted(years, reverse=True):
            b = years[y]
            b["spent"] = round(b["spent"], 2)
            b["top_games"] = sorted(b["top_games"], key=lambda t: -t["minutes"])[:5]
            b["finished"] = sorted(b["finished"], key=lambda t: t["date"])
            out_years.append(b)

        done = [r for r in rows if r["list"] == "completed"]
        completion = [{"key": k, "name": COMPLETION_LABEL[k], "count": sum(1 for r in done if r["completion"] == k)}
                      for k in COMPLETION_LABEL]
        completion.append({"key": None, "name": "Not set", "count": sum(1 for r in done if not r["completion"])})

        rated = [r for r in rows if r["my_rating"] is not None]
        both = [r for r in rated if r["user_score"] is not None]
        ratings = {
            "rated": len(rated),
            "average_mine": round(sum(r["my_rating"] for r in rated) / len(rated), 1) if rated else None,
            "compared": len(both),
            "average_mine_compared": round(sum(r["my_rating"] for r in both) / len(both), 1) if both else None,
            "average_users_compared": round(sum(r["user_score"] for r in both) / len(both), 1) if both else None,
            "rows": [{"id": r["id"], "title": r["title"], "mine": r["my_rating"], "users": r["user_score"],
                      "diff": round(r["my_rating"] - r["user_score"], 1) if r["user_score"] is not None else None}
                     for r in sorted(rated, key=lambda r: (-r["my_rating"], r["title"].lower()))[:25]],
        }
        return {"years": out_years, "completion": completion, "ratings": ratings}
    ctx["extra_stats"] = extra_stats
