# Roadmap notes

Not built yet. Written down on 2026-12-21 so the next work session can pick them up.

## 1. Completed games fill the progress bar (requested, highest priority)

Problem: the progress bar under "My playtime" compares logged hours with the HowLongToBeat time, so a game finished faster than usual stays at, say, 64% even though it is done.

Wanted behaviour
- When a game is completed, its progress bar shows as full and green, whatever the logged hours are. "Completed" means the game is in the Completed list, or its completion type is main story, main + extras or 100%.
- Add a fancy finish: a soft shimmer sweep across the bar, a subtle glow, and a check mark in the label, for example "Completed in 9h (typical 14h)". The animation plays once when the details window opens, then rests. It must respect prefers-reduced-motion (no animation, just the solid green bar and the check mark).
- Abandoned games keep an honest bar (muted amber or grey, real percentage) and the label "Abandoned at 4h".
- Same treatment on the card (small bar) and in the details window, in the Completed list and anywhere else the bar appears.
- Games that are not completed keep today's behaviour, including the existing green "done" colour when logged hours reach 100%.

Technical notes
- Front end only. progressBar(g) in gametracker/static/app.js already builds the bar and adds a "done" class at 100%; extend it so a completed game forces pct = 100 and adds a "complete" class, and change the label text.
- Styles go in gametracker/static/style.css (.progress.complete, a ::after shimmer with a CSS keyframe animation, a green glow via box-shadow, and a @media (prefers-reduced-motion: reduce) block that disables the animation).
- Needs the game's list and completion fields, which the games API already returns. No database change.
- Check in the demo: the fictional completed game (Neon Harbor style example) should show the effect.

## 2. Mark a game as completed from anywhere (requested)

Problem: finishing a game much faster than the usual time to beat should never get in the way of marking it completed.

Current state (read from app.js on 2026-12-21)
- Done buttons exist on Now Playing and Backlog cards only. Pre-orders offer Released and Play, and Wishlist offers Pre-order and Bought.
- There is no completion control under "My playtime" in the details window.

Wanted behaviour
- A "Mark completed" action on every card and in the details window, from any list (Now Playing, Backlog, Pre-orders, Wishlist). It moves the game to Completed and sets the completion date to today.
- It must work no matter how few hours are logged. Progress against the HowLongToBeat time is only informational and never blocks or prompts.
- A small completion form: completion date (defaults to today), "Finished in" hours (defaults to the logged total; optional), and the existing completion type (main story, main + extras, 100%, abandoned).
- Show the result next to the typical time, for example "Finished in 9h (typical 14h)", on the card and in details.
- Stats: average "finished in" versus typical, and a "finished faster than most" count in Year in review.
- Undo: reuse the existing toast so a mis-click can be reversed.

Technical notes
- Reuse POST /api/games/<id>/move with list=completed (it already sets completed_at) and the existing completion field.
- New optional column finished_minutes INTEGER on games (additive migration in db.py SCHEMA); expose it in game JSON, exports and demo data.
- Tests: marking completed from each list, with zero logged minutes, with finished_minutes set and unset; completion date defaults and validation.

## 3. HTTPS when opening the app by IP address

Plan
- Private LAN IP (for example 192.168.x.x): no public certificate authority will issue for it. Use a private CA such as mkcert, create a certificate that lists the IP, and install the root certificate on each phone and computer. On iOS also enable full trust in Certificate Trust Settings.
- Public IP: Let's Encrypt has issued IP address certificates since 2026-01-15. They are valid for about 6 days, need the shortlived profile, and must be validated with http-01 or tls-alpn-01, so the server has to be reachable from the internet. Not recommended for this app unless APP_PASSWORD is set.
- Option without exposing anything: a domain name that points at the LAN IP, with a DNS-validated Let's Encrypt certificate.

App changes to make
- If /data/certs/server.crt and /data/certs/server.key exist, start gunicorn with --certfile and --keyfile (HTTPS on port 8080); otherwise stay on plain HTTP.
- Mark the APP_PASSWORD cookie Secure when serving HTTPS.
- README: mkcert steps, per-device trust steps, and a note that install-as-app and offline mode need HTTPS.
- Decide which setup to document first: LAN-only with mkcert, a public IP, or a domain name.
