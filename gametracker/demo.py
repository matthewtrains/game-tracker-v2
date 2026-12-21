"""Demo mode: five entirely fictional games with generated SVG cover art.

Everything here is written to a throwaway directory (see create_app), never
to the real /data volume.
"""
import json
import os
import random
from datetime import date, datetime, timedelta


def _svg(body, defs=""):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 450" width="800" height="450" '
            'font-family="Segoe UI, Helvetica, Arial, sans-serif">'
            f"<defs>{defs}</defs>{body}</svg>")


def _title(title, sub, color="#fff", y=392):
    return (f'<rect x="0" y="{y - 62}" width="800" height="{450 - y + 62}" fill="#000" opacity="0.38"/>'
            f'<text x="40" y="{y}" font-size="46" font-weight="800" fill="{color}" letter-spacing="1">{title}</text>'
            f'<text x="42" y="{y + 30}" font-size="19" font-weight="600" fill="{color}" opacity="0.8" '
            f'letter-spacing="5">{sub}</text>')


def _stars(rng, n, max_y=300, color="#fff"):
    return "".join(
        f'<circle cx="{rng.randint(0, 800)}" cy="{rng.randint(0, max_y)}" r="{rng.choice([0.8, 1, 1.2, 1.8])}" '
        f'fill="{color}" opacity="{rng.choice([0.35, 0.55, 0.8, 1])}"/>' for _ in range(n))


def _ridge(rng, base, height, step, color, opacity=1.0):
    pts, x = [f"0,450", f"0,{base}"], 0
    while x < 800:
        x += step
        pts.append(f"{x},{base - rng.randint(int(height * 0.25), height)}")
        x += step
        pts.append(f"{x},{base - rng.randint(0, int(height * 0.3))}")
    pts.append("800,450")
    return f'<polygon points="{" ".join(pts)}" fill="{color}" opacity="{opacity}"/>'


def cover_emberfall():
    rng = random.Random(11)
    defs = ('<linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2a0a2e"/>'
            '<stop offset="0.55" stop-color="#b3261e"/><stop offset="1" stop-color="#ffb347"/></linearGradient>'
            '<radialGradient id="g"><stop offset="0" stop-color="#fff3c4"/><stop offset="0.5" stop-color="#ffb347"/>'
            '<stop offset="1" stop-color="#ffb347" stop-opacity="0"/></radialGradient>')
    embers = "".join(
        f'<circle cx="{rng.randint(0, 800)}" cy="{rng.randint(20, 330)}" r="{rng.choice([1.5, 2, 3])}" '
        f'fill="#ffd27a" opacity="{rng.choice([0.5, 0.8, 1])}"/>' for _ in range(70))
    body = ('<rect width="800" height="450" fill="url(#s)"/>'
            '<circle cx="560" cy="210" r="170" fill="url(#g)"/><circle cx="560" cy="210" r="62" fill="#fff3c4"/>'
            + _ridge(rng, 330, 150, 55, "#5c1220", 0.9) + _ridge(rng, 380, 120, 40, "#2b0a14")
            # lone tower silhouette
            + '<polygon points="210,380 222,205 232,190 242,205 254,380" fill="#14050a"/>'
              '<rect x="226" y="228" width="12" height="18" fill="#ffb347"/>'
            + embers + _title("EMBERFALL", "ASHES OF THE NINTH SUN", "#ffe9c9"))
    return _svg(body, defs)


def cover_neon():
    defs = ('<linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#120338"/>'
            '<stop offset="1" stop-color="#7b1fa2"/></linearGradient>'
            '<linearGradient id="u" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffe45e"/>'
            '<stop offset="1" stop-color="#ff2e93"/></linearGradient>')
    rng = random.Random(22)
    grid = "".join(f'<line x1="400" y1="250" x2="{x}" y2="450" stroke="#00e5ff" stroke-width="2" opacity="0.7"/>'
                   for x in range(-1200, 2001, 160))
    y, gap, rows = 258.0, 6.0, ""
    while y < 450:
        rows += f'<line x1="0" y1="{y:.0f}" x2="800" y2="{y:.0f}" stroke="#00e5ff" stroke-width="2" opacity="0.7"/>'
        y += gap
        gap *= 1.42
    bars = "".join(f'<rect x="270" y="{yy}" width="260" height="{h}" fill="#3a0f6e"/>'
                   for yy, h in ((168, 5), (188, 8), (210, 11), (234, 14)))
    car = ('<g transform="translate(400 372)"><polygon points="-78,18 -60,-8 -30,-24 30,-24 60,-8 78,18" fill="#0b0220"/>'
           '<polygon points="-28,-20 28,-20 44,-6 -44,-6" fill="#00e5ff" opacity="0.55"/>'
           '<rect x="-74" y="4" width="34" height="7" fill="#ff2e93"/><rect x="40" y="4" width="34" height="7" fill="#ff2e93"/>'
           '<rect x="-78" y="18" width="156" height="6" fill="#ff2e93" opacity="0.5"/></g>')
    body = ('<rect width="800" height="450" fill="url(#s)"/>' + _stars(rng, 60, 220, "#ffd6f5")
            + '<circle cx="400" cy="160" r="120" fill="url(#u)"/>' + bars
            + '<rect y="250" width="800" height="200" fill="#12032e"/>' + grid + rows + car
            + '<text x="400" y="70" text-anchor="middle" font-size="54" font-weight="900" font-style="italic" '
              'fill="#00e5ff" stroke="#ff2e93" stroke-width="2" letter-spacing="3">NEON DRIFT</text>'
              '<text x="400" y="100" text-anchor="middle" font-size="20" font-weight="700" fill="#ffe45e" '
              'letter-spacing="12">PROTOCOL</text>')
    return _svg(body, defs)


def cover_lantern():
    rng = random.Random(33)
    defs = ('<linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0b1d3a"/>'
            '<stop offset="1" stop-color="#2e6f8e"/></linearGradient>'
            '<radialGradient id="l"><stop offset="0" stop-color="#ffe9a8"/>'
            '<stop offset="1" stop-color="#ffe9a8" stop-opacity="0"/></radialGradient>')
    waves = "".join(
        f'<path d="M0 {y} ' + " ".join(f"q 25 {-8 if i % 2 == 0 else 8} 50 0" for i in range(16)) +
        f'" fill="none" stroke="#8fd3e8" stroke-width="2" opacity="{o}"/>'
        for y, o in ((352, 0.5), (378, 0.35), (404, 0.25)))
    body = ('<rect width="800" height="450" fill="url(#s)"/>' + _stars(rng, 90, 260)
            + '<circle cx="640" cy="95" r="46" fill="#fdf6d8"/><circle cx="622" cy="84" r="46" fill="#0d2242"/>'
            + '<rect y="330" width="800" height="120" fill="#0d3350"/>' + waves
            + '<polygon points="60,340 120,300 230,290 330,318 380,340" fill="#07182b"/>'
            # lighthouse
            + '<polygon points="196,296 206,150 240,150 250,296" fill="#f2efe6"/>'
              '<rect x="203" y="190" width="40" height="22" fill="#c0392b"/><rect x="200" y="244" width="46" height="22" fill="#c0392b"/>'
              '<rect x="200" y="128" width="46" height="24" fill="#1c2b3a"/><polygon points="196,128 223,104 250,128" fill="#c0392b"/>'
              '<circle cx="223" cy="140" r="70" fill="url(#l)"/><circle cx="223" cy="140" r="9" fill="#fff6cf"/>'
              '<polygon points="223,140 800,70 800,150" fill="#ffe9a8" opacity="0.16"/>'
            + _title("The Lantern Keeper's", "ALMANAC", "#fdf6d8"))
    return _svg(body, defs)


def cover_starwake():
    rng = random.Random(44)
    defs = ('<radialGradient id="s" cx="0.3" cy="0.3" r="1"><stop offset="0" stop-color="#1b2a6b"/>'
            '<stop offset="1" stop-color="#05060f"/></radialGradient>'
            '<linearGradient id="p" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#7df9ff"/>'
            '<stop offset="1" stop-color="#3b3fb6"/></linearGradient>')
    body = ('<rect width="800" height="450" fill="url(#s)"/>' + _stars(rng, 170, 450)
            + '<ellipse cx="560" cy="180" rx="230" ry="38" fill="none" stroke="#c6b6ff" stroke-width="10" '
              'opacity="0.55" transform="rotate(-18 560 180)"/>'
              '<circle cx="560" cy="180" r="120" fill="url(#p)"/>'
              '<path d="M448 150 q110 40 226 -18" fill="none" stroke="#fff" stroke-width="10" opacity="0.18"/>'
              '<path d="M444 196 q120 44 232 -8" fill="none" stroke="#0b0f3a" stroke-width="14" opacity="0.25"/>'
              '<path d="M336 236 A230 38 -18 0 0 780 110" fill="none" stroke="#c6b6ff" stroke-width="10" opacity="0.9"/>'
              '<circle cx="250" cy="110" r="22" fill="#ffb86b"/>'
            # ship with wake
            + '<polygon points="80,330 330,262 318,282 80,336" fill="#7df9ff" opacity="0.35"/>'
              '<g transform="translate(340 262) rotate(-15)"><polygon points="-34,-12 34,0 -34,12 -22,0" fill="#f5f7ff"/>'
              '<polygon points="-10,-5 14,0 -10,5" fill="#3b3fb6"/></g>'
            + _title("STARWAKE", "ODYSSEY", "#e6f7ff"))
    return _svg(body, defs)


def cover_hollow():
    rng = random.Random(55)
    defs = ('<linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1aa6a6"/>'
            '<stop offset="0.6" stop-color="#0a3d55"/><stop offset="1" stop-color="#03121d"/></linearGradient>')
    rays = "".join(f'<polygon points="{x},0 {x + 70},0 {x - 60},450 {x - 190},450" fill="#fff" opacity="0.06"/>'
                   for x in (160, 330, 520, 700))
    kelp = "".join(
        f'<path d="M{x} 450 q {rng.choice([-26, 26])} -{h // 3} 0 -{2 * h // 3} t 0 -{h // 3}" fill="none" '
        f'stroke="#06302f" stroke-width="{rng.randint(8, 16)}" stroke-linecap="round"/>'
        for x, h in ((40, 240), (95, 170), (150, 280), (640, 210), (700, 300), (760, 190)))
    bubbles = "".join(
        f'<circle cx="{rng.randint(60, 760)}" cy="{rng.randint(30, 330)}" r="{rng.randint(3, 11)}" fill="none" '
        f'stroke="#c9fff6" stroke-width="2" opacity="0.6"/>' for _ in range(26))
    diver = ('<g transform="translate(400 200)"><ellipse cx="0" cy="0" rx="150" ry="52" fill="#041c26"/>'
             '<polygon points="140,0 215,-52 198,0 215,52" fill="#041c26"/>'
             '<circle cx="-92" cy="-10" r="11" fill="#eaffd0"/><circle cx="-92" cy="-10" r="5" fill="#03121d"/>'
             '<path d="M-150 6 q 40 26 90 12" fill="none" stroke="#1aa6a6" stroke-width="4"/></g>')
    body = ('<rect width="800" height="450" fill="url(#s)"/>' + rays + diver + kelp + bubbles
            + _title("HOLLOW TIDE", "WHAT SLEEPS BELOW", "#d6fff7"))
    return _svg(body, defs)


def seed(conn, covers_dir):
    """Fill an empty demo database. All names, numbers and dates are invented."""
    os.makedirs(covers_dir, exist_ok=True)
    covers = {
        "demo-emberfall.svg": cover_emberfall, "demo-neon-drift.svg": cover_neon,
        "demo-lantern-keeper.svg": cover_lantern, "demo-starwake.svg": cover_starwake,
        "demo-hollow-tide.svg": cover_hollow,
    }
    for name, fn in covers.items():
        with open(os.path.join(covers_dir, name), "w", encoding="utf-8") as f:
            f.write(fn())

    today = date.today()
    now = datetime.now().isoformat(timespec="seconds")
    day = lambda n: (today + timedelta(days=n)).isoformat()  # noqa: E731

    cur = conn.execute("INSERT INTO events (name, date, notes, created_at) VALUES (?,?,?,?)",
                       ("Aurora Games Showcase", day(45),
                        "Fictional demo event. Watch for a Hollow Tide release date.", now))
    event_id = cur.lastrowid

    games = [
        dict(title="Emberfall: Ashes of the Ninth Sun", list="playing", priority=1, cover="demo-emberfall.svg",
             release_date=day(-210), platforms=["PC", "PlayStation 5", "Xbox Series S/X"],
             genres=["Action", "RPG"], metacritic=88, user_score=8.6, my_rating=9, platform="PC", edition="Standard",
             price_paid=44.99, base_price=59.99, purchase_date=day(-190), store="Steam", format="digital",
             hltb_main=32.0, hltb_extra=51.5, hltb_complete=84.0,
             notes="Stuck on the Cinder Warden. Try the frost build.",
             description="Nine suns once lit the realm of Vael. Eight have burned out. As the last Ashwalker, "
                         "cross a dying continent of cinder deserts and glass forests to rekindle the ninth "
                         "before the long dark arrives.\n\nEmberfall is a fictional game created for this demo."),
        dict(title="The Lantern Keeper's Almanac", list="backlog", priority=0, cover="demo-lantern-keeper.svg",
             release_date=day(-400), platforms=["PC", "Nintendo Switch"], genres=["Adventure", "Simulation"],
             metacritic=81, user_score=7.9, platform="Nintendo Switch", edition="Standard", price_paid=19.99, base_price=24.99,
             purchase_date=day(-45), store="Target", format="physical",
             hltb_main=14.5, hltb_extra=22.0, hltb_complete=36.0, notes="Cozy pick for the holidays.",
             description="Inherit a crumbling lighthouse on the island of Wick and keep its almanac: chart "
                         "tides, guide lost boats home and befriend the island's odd residents, one foggy "
                         "night at a time.\n\nA fictional game created for this demo."),
        dict(title="Neon Drift Protocol", list="completed", priority=0, cover="demo-neon-drift.svg",
             release_date=day(-700), platforms=["PC", "PlayStation 5"], genres=["Racing", "Arcade"],
             metacritic=76, user_score=7.2, my_rating=8.5, completion="extras",
             my_review="Short, sharp and stylish. The last act drags a little, but the soundtrack carries it.",
             platform="PC", edition="Standard", price_paid=12.49, base_price=29.99,
             purchase_date=day(-400), store="GOG", format="digital",
             hltb_main=9.0, hltb_extra=15.0, hltb_complete=27.5, completed_at=day(-20),
             notes="Finished the Midnight Circuit. Soundtrack is great.",
             description="Outrun the grid. A synth-soaked arcade racer where every drift charges your "
                         "overdrive and every city is one long neon straightaway.\n\nA fictional game created "
                         "for this demo."),
        dict(title="Starwake Odyssey", list="preorder", priority=1, cover="demo-starwake.svg",
             release_date=day(24), platforms=["PlayStation 5", "Xbox Series S/X", "PC"],
             genres=["Adventure", "Strategy"], metacritic=None, platform="PlayStation 5",
             edition="Steelbook Edition", price_paid=79.99, base_price=69.99,
             purchase_date=day(-30), store="GameStop", format="physical",
             notes="Steelbook pre-ordered. Ships release week.",
             description="Captain the survey ship Starwake through an uncharted ring system, trading, "
                         "mapping and making first contact along the way.\n\nA fictional game created for "
                         "this demo."),
        dict(title="Hollow Tide", list="wishlist", priority=0, cover="demo-hollow-tide.svg",
             release_date=None, platforms=["PC"], genres=["Adventure", "Horror"], metacritic=None,
             event_id=event_id, notes="Wait for reviews.",
             description="Descend into a flooded research station where something vast drifts just outside "
                         "your lamp light.\n\nA fictional game created for this demo."),
    ]
    ids = {}
    for g in games:
        g = dict(g)
        g["platforms"] = json.dumps(g["platforms"])
        g["genres"] = json.dumps(g["genres"])
        g.update(created_at=now, updated_at=now)
        # Fictional games must never be looked up online, so every one is marked as already checked.
        g.update(hltb_checked_at=now, mc_checked_at=now, mc_status="demo")
        if g.get("hltb_main"):
            g.update(hltb_status="demo", hltb_name=g["title"])
        cols = ", ".join(f'"{k}"' for k in g)
        cur = conn.execute(f"INSERT INTO games ({cols}) VALUES ({', '.join('?' * len(g))})", list(g.values()))
        ids[g["title"]] = cur.lastrowid

    sessions = [
        ("Emberfall: Ashes of the Ninth Sun", -2, 135, "Cinder Warden attempts"),
        ("Emberfall: Ashes of the Ninth Sun", -6, 90, None),
        ("Emberfall: Ashes of the Ninth Sun", -13, 200, "Glass Forest cleared"),
        ("Emberfall: Ashes of the Ninth Sun", -34, 160, None),
        ("Emberfall: Ashes of the Ninth Sun", -61, 185, "Prologue and first sun shrine"),
        ("Neon Drift Protocol", -20, 110, "Credits rolled"),
        ("Neon Drift Protocol", -48, 150, None),
        ("Neon Drift Protocol", -95, 175, "Coastline cup"),
        ("Neon Drift Protocol", -130, 120, None),
        ("The Lantern Keeper's Almanac", -9, 45, "Tried the first night"),
    ]
    for title, offset, minutes, note in sessions:
        conn.execute("INSERT INTO sessions (game_id, date, minutes, note, created_at) VALUES (?,?,?,?,?)",
                     (ids[title], day(offset), minutes, note, now))

    # Neon Drift has been played twice: a first run in the spring and a replay for the extras.
    # The other games get their #1 from the normal start-up backfill.
    neon = ids["Neon Drift Protocol"]
    runs = [
        (1, None, day(-130), day(-90), "main", 8.0, "Great ride, came back for the extras later."),
        (2, "Extras run", day(-48), day(-20), "extras", 8.5,
         "Short, sharp and stylish. The last act drags a little, but the soundtrack carries it."),
    ]
    for number, label, start, finish, completion, rating, review in runs:
        cur = conn.execute(
            "INSERT INTO playthroughs (game_id, number, label, started_on, finished_on, status, completion, rating, "
            "review, created_at, updated_at) VALUES (?,?,?,?,?,'completed',?,?,?,?,?)",
            (neon, number, label, start, finish, completion, rating, review, now, now))
        conn.execute("UPDATE sessions SET playthrough_id=? WHERE game_id=? AND date >= ? AND date <= ?",
                     (cur.lastrowid, neon, start, finish))
    conn.commit()
