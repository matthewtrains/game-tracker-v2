"""Build info baked into the image, plus an hourly 'is there a newer image?' check."""
import os
import threading
import time

import requests

from . import health

CACHE_SECONDS = 3600
WORKFLOW_FILE = "publish.yml"
_lock = threading.Lock()
_cache = {"at": 0.0, "data": None}


def build_info():
    commit = (os.environ.get("APP_COMMIT") or "").strip() or "dev"
    return {
        "commit": commit,
        "short": commit[:7] if commit != "dev" else "dev",
        "build_date": (os.environ.get("APP_BUILD_DATE") or "").strip() or None,
        "repo": (os.environ.get("GITHUB_REPO") or "").strip() or None,
    }


def _latest_published(repo):
    """Commit of the newest image published from main.

    Uses the last *successful* run of the publish workflow, so a commit whose
    image is still building (or failed to build) is not reported as an update.
    """
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "game-tracker"}
    r = requests.get(f"https://api.github.com/repos/{repo}/actions/workflows/{WORKFLOW_FILE}/runs",
                     params={"branch": "main", "status": "success", "per_page": 1},
                     headers=headers, timeout=10)
    if r.status_code == 200:
        runs = r.json().get("workflow_runs") or []
        if runs:
            return {"commit": runs[0].get("head_sha"), "date": runs[0].get("updated_at")}
        return None
    raise RuntimeError(f"GitHub API returned HTTP {r.status_code}")


def update_check_enabled():
    return os.environ.get("UPDATE_CHECK", "true").strip().lower() not in ("0", "false", "no", "off") \
        and bool(build_info()["repo"]) and build_info()["commit"] != "dev"


def version_info(force=False):
    info = build_info()
    notes = local_changelog()
    info["version"] = notes[0]["version"] if notes else None
    info.update(update_available=False, latest_commit=None, latest_date=None, check="skipped")
    enabled = update_check_enabled()
    if not enabled or not info["repo"] or info["commit"] == "dev":
        return info
    with _lock:
        fresh = _cache["data"] is not None and time.time() - _cache["at"] < CACHE_SECONDS
        if force or not fresh:
            try:
                latest = _latest_published(info["repo"])
                _cache["data"] = {"ok": True, "latest": latest}
                health.record("update_check", True)
            except Exception as e:  # offline, rate limited, repo renamed...
                _cache["data"] = {"ok": False, "error": str(e)[:200]}
                health.record("update_check", False, str(e))
            _cache["at"] = time.time()
        cached = dict(_cache["data"])
        checked_at = _cache["at"]
    info["checked_at"] = int(checked_at)
    if not cached["ok"]:
        info.update(check="failed", error=cached["error"])
        return info
    info["check"] = "ok"
    latest = cached["latest"]
    if latest and latest.get("commit"):
        info["latest_commit"] = latest["commit"]
        info["latest_date"] = latest.get("date")
        info["update_available"] = latest["commit"] != info["commit"]
    return info


# ------------------------------------------------------------ changelog ----
CHANGELOG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "CHANGELOG.md")
_notes_cache = {"at": 0.0, "entries": None}


def parse_changelog(text):
    """Entries from a changelog whose sections look like '## 1.3.0 - 2026-12-19' followed by '- ' bullets."""
    entries, cur = [], None
    for line in (text or "").splitlines():
        line = line.rstrip()
        if line.startswith("## "):
            head = line[3:].strip()
            ver, _, rest = head.partition(" ")
            cur = {"version": ver, "date": rest.strip(" -\u2013\u2014\u00b7()") or None, "items": []}
            entries.append(cur)
        elif cur is not None and line.lstrip().startswith(("- ", "* ")):
            cur["items"].append(line.lstrip()[2:].strip())
        elif cur is not None and line.startswith("  ") and line.strip() and cur["items"]:
            cur["items"][-1] += " " + line.strip()
    return [e for e in entries if e["items"]][:40]


def local_changelog():
    try:
        with open(CHANGELOG_PATH, encoding="utf-8") as f:
            return parse_changelog(f.read())
    except OSError:
        return []


def changelog():
    """What this build contains, plus what a newer published image adds (when there is one)."""
    current = local_changelog()
    out = {"version": current[0]["version"] if current else None, "current": current, "newer": []}
    info = version_info()
    out["update_available"] = info["update_available"]
    if not info["update_available"] or not info.get("repo"):
        return out
    with _lock:
        if _notes_cache["entries"] is None or time.time() - _notes_cache["at"] >= CACHE_SECONDS:
            try:
                r = requests.get(f"https://raw.githubusercontent.com/{info['repo']}/main/CHANGELOG.md",
                                 headers={"User-Agent": "game-tracker"}, timeout=10)
                _notes_cache["entries"] = parse_changelog(r.text) if r.status_code == 200 else []
            except Exception:
                _notes_cache["entries"] = []
            _notes_cache["at"] = time.time()
        remote = list(_notes_cache["entries"])
    have = {e["version"] for e in current}
    out["newer"] = [e for e in remote if e["version"] not in have]
    return out
