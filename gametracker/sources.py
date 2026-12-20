"""Outside data sources: RAWG (metadata), HowLongToBeat (time to beat), Steam (base price),
Metacritic (user score).

Every function here is defensive: network trouble or an unexpected response
turns into a SourceError (or a "not found" result), never an unhandled crash.
"""
import html
from datetime import datetime
import concurrent.futures
import difflib
import ipaddress
import os
import re
import socket
from urllib.parse import urlparse

import requests

from . import health

UA = {"User-Agent": "game-tracker (self-hosted; +https://github.com/matthewtrains/game-tracker-v2)"}
RAWG_BASE = "https://api.rawg.io/api"
MAX_COVER_BYTES = 12 * 1024 * 1024


class SourceError(Exception):
    pass


class NotFound(SourceError):
    """The source answered fine but has no such game. Counts as a healthy lookup."""


# ----------------------------------------------------------------- RAWG ----
def _rawg_get(path, key, **params):
    params["key"] = key
    try:
        r = requests.get(f"{RAWG_BASE}{path}", params=params, headers=UA, timeout=12)
    except requests.RequestException as e:
        raise SourceError(f"Could not reach RAWG ({e.__class__.__name__}).")
    if r.status_code in (401, 403):
        raise SourceError("RAWG rejected the API key. Check RAWG_API_KEY.")
    if r.status_code == 404:
        raise NotFound("RAWG has no game with that id.")
    if r.status_code != 200:
        raise SourceError(f"RAWG returned HTTP {r.status_code}.")
    try:
        return r.json()
    except ValueError:
        raise SourceError("RAWG returned an unreadable response.")


def _names(items, key):
    out = []
    for it in items or []:
        obj = (it or {}).get(key) if key else it
        name = (obj or {}).get("name")
        if name and name not in out:
            out.append(name)
    return out


def _rawg_summary(g):
    return {
        "rawg_id": g.get("id"),
        "rawg_slug": g.get("slug"),
        "title": g.get("name") or "",
        "release_date": g.get("released"),
        "cover_url": g.get("background_image"),
        "platforms": _names(g.get("platforms"), "platform"),
        "genres": _names(g.get("genres"), None),
        "metacritic": g.get("metacritic"),
        "rawg_playtime": g.get("playtime") or None,
    }


@health.tracked("rawg")
def rawg_search(query, key):
    data = _rawg_get("/games", key, search=query, page_size=12)
    return [_rawg_summary(g) for g in data.get("results") or []]


@health.tracked("rawg")
def rawg_details(rawg_id, key):
    g = _rawg_get(f"/games/{int(rawg_id)}", key)
    out = _rawg_summary(g)
    desc = g.get("description_raw")
    if not desc and g.get("description"):
        desc = re.sub(r"<[^>]+>", "", g["description"].replace("<br />", "\n").replace("</p>", "\n\n"))
    out["description"] = (desc or "").strip() or None
    return out


def _is_rawg_media(url):
    try:
        p = urlparse(url)
    except ValueError:
        return False
    host = (p.hostname or "").lower()
    return p.scheme == "https" and (host == "rawg.io" or host.endswith(".rawg.io"))


def cache_cover(url, covers_dir, stem):
    """Download a RAWG cover into covers_dir. Returns the file name or None.

    Only https://*.rawg.io URLs are fetched, so this can't be pointed at
    anything on the local network.
    """
    if not url or not _is_rawg_media(url):
        return None
    candidates = []
    if "/media/" in url and "/media/resize/" not in url and "/media/crop/" not in url:
        candidates.append(url.replace("/media/", "/media/resize/1280/-/", 1))  # smaller rendition
    candidates.append(url)
    exts = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
    for u in candidates:
        try:
            r = requests.get(u, headers=UA, timeout=20, stream=True)
            ctype = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if r.status_code != 200 or ctype not in exts:
                continue
            data = b""
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > MAX_COVER_BYTES:
                    data = None
                    break
            if not data:
                continue
            os.makedirs(covers_dir, exist_ok=True)
            name = f"{stem}{exts[ctype]}"
            tmp = os.path.join(covers_dir, name + ".part")
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, os.path.join(covers_dir, name))
            return name
        except (requests.RequestException, OSError):
            continue
    return None


# ------------------------------------------------------- HowLongToBeat ----
def _hltb_search(title):
    from howlongtobeatpy import HowLongToBeat  # imported lazily: optional at runtime
    return HowLongToBeat().search(title)


@health.tracked("hltb")
def hltb_lookup(title, timeout=25):
    """Returns {"status": "ok"|"not_found"|"error", ...}. Never raises."""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        results = pool.submit(_hltb_search, title).result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        return {"status": "error", "message": "HowLongToBeat did not answer in time."}
    except Exception as e:  # the library scrapes a website; anything can break
        return {"status": "error", "message": f"HowLongToBeat lookup failed ({e.__class__.__name__})."}
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if not results:
        return {"status": "not_found", "message": "No match on HowLongToBeat."}
    try:
        best = max(results, key=lambda r: getattr(r, "similarity", 0) or 0)

        def hours(v):
            try:
                v = float(v)
            except (TypeError, ValueError):
                return None
            return round(v, 1) if v > 0 else None

        out = {
            "status": "ok",
            "hltb_id": getattr(best, "game_id", None),
            "hltb_name": getattr(best, "game_name", None),
            "main": hours(getattr(best, "main_story", None)),
            "extra": hours(getattr(best, "main_extra", None)),
            "complete": hours(getattr(best, "completionist", None)),
        }
    except Exception as e:
        return {"status": "error", "message": f"Unexpected HowLongToBeat data ({e.__class__.__name__})."}
    if not (out["main"] or out["extra"] or out["complete"]):
        return {"status": "not_found", "message": "HowLongToBeat has no times for this game yet."}
    return out


# ---------------------------------------------------------------- Steam ----
_EDITION_WORDS = ("deluxe", "ultimate", "gold", "premium", "collector", "bundle", "soundtrack",
                  "season pass", "upgrade", "dlc", "pack", "expansion", "demo", "artbook", "complete")


def _norm(s):
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[™®©]", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _steam_score(query, name):
    q, n = _norm(query), _norm(name)
    if not q or not n:
        return 0.0
    score = 1.0 if q == n else difflib.SequenceMatcher(None, q, n).ratio() * 0.95
    for w in _EDITION_WORDS:
        if w in n and w not in q:      # prefer the plain base game
            score -= 0.25
            break
    return score


@health.tracked("steam_price")
def steam_base_price(title, country="US"):
    """Look up the regular (non-sale) list price of the base game on Steam.

    Returns a dict with found=True/False. Raises SourceError on network trouble.
    """
    country = (country or "US").upper()
    try:
        r = requests.get("https://store.steampowered.com/api/storesearch/",
                         params={"term": title, "l": "english", "cc": country}, headers=UA, timeout=12)
        r.raise_for_status()
        items = (r.json() or {}).get("items") or []
    except (requests.RequestException, ValueError) as e:
        raise SourceError(f"Could not reach the Steam store ({e.__class__.__name__}).")

    ranked = sorted(((_steam_score(title, it.get("name")), it) for it in items if it.get("type") == "app"),
                    key=lambda t: t[0], reverse=True)
    if not ranked or ranked[0][0] < 0.6:
        return {"found": False,
                "message": "No matching game on Steam. This lookup only works for games sold on Steam (PC)."}
    item = ranked[0][1]
    appid = item.get("id")
    out = {"found": True, "appid": appid, "name": item.get("name"),
           "url": f"https://store.steampowered.com/app/{appid}/", "country": country}

    price = item.get("price") or {}
    initial, final, currency, is_free = price.get("initial"), price.get("final"), price.get("currency"), False
    try:  # appdetails is the authoritative source for the list price
        d = requests.get("https://store.steampowered.com/api/appdetails",
                         params={"appids": appid, "cc": country, "filters": "basic,price_overview"},
                         headers=UA, timeout=12).json()
        data = (d.get(str(appid)) or {}).get("data") or {}
        if isinstance(data, dict):
            is_free = bool(data.get("is_free"))
            po = data.get("price_overview") or {}
            if po.get("initial") is not None:
                initial, final, currency = po["initial"], po.get("final"), po.get("currency")
    except (requests.RequestException, ValueError, AttributeError):
        pass  # fall back to the search result's price

    if is_free and not initial:
        out.update(price=0.0, currency=currency or "USD", free=True)
        return out
    if initial is None:
        out.update(found=False, message=f"“{item.get('name')}” is on Steam but has no price yet "
                                        "(unreleased, delisted, or not sold in this region).")
        return out
    out.update(price=round(initial / 100, 2), currency=currency or "USD")
    if final is not None and final < initial:
        out["sale_price"] = round(final / 100, 2)
    return out


@health.tracked("steam_search")
def steam_search(query, country="US"):
    """Search the Steam store by name. Needs no key. Returns the same shape as rawg_search."""
    try:
        r = requests.get("https://store.steampowered.com/api/storesearch/",
                         params={"term": query, "l": "english", "cc": (country or "US").upper()}, headers=UA, timeout=12)
        r.raise_for_status()
        items = (r.json() or {}).get("items") or []
    except (requests.RequestException, ValueError) as e:
        raise SourceError(f"Could not reach the Steam store ({e.__class__.__name__}).")
    out = []
    for it in items:
        if it.get("type") != "app" or not it.get("id") or not it.get("name"):
            continue
        p = it.get("platforms") or {}
        score = it.get("metascore")
        out.append({"steam_appid": it["id"], "title": it["name"], "release_date": None,
                    "cover_url": it.get("tiny_image") or f"https://cdn.akamai.steamstatic.com/steam/apps/{int(it['id'])}/header.jpg",
                    "platforms": [n for k, n in (("windows", "PC"), ("mac", "macOS"), ("linux", "Linux")) if p.get(k)],
                    "genres": [], "metacritic": int(score) if str(score or "").isdigit() and int(score) > 0 else None})
    return out[:12]


def _steam_date(text):
    """Steam writes dates as 'Mar 5, 2024' or '5 Mar, 2024'. Anything vaguer ('Coming soon', 'Q1 2027') gives None."""
    text = (text or "").strip()
    for fmt in ("%b %d, %Y", "%d %b, %Y", "%B %d, %Y", "%d %B, %Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


@health.tracked("steam_search")
def steam_details(appid, country="US"):
    """Title, release date, genres, description and list price of one Steam app."""
    appid = int(appid)
    try:
        r = requests.get("https://store.steampowered.com/api/appdetails",
                         params={"appids": appid, "cc": (country or "US").upper(), "l": "english"}, headers=UA, timeout=15)
        r.raise_for_status()
        entry = (r.json() or {}).get(str(appid)) or {}
    except (requests.RequestException, ValueError, AttributeError) as e:
        raise SourceError(f"Could not reach the Steam store ({e.__class__.__name__}).")
    d = entry.get("data")
    if not entry.get("success") or not isinstance(d, dict) or not d.get("name"):
        raise NotFound("Steam has no store page for that game in this region.")
    p = d.get("platforms") or {}
    desc = d.get("short_description") or ""
    desc = html.unescape(re.sub(r"<[^>]+>", "", desc.replace("<br>", "\n").replace("<br />", "\n"))).strip()
    po = d.get("price_overview") or {}
    price = round(po["initial"] / 100, 2) if isinstance(po.get("initial"), (int, float)) else (0.0 if d.get("is_free") else None)
    score = (d.get("metacritic") or {}).get("score")
    return {"steam_appid": appid, "title": d["name"].strip(),
            "release_date": _steam_date((d.get("release_date") or {}).get("date")),
            "platforms": [n for k, n in (("windows", "PC"), ("mac", "macOS"), ("linux", "Linux")) if p.get(k)],
            "genres": [g.get("description") for g in (d.get("genres") or []) if isinstance(g, dict) and g.get("description")][:8],
            "metacritic": score if isinstance(score, int) else None,
            "description": desc or None, "base_price": price}


# ----------------------------------------------------------- Metacritic ----
# Metacritic has no public API. These are the endpoints its own website calls, with the
# key that website ships to every visitor. They can change without notice, so every
# failure here is reported as a status and never raised.
MC_BASE = "https://backend.metacritic.com"
MC_KEY = os.environ.get("METACRITIC_WEB_KEY") or "1MOZgmNFxvmljaQR1X9KAij9Mo4xAY3u"
MC_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0 Safari/537.36"}


def _mc_get(path, **params):
    from urllib.parse import quote
    r = requests.get(MC_BASE + quote(path), params={"apiKey": MC_KEY, **params}, headers=MC_UA, timeout=12)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


@health.tracked("metacritic")
def metacritic_lookup(title):
    """Find a game on Metacritic and return its user score (0-10).

    Returns {"status": "ok"|"not_found"|"error", ...}. Never raises.
    """
    try:
        found = _mc_get(f"/finder/metacritic/search/{title.replace('/', ' ')}/web",
                        mcoTypeId=13, offset=0, limit=10) or {}
        items = [it for it in ((found.get("data") or {}).get("items") or [])
                 if isinstance(it, dict) and it.get("type") == "game-title" and it.get("slug")]
        ranked = sorted(((_steam_score(title, it.get("title")), it) for it in items),
                        key=lambda t: t[0], reverse=True)
        if not ranked or ranked[0][0] < 0.75:
            return {"status": "not_found", "message": "No matching game on Metacritic."}
        item = ranked[0][1]
        slug = item["slug"]
        critic = (item.get("criticScoreSummary") or {}).get("score")
        stats = _mc_get(f"/reviews/metacritic/user/games/{slug}/stats/web") or {}
        summary = (stats.get("data") or {}).get("item") or {}
        score = summary.get("score")
        score = round(float(score), 1) if isinstance(score, (int, float)) and not isinstance(score, bool) and score > 0 else None
        critic = int(critic) if isinstance(critic, (int, float)) and not isinstance(critic, bool) and 0 < critic <= 100 else None
    except (requests.RequestException, ValueError, TypeError, AttributeError, KeyError) as e:
        return {"status": "error", "message": f"Metacritic lookup failed ({e.__class__.__name__})."}
    out = {"status": "ok", "slug": slug, "name": item.get("title"), "user_score": score, "critic_score": critic,
           "reviews": summary.get("reviewCount"), "url": f"https://www.metacritic.com/game/{slug}/"}
    if score is None:
        out["message"] = "Metacritic has no user score for this game yet."
    return out


# ------------------------------------------------- RAWG title matching ----
def rawg_best_match(title, key):
    """RAWG id of the search result whose name clearly matches `title`, or None."""
    ranked = sorted(((_steam_score(title, r.get("title")), r) for r in rawg_search(title, key)),
                    key=lambda t: t[0], reverse=True)
    if ranked and ranked[0][0] >= 0.85 and ranked[0][1].get("rawg_id"):
        return ranked[0][1]["rawg_id"]
    return None


# ------------------------------------------------------- cover images ----
IMAGE_EXTS = {"jpeg": ".jpg", "png": ".png", "gif": ".gif", "webp": ".webp"}


def sniff_image(data):
    """File extension for JPEG/PNG/GIF/WebP data, judged by its first bytes. None for anything else."""
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def _public_host(host):
    """True only if every address the host resolves to is a public internet address."""
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0].split("%")[0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


def fetch_image(url, max_bytes=MAX_COVER_BYTES):
    """Download an image from a public http(s) URL. Returns (bytes, extension).

    Addresses on the local network are refused, so this can't be used to reach
    other services on the server's LAN. Raises SourceError with a readable message.
    """
    for _ in range(4):  # follow a few redirects by hand, checking each hop
        try:
            p = urlparse(url)
        except ValueError:
            raise SourceError("That does not look like a web address.")
        if p.scheme not in ("http", "https") or not p.hostname:
            raise SourceError("The image address must start with http:// or https://.")
        if not _public_host(p.hostname):
            raise SourceError("That address is not on the public internet, so it was not fetched.")
        try:
            r = requests.get(url, headers=MC_UA, timeout=20, stream=True, allow_redirects=False)
        except requests.RequestException as e:
            raise SourceError(f"Could not download the image ({e.__class__.__name__}).")
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("Location"):
            url = requests.compat.urljoin(url, r.headers["Location"])
            r.close()
            continue
        if r.status_code != 200:
            raise SourceError(f"The image server answered HTTP {r.status_code}.")
        data = b""
        try:
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > max_bytes:
                    raise SourceError("That image is larger than 12 MB.")
        except requests.RequestException as e:
            raise SourceError(f"Could not download the image ({e.__class__.__name__}).")
        ext = sniff_image(data)
        if not ext:
            raise SourceError("That address did not return a JPEG, PNG, GIF or WebP image.")
        return data, ext
    raise SourceError("Too many redirects.")


def save_cover(data, ext, covers_dir, stem):
    os.makedirs(covers_dir, exist_ok=True)
    name = f"{stem}{ext}"
    tmp = os.path.join(covers_dir, name + ".part")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, os.path.join(covers_dir, name))
    return name


# -------------------------------------------------------- Steam library ----
STEAM_API = "https://api.steampowered.com"


def steam_cover(appid, covers_dir):
    """Save the Steam store header image for an app. Returns the file name or None. Never raises."""
    try:
        appid = int(appid)
        urls = [f"https://cdn.akamai.steamstatic.com/steam/apps/{appid}/header.jpg"]
        for i in range(2):
            if i == 1:  # newer games use hashed image paths; ask the store where the header lives
                d = requests.get("https://store.steampowered.com/api/appdetails",
                                 params={"appids": appid, "filters": "basic"}, headers=UA, timeout=12).json()
                img = ((d.get(str(appid)) or {}).get("data") or {}).get("header_image")
                host = (urlparse(img).hostname or "").lower() if img else ""
                if not img or not (host.endswith(".steamstatic.com") or host.endswith(".akamaihd.net")):
                    return None
                urls.append(img)
            r = requests.get(urls[i], headers=UA, timeout=15)
            ext = sniff_image(r.content) if r.status_code == 200 and len(r.content) <= MAX_COVER_BYTES else None
            if ext:
                return save_cover(r.content, ext, covers_dir, f"steam-{appid}")
    except (requests.RequestException, ValueError, TypeError, AttributeError, OSError):
        pass
    return None


def _steam_api(path, key, **params):
    try:
        r = requests.get(f"{STEAM_API}{path}", params={"key": key, "format": "json", **params}, headers=UA, timeout=20)
    except requests.RequestException as e:
        raise SourceError(f"Could not reach Steam ({e.__class__.__name__}).")
    if r.status_code in (401, 403):
        raise SourceError("Steam rejected the API key. Check STEAM_API_KEY.")
    if r.status_code != 200:
        raise SourceError(f"Steam returned HTTP {r.status_code}.")
    try:
        return r.json().get("response") or {}
    except (ValueError, AttributeError):
        raise SourceError("Steam returned an unreadable response.")


def steam_library(profile, key):
    """Owned games of a Steam profile: [{"appid", "title", "minutes"}], most played first.

    `profile` may be a 17-digit SteamID64, a profile URL, or a custom URL name.
    """
    profile = (profile or "").strip()
    m = re.search(r"(?<!\d)(7656\d{13})(?!\d)", profile)
    if m:
        steamid = m.group(1)
    else:
        v = re.search(r"/id/([^/?#]+)", profile)
        vanity = v.group(1) if v else profile.strip("/")
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", vanity or ""):
            raise SourceError("Enter a 17-digit Steam ID, a profile link, or your custom profile name.")
        res = _steam_api("/ISteamUser/ResolveVanityURL/v1/", key, vanityurl=vanity)
        steamid = res.get("steamid")
        if not steamid:
            raise SourceError("Steam has no profile with that name.")
    res = _steam_api("/IPlayerService/GetOwnedGames/v1/", key, steamid=steamid,
                     include_appinfo=1, include_played_free_games=1)
    games = res.get("games")
    if games is None:
        raise SourceError("Steam returned no games. The profile's game details are probably set to private.")
    out = [{"appid": g.get("appid"), "title": (g.get("name") or "").strip(), "minutes": int(g.get("playtime_forever") or 0)}
           for g in games if g.get("appid") and (g.get("name") or "").strip()]
    return sorted(out, key=lambda g: (-g["minutes"], g["title"].lower()))
