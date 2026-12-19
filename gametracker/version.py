"""Build info baked into the image, plus an hourly 'is there a newer image?' check."""
import os
import threading
import time

import requests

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


def version_info(force=False):
    info = build_info()
    info.update(update_available=False, latest_commit=None, latest_date=None, check="skipped")
    enabled = os.environ.get("UPDATE_CHECK", "true").strip().lower() not in ("0", "false", "no", "off")
    if not enabled or not info["repo"] or info["commit"] == "dev":
        return info
    with _lock:
        fresh = _cache["data"] is not None and time.time() - _cache["at"] < CACHE_SECONDS
        if force or not fresh:
            try:
                latest = _latest_published(info["repo"])
                _cache["data"] = {"ok": True, "latest": latest}
            except Exception as e:  # offline, rate limited, repo renamed...
                _cache["data"] = {"ok": False, "error": str(e)[:200]}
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
