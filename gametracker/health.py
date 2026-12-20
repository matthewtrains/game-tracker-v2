"""Source health: how the outside lookups (RAWG, Steam, HowLongToBeat, Metacritic, GitHub) have been going.

Every lookup helper in sources.py is wrapped with `tracked(...)`, and the
update check in version.py calls `record(...)` directly. Results go into the
source_health table. "Not found" is a successful lookup; only network errors,
HTTP errors and unreadable answers count as failures.

Recording is best effort: it never raises and never slows a lookup down by
more than one tiny SQLite write. Demo mode never records anything.
"""
import concurrent.futures
import functools
import sqlite3
import time
from datetime import datetime, timedelta

SOURCES = [
    ("rawg", "RAWG", "Game search, details and covers"),
    ("steam_search", "Steam store search", "Steam search in the Add window"),
    ("steam_price", "Steam prices", "The Get base price button"),
    ("hltb", "HowLongToBeat", "Time to beat"),
    ("metacritic", "Metacritic", "User scores"),
    ("update_check", "Update check (GitHub)", "The update notice in the footer"),
]
HINTS = {
    "rawg": "Check that RAWG_API_KEY is correct and that the server can reach api.rawg.io. Games you already added are not affected.",
    "steam_search": "The Steam store may be busy or unreachable from the server. Try again in a few minutes.",
    "steam_price": "The Steam store may be busy or unreachable from the server. Prices you already saved are kept.",
    "hltb": "Unofficial source that may have changed. Saved times are kept, and you can type them in yourself.",
    "metacritic": "Unofficial source that may have changed. Saved scores are kept, and you can type them in yourself.",
    "update_check": "GitHub could not be reached or is rate limiting. Only the update notice is affected.",
}
RECENT = timedelta(days=7)
PROBE_TITLE = "Portal 2"
_state = {"path": None}


def configure(db_path):
    """Record lookups into this database (None turns recording off)."""
    _state["path"] = db_path


def _now():
    return datetime.now().isoformat(timespec="milliseconds")


def record(source, ok, error=None):
    path = _state["path"]
    if not path:
        return
    try:
        conn = sqlite3.connect(path, timeout=5)
        try:
            conn.execute("INSERT OR IGNORE INTO source_health (source, ok_count, fail_count) VALUES (?, 0, 0)", (source,))
            if ok:
                conn.execute("UPDATE source_health SET last_ok_at=?, ok_count=ok_count+1 WHERE source=?", (_now(), source))
            else:
                conn.execute("UPDATE source_health SET last_error_at=?, last_error=?, fail_count=fail_count+1 WHERE source=?",
                             (_now(), str(error or "Unknown error")[:300], source))
            conn.commit()
        finally:
            conn.close()
    except Exception:       # a busy or missing database must never break a lookup
        pass


def tracked(source):
    """Decorator for lookup helpers. Raised SourceError (except NotFound) or a returned status 'error' is a failure."""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            try:
                result = fn(*args, **kwargs)
            except Exception as e:
                record(source, type(e).__name__ == "NotFound", str(e) or type(e).__name__)
                raise
            if isinstance(result, dict) and result.get("status") == "error":
                record(source, False, result.get("message"))
            else:
                record(source, True)
            return result
        return inner
    return wrap


def _classify(row, now):
    ok_at, err_at = row.get("last_ok_at"), row.get("last_error_at")
    if not ok_at and not err_at:
        return "unknown"
    if ok_at and (not err_at or ok_at >= err_at):
        return "ok"
    if ok_at and datetime.fromisoformat(ok_at) >= now - RECENT:
        return "degraded"
    return "down"


def status(conn, rawg_key=True, update_check=True, now=None):
    now = now or datetime.now()
    rows = {r["source"]: dict(r) for r in conn.execute("SELECT * FROM source_health")}
    out = []
    for key, label, used_for in SOURCES:
        r = rows.get(key, {})
        item = {"source": key, "label": label, "used_for": used_for,
                "last_ok_at": r.get("last_ok_at"), "last_error_at": r.get("last_error_at"),
                "last_error": r.get("last_error"), "ok_count": r.get("ok_count") or 0,
                "fail_count": r.get("fail_count") or 0}
        if (key == "rawg" and not rawg_key) or (key == "update_check" and not update_check):
            item["status"] = "off"
            item["hint"] = "Set RAWG_API_KEY to turn on RAWG search." if key == "rawg" else \
                "Turned off (UPDATE_CHECK=false, or a local build without version info)."
        else:
            item["status"] = _classify(r, now)
            item["hint"] = HINTS[key] if item["status"] in ("degraded", "down") else None
        out.append(item)
    return out


def probe(cfg):
    """One small live lookup per source, in parallel. Results are recorded by the tracked helpers."""
    from . import sources, version     # imported here: both modules import this one

    country = cfg.get("STEAM_COUNTRY") or "US"
    key = cfg.get("RAWG_API_KEY") or ""

    def run_rawg():
        return sources.rawg_search(PROBE_TITLE, key)

    def run_update():
        info = version.version_info(force=True)
        if info.get("check") == "failed":
            raise RuntimeError(info.get("error") or "Update check failed")
        return info

    jobs = {
        "rawg": run_rawg if key else None,
        "steam_search": lambda: sources.steam_search(PROBE_TITLE, country),
        "steam_price": lambda: sources.steam_base_price(PROBE_TITLE, country),
        "hltb": lambda: sources.hltb_lookup(PROBE_TITLE, timeout=15),
        "metacritic": lambda: sources.metacritic_lookup(PROBE_TITLE),
        "update_check": run_update if version.update_check_enabled() else None,
    }

    def timed(fn):
        start = time.monotonic()
        try:
            result = fn()
            if isinstance(result, dict) and result.get("status") == "error":
                return False, result.get("message"), start
            return True, None, start
        except Exception as e:
            return type(e).__name__ == "NotFound", str(e) or type(e).__name__, start

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        futures = {name: pool.submit(timed, fn) for name, fn in jobs.items() if fn}
        for name, fn in jobs.items():
            if not fn:
                results.append({"source": name, "ok": None, "skipped": True, "message": "Not configured, so not tested."})
                continue
            try:
                ok, message, start = futures[name].result(timeout=30)
                results.append({"source": name, "ok": ok, "skipped": False, "message": message,
                                "ms": int((time.monotonic() - start) * 1000)})
            except concurrent.futures.TimeoutError:
                record(name, False, "Did not answer within 30 seconds.")
                results.append({"source": name, "ok": False, "skipped": False, "message": "Did not answer within 30 seconds."})
    return results


# ----------------------------------------------------------------- demo --
def demo_status():
    """Fictional, healthy-looking statuses. Demo mode makes no live calls."""
    now = datetime.now()
    out = []
    for i, (key, label, used_for) in enumerate(SOURCES):
        out.append({"source": key, "label": label, "used_for": used_for, "status": "ok",
                    "last_ok_at": (now - timedelta(minutes=7 + i * 11)).isoformat(timespec="seconds"),
                    "last_error_at": None, "last_error": None, "ok_count": 40 - i * 5, "fail_count": 0, "hint": None})
    # One example of a recovered hiccup, so the panel shows what an old error looks like.
    out[3].update(last_error_at=(now - timedelta(days=2)).isoformat(timespec="seconds"),
                  last_error="HowLongToBeat did not answer in time.", fail_count=1)
    return out


def demo_probe():
    return [{"source": key, "ok": True, "skipped": False, "message": "Demo mode: no live lookup was made.", "ms": 0}
            for key, _l, _u in SOURCES]
