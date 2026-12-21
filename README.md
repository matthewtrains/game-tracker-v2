# Game Tracker

A small self-hosted web app for keeping track of the games you are playing, plan to play, have pre-ordered, wish for, and have finished. It runs as a single Docker container, stores everything in one folder, and has no accounts or cloud services of its own.

![Game Tracker in demo mode](docs/screenshot.png)

## Features

- Five lists: Now Playing, Backlog, Pre-orders, Wishlist, Completed, with one-click buttons to move a game (Play, Done, Released, Replay, Pre-order, Bought).
- Add games by searching [RAWG](https://rawg.io/): cover art, release date, platforms, genres, Metacritic score and description are filled in, and the cover is saved locally. A switch in the Add window searches the [Steam](https://store.steampowered.com/) store instead, which needs no key and covers PC games RAWG doesn't list. You can always add games by hand; they get a placeholder cover.
- Wishlist grouped by events (for example "Summer Game Fest"), each with a name, date and notes.
- Pre-orders show release date, price, edition and platform, sorted by soonest release.
- Priority star, text filter, notes, delete. Deleting shows "Deleted <title>. Undo" for 10 seconds, and deleted games stay in Tools > Trash for 30 days with their cover and play sessions.
- Details window with large cover art, the full description and every stored field.
- Mark completed / Reopen button in the details window. Completed games always show a full green progress bar, however many hours were logged ("Completed in 9h (typical 14h)"); abandoned games keep their real percentage in a muted colour.
- Metacritic user score on every game card, looked up by title from [Metacritic](https://www.metacritic.com/) and cached, with a Refresh button. The critic score is shown in the details window.
- Time to beat (Main, Main + Extras, Completionist) from [HowLongToBeat](https://howlongtobeat.com/), cached, with a Refresh button. Falls back to RAWG's average playtime.
- Playtime log: sessions with date, duration and note, a running total, and a progress bar against the main-story time.
- Price paid, with a "Get base price" button that looks up the regular list price on the [Steam](https://store.steampowered.com/) store. Steam/PC games only. Nothing is saved until you press Save.
- Stats tab: games per list, money spent, average price, savings against base price, pre-orders committed, playtime totals, six-month chart, hours left in the backlog, top platforms and genres, most played with cost per hour.
- My rating (0 to 10), a short review and a completion status (main story, main + extras, 100%, abandoned) for every game.
- Sort, group and filter each list: by title, scores, time to beat, release date, price, date added or playtime; grouped by platform, genre or release year.
- "What should I play?" picks a backlog game for the time you have. Starred and well-reviewed games come up more often.
- "Releasing soon" strip for pre-orders and wishlist games due within 30 days, plus a calendar feed (`/calendar.ics`) you can subscribe to.
- Upload your own cover art, or paste an image address.
- Bulk import: paste a list of titles, or bring in a Steam library with its playtime (needs a Steam API key).
- Backup (zip of the database and covers) and CSV/JSON export from the Tools menu.
- Automatic daily backups into the data folder, with the newest 7 kept. Tools > Backups lists them, downloads them, makes one on demand and shows the last success or error.
- Purchase details for every game (date, store, digital or physical) and a Spending section in Stats: by year, the last 12 months, by store, and digital vs physical. Pre-orders are counted separately.
- Source health in Tools: whether RAWG, Steam, HowLongToBeat, Metacritic and the update check are working, with a "Test now" button. The Tools button gets a small dot when one is having trouble.
- Installable on a phone's home screen, with a phone layout: a bottom tab bar, a Filters sheet and full-height windows. See [Install on your phone](#install-on-your-phone).
- Year in review, completion breakdown and "my ratings vs users" in the Stats tab.
- Home Assistant endpoint (`/api/ha`) for a REST sensor.
- Optional password, off by default.
- Footer shows the version and build, a "What's new" list, and an "Update available" badge with the release notes when a newer image has been published.
- Demo mode with five fictional games, kept completely apart from your real data.

## Quick start (Docker Compose)

1. Get a free RAWG API key at <https://rawg.io/apidocs> (optional, but needed for search and cover art).
2. Download `docker-compose.yml` and `.env.example` from this repository. Rename `.env.example` to `.env` and put your key in it:

   ```
   RAWG_API_KEY=your-key-here
   DEMO_MODE=false
   TZ=America/New_York
   ```

3. In `docker-compose.yml`, change the left side of the volume line to a folder on your server. The right side must stay `/data`:

   ```yaml
   volumes:
     - /mnt/tank/apps/game-tracker:/data   # host folder : container folder
   ```

4. Start it:

   ```
   docker compose up -d
   ```

5. Open `http://<server-ip>:8080`.

To update later: `docker compose pull && docker compose up -d`.

### Try it first with demo data

```
docker run --rm -p 8080:8080 -e DEMO_MODE=true ghcr.io/matthewtrains/game-tracker-v2:latest
```

## TrueNAS notes

These steps are for TrueNAS SCALE 24.10 ("Electric Eel") or newer, which runs apps with Docker.

1. Create a dataset for the app's data, for example `tank/apps/game-tracker`. The "Apps" dataset preset is the easiest choice because it sets permissions that containers can write to.
2. Go to Apps > Discover Apps > the three-dot menu > Install via YAML.
3. Give it a name such as `game-tracker` and paste the contents of `docker-compose.yml`.
4. Edit two things in the pasted YAML:
   - The volume line: replace `/mnt/tank/apps/game-tracker` with the real path of your dataset. Keep `:/data`.
   - TrueNAS has no `.env` file here, so replace `${RAWG_API_KEY:-}` with your actual key, for example `RAWG_API_KEY: "abc123"`. Leave `DEMO_MODE` as `false`.
5. Save. When the app shows as Running, open `http://<truenas-ip>:8080`.

If you prefer the form-based Custom App screen instead of YAML, use: image `ghcr.io/matthewtrains/game-tracker-v2`, tag `latest`, container port `8080`, a host-path storage entry mounted at `/data`, and the environment variables listed below.

Other things worth knowing on TrueNAS:

- Port 8080 already in use: change the left number of the port mapping, for example `"30080:8080"`.
- Permissions: the container runs as root by default, so it can write to any dataset. If you would rather run it as the TrueNAS `apps` user, add `user: "568:568"` under the service and make sure that user can write to the dataset.
- Updating: TrueNAS does not always notice a new `latest` image by itself. When the footer shows "Update available", open the app's Edit screen and save it again, or pull the image from Apps > Configuration > Manage Container Images, then restart the app.
- Backups: everything lives in the dataset you mapped to `/data`, so a dataset snapshot is a complete backup.
- ARM machines are supported; the image is published for both `amd64` and `arm64`.

## Settings

| Variable | Default | What it does |
| --- | --- | --- |
| `RAWG_API_KEY` | empty | Enables online search, details and cover art. Empty means manual adding only. |
| `DEMO_MODE` | `false` | `true` shows five fictional games from a temporary database. |
| `APP_PASSWORD` | empty | Set it to require a password to open the app. Empty means no login. |
| `STEAM_API_KEY` | empty | Enables "Import from Steam". Free from <https://steamcommunity.com/dev/apikey>. |
| `TZ` | `America/New_York` in the compose file, UTC otherwise | Time zone for "today", the 30-day window and the monthly chart. |
| `STEAM_COUNTRY` | `US` | Two-letter country code for Steam prices, for example `GB` or `DE`. |
| `CURRENCY_SYMBOL` | `$` | Symbol shown in front of prices. |
| `UPDATE_CHECK` | `true` | `false` turns off the hourly check for a newer image. |
| `AUTO_BACKUP` | `true` | Makes one backup zip a day in `/data/backups`. `false` turns it off; "Back up now" in Tools still works. Always off in demo mode. |
| `BACKUP_KEEP` | `7` | How many automatic backups to keep. Older ones are deleted after each new backup. Minimum 1. |
| `BACKUP_COVERS` | `true` | Include the covers folder in each backup. `false` makes much smaller zips that hold only the database. |

## Your data

Everything is stored in the folder mapped to `/data`:

```
/data/gametracker.db     the SQLite database (games, events, play sessions, trash)
/data/covers/            cover images downloaded from RAWG
/data/trash-covers/      covers of deleted games, kept until the game leaves the trash (30 days)
/data/backups/           automatic backups: gametracker-YYYY-MM-DD.zip, newest BACKUP_KEEP kept
/data/backups/.status.json   last backup success and error, shown in Tools > Backups
/data/backups/.lock      stops two workers backing up at the same time
```

- Upgrades: on start-up the app compares the database with the layout the new version expects and adds any missing tables or columns. Existing rows are never rewritten or removed. Before it changes an existing database it saves a copy next to it, named `gametracker.db.pre-upgrade-<date>.bak`. You can delete old copies once you are happy with an upgrade.
- Backup: once a day (starting about a minute after the container starts) the app saves a zip with the database and covers to `/data/backups`. Tools > Backups lists them with Download buttons and has "Back up now". Tools > "Download backup" still gives you a fresh zip directly. These backups live on the same disk as your data, so also keep a copy elsewhere (a TrueNAS snapshot or replication task works well). Copying the data folder while the container is stopped works too.
- Trash: deleted games, with their play sessions and cover, go to Tools > Trash for 30 days. Restore puts them back as they were; "Delete forever" and "Empty trash" remove them for good.
- Restore: stop the container, put `gametracker.db` and the `covers` folder from the zip into the data folder, and start the container again. There is no restore button in the app.
- Export: Tools > "Export CSV" or "Export JSON" for spreadsheets and other tools.

## Release reminders (calendar)

Tools shows the address of a calendar feed with the release dates of your pre-orders and dated wishlist games, each with a reminder the day before. Add it in Google Calendar ("From URL"), Apple Calendar ("New Calendar Subscription") or Outlook ("Subscribe from web"). The calendar app must be able to reach your server, so Google Calendar only works if the app is reachable from the internet; apps on your own devices work on the home network. When a password is set, the address contains a private token; treat it like a password.

## Home Assistant

`/api/ha` returns a small JSON summary: `next_release_title`, `next_release_days`, `upcoming`, `now_playing`, `current_game`, `last_played`, `hours_last_7_days`, `hours_last_30_days`, `hours_total`, `backlog_hours_left` and `counts`. Example for `configuration.yaml` (copy the exact address from Tools; add `?token=...` if you set a password):

```yaml
rest:
  - resource: http://YOUR-SERVER:8080/api/ha
    scan_interval: 900
    sensor:
      - name: "Next game release"
        value_template: "{{ value_json.next_release_title or 'Nothing scheduled' }}"
        json_attributes:
          - next_release
          - upcoming
      - name: "Days until next game release"
        value_template: "{{ value_json.next_release_days }}"
        unit_of_measurement: "d"
      - name: "Now playing"
        value_template: "{{ value_json.current_game or 'Nothing' }}"
        json_attributes:
          - now_playing
          - last_played
      - name: "Game hours this week"
        value_template: "{{ value_json.hours_last_7_days }}"
        unit_of_measurement: "h"
      - name: "Backlog hours left"
        value_template: "{{ value_json.backlog_hours_left }}"
        unit_of_measurement: "h"
```

## Importing games

- Paste a list: Tools > "Paste a list of titles", one game per line. With a RAWG key, each title is matched and gets cover art and details when there is a clear match; otherwise it is added by name. Titles already in any list are skipped.
- Steam: set `STEAM_API_KEY`, restart, then Tools > "Steam library". Enter your 17-digit Steam ID, profile link or custom profile name. Your profile's game details must be public. Pick the games you want; playtime comes across as one undated entry per game and the cover comes from Steam.

### Coming from the earlier `game-tracker` app

If the folder you map to `/data` already contains a `games.db` from the earlier [matthewtrains/game-tracker](https://github.com/matthewtrains/game-tracker) app, this version copies its games, events and play sessions into its own `gametracker.db` the first time it starts. The old `games.db` is opened read-only and is not changed, so you can go back to the old image at any time. The import happens once; later changes in one app do not appear in the other. Note that this image listens on port 8080 (the earlier one used 5000).

## Demo mode

Set `DEMO_MODE=true` to look around without entering anything. In demo mode the app:

- Uses its own database in a temporary folder inside the container (`/tmp/gametracker-demo`), rebuilt on every start.
- Does not open, read or write `/data/gametracker.db` or `/data/covers`.
- Shows five made-up games with generated cover illustrations, made-up scores, prices, completion times and play sessions, and one made-up event.

Anything you add or change in demo mode disappears on restart. Set `DEMO_MODE=false` to return to your real data.

## How the outside services are used

| Service | Used for | Notes |
| --- | --- | --- |
| [RAWG](https://rawg.io/) | Search, details, cover art, average playtime | Official API with your own key. Free keys are for personal use and have a monthly request limit. See the [RAWG API terms](https://rawg.io/apidocs). |
| [HowLongToBeat](https://howlongtobeat.com/) | Main, Main + Extras and Completionist hours | HowLongToBeat has no official API. This app uses the community library [howlongtobeatpy](https://github.com/ScrappyCocco/HowLongToBeat-PythonAPI), which reads the public website and can stop working if the site changes. When that happens the app keeps the times it already saved and falls back to RAWG's average playtime. Results are cached, so the site is only asked once per game unless you press Refresh. |
| [Metacritic](https://www.metacritic.com/) | User score (0 to 10) on cards and in details; critic score when RAWG has none | Metacritic has no official API. This app calls the same endpoints the Metacritic website uses, matching games by title. They can change or stop working without notice; when that happens the app keeps the scores it already saved, and you can type a score in by hand. Each game is looked up once, then cached until you press Refresh. |
| [Steam](https://store.steampowered.com/) | "Get base price" | Uses the public store search and app-details endpoints, which are unofficial and rate limited. It returns the regular (non-sale) list price of the best title match, preferring the standard edition. Only works for games sold on Steam. Always check the number before saving. |
| [GitHub](https://github.com/matthewtrains/game-tracker-v2) | "Update available" badge | One unauthenticated API request per hour at most, asking which commit the newest published image was built from. |

### Source health

Tools > Source health shows each outside service with a coloured dot: green (working), yellow (failing now, but it worked within the last 7 days), red (failing and no success in 7 days), grey (not used yet, or turned off, for example RAWG without a key). It is updated every time the app looks something up; "not found" counts as working, and only network errors, HTTP errors and unreadable answers count as failures. "Test now" looks up "Portal 2" on every service at once. HowLongToBeat and Metacritic are unofficial, so when they fail the most likely reason is that the site changed; the values you already saved are kept. When any source is yellow or red, the Tools button shows a small dot. Demo mode shows made-up statuses and contacts nothing.

Game Tracker is not affiliated with or endorsed by RAWG, HowLongToBeat, Valve/Steam or Metacritic. Game data and images belong to their respective owners.

## Install on your phone

Open the app in your phone's browser and use "Add to Home Screen" (Safari: Share > Add to Home Screen; Chrome: menu > Install app). Below 700px wide the app switches to a phone layout: lists, Stats and Tools in a tab bar at the bottom, sort/group/filter/card size in a Filters sheet, and windows that slide up full height with Save and Close always visible.

Installing as a real app (its own window, and showing the last saved screen when your server can't be reached) only works over HTTPS or on `localhost`. That's a browser rule for service workers, not something the app can change. Over plain `http://192.168.x.x:8080` you still get a home-screen icon that opens the page in the browser, but no offline screen.

To get HTTPS on your home network, put a reverse proxy in front of the app. A minimal [Caddy](https://caddyserver.com/) example, for a name you own that points at your server:

```
games.example.com {
    reverse_proxy 192.168.1.50:8080
}
```

Use your server's address and the host port you mapped. Caddy gets and renews the certificate itself. Nginx Proxy Manager or Traefik (both available as TrueNAS apps) work the same way: forward the hostname to the app's port, and no extra headers are needed. Changes always need a connection; the offline screen is read-only.

## Security

By default there is no login: anyone who can reach the page can change your lists. Set `APP_PASSWORD` to require a password. It is a single shared password with a sign-in cookie that lasts 30 days, and five wrong attempts lock that address out for a minute. That is fine for a home network, but it is not a substitute for HTTPS: if you expose the app to the internet, put it behind a reverse proxy or VPN with TLS.

Cover images fetched from an address you paste are only downloaded from public internet addresses, never from your local network.

Your RAWG key stays on the server; it is never sent to the browser.

## Development

```
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

# run locally (data goes to ./data)
DATA_DIR=./data RAWG_API_KEY=your-key gunicorn --preload -b 127.0.0.1:8080 "gametracker:create_app()"

# tests (outside services are faked)
python -m pytest -q

# build the image yourself
docker build -t game-tracker .
```

Layout:

```
gametracker/__init__.py   Flask app and all API routes
gametracker/db.py         schema and automatic migration
gametracker/sources.py    RAWG, HowLongToBeat and Steam lookups
gametracker/version.py    build info and update check
gametracker/demo.py       demo data and generated SVG covers
gametracker/addons.py     trash, automatic backups, purchase details and spending stats
gametracker/health.py     source health tracking and "Test now"
gametracker/static/sw.js  service worker (served at /sw.js)
scripts/make_icons.py     redraws the app icons from favicon.svg (needs Playwright)
gametracker/static/       the single-page front end (plain HTML, CSS, JavaScript)
```

Adding a database column: append it to `SCHEMA` in `gametracker/db.py`. It is added to existing databases on the next start.

Every push to `main` runs the tests, smoke-tests the container, then publishes `ghcr.io/matthewtrains/game-tracker-v2:latest` for `linux/amd64` and `linux/arm64` (see `.github/workflows/publish.yml`).

## License

[MIT](LICENSE)
