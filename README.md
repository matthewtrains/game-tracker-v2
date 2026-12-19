# Game Tracker

A small self-hosted web app for keeping track of the games you are playing, plan to play, have pre-ordered, wish for, and have finished. It runs as a single Docker container, stores everything in one folder, and has no accounts or cloud services of its own.

![Game Tracker in demo mode](docs/screenshot.png)

## Features

- Five lists: Now Playing, Backlog, Pre-orders, Wishlist, Completed, with one-click buttons to move a game (Play, Done, Released, Replay, Pre-order, Bought).
- Add games by searching [RAWG](https://rawg.io/): cover art, release date, platforms, genres, Metacritic score and description are filled in, and the cover is saved locally. Without a RAWG key you can still add games by hand; they get a placeholder cover.
- Wishlist grouped by events (for example "Summer Game Fest"), each with a name, date and notes.
- Pre-orders show release date, price, edition and platform, sorted by soonest release.
- Priority star, text filter, notes, delete.
- Details window with large cover art, the full description and every stored field.
- Metacritic user score on every game card, looked up by title from [Metacritic](https://www.metacritic.com/) and cached, with a Refresh button. The critic score is shown in the details window.
- Time to beat (Main, Main + Extras, Completionist) from [HowLongToBeat](https://howlongtobeat.com/), cached, with a Refresh button. Falls back to RAWG's average playtime.
- Playtime log: sessions with date, duration and note, a running total, and a progress bar against the main-story time.
- Price paid, with a "Get base price" button that looks up the regular list price on the [Steam](https://store.steampowered.com/) store. Steam/PC games only. Nothing is saved until you press Save.
- Stats tab: games per list, money spent, average price, savings against base price, pre-orders committed, playtime totals, six-month chart, hours left in the backlog, top platforms and genres, most played with cost per hour.
- Footer shows the build (commit and date) and an "Update available" badge when a newer image has been published.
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
| `TZ` | `America/New_York` in the compose file, UTC otherwise | Time zone for "today", the 30-day window and the monthly chart. |
| `STEAM_COUNTRY` | `US` | Two-letter country code for Steam prices, for example `GB` or `DE`. |
| `CURRENCY_SYMBOL` | `$` | Symbol shown in front of prices. |
| `UPDATE_CHECK` | `true` | `false` turns off the hourly check for a newer image. |

## Your data

Everything is stored in the folder mapped to `/data`:

```
/data/gametracker.db     the SQLite database (games, events, play sessions)
/data/covers/            cover images downloaded from RAWG
```

- Upgrades: on start-up the app compares the database with the layout the new version expects and adds any missing tables or columns. Existing rows are never rewritten or removed. Before it changes an existing database it saves a copy next to it, named `gametracker.db.pre-upgrade-<date>.bak`. You can delete old copies once you are happy with an upgrade.
- Backup: stop the container (or take a dataset snapshot) and copy the folder.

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

Game Tracker is not affiliated with or endorsed by RAWG, HowLongToBeat, Valve/Steam or Metacritic. Game data and images belong to their respective owners.

## Security

There is no login. Anyone who can reach the page can change your lists, so keep it on your home network or put it behind a reverse proxy or VPN that handles sign-in. Do not expose it directly to the internet.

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
gametracker/static/       the single-page front end (plain HTML, CSS, JavaScript)
```

Adding a database column: append it to `SCHEMA` in `gametracker/db.py`. It is added to existing databases on the next start.

Every push to `main` runs the tests, smoke-tests the container, then publishes `ghcr.io/matthewtrains/game-tracker-v2:latest` for `linux/amd64` and `linux/arm64` (see `.github/workflows/publish.yml`).

## License

[MIT](LICENSE)
