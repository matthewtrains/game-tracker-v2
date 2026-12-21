# What's new

Newest first. The app reads this file to show "What's new" in the footer.

## 1.7.0 - 2026-12-21
- Mark completed: a button next to the progress bar in a game's details window moves it to Completed (and back to Now Playing with Reopen). It works with any amount of logged time, and an Undo shows for 10 seconds.
- Completed games now show a full green progress bar with a check mark ("Completed in 9h (typical 14h)"), with a one-time shimmer when it fills. Games that are in Completed, or whose completion is main story, main + extras or 100%, get it in the details window and on cards. Abandoned games keep their real percentage in a muted colour ("Abandoned at 4h").

## 1.6.0 - 2026-12-20
- Undo delete: after deleting a game, "Undo" shows for 10 seconds. Deleted games stay in Tools > Trash for 30 days with their cover and play sessions; restore them, delete them forever, or empty the trash.
- Automatic daily backups to the backups folder in your data folder, keeping the newest 7. Tools > Backups lists and downloads them, makes one now, and shows the last success or error. Settings: AUTO_BACKUP, BACKUP_KEEP, BACKUP_COVERS.
- Purchase details in each game's details: purchase date, store and digital or physical. Games added from a Steam search are set to Steam and digital.
- Stats: new Spending section by year, the last 12 months, by store, and digital vs physical. Pre-orders and games without a purchase date are shown separately.
- Tools > Source health: shows whether RAWG, Steam, HowLongToBeat, Metacritic and the update check are working, with a Test now button and a warning dot on Tools when one is failing.
- Install on your phone: home-screen icon, app window and an offline screen (over HTTPS). New phone layout with a bottom tab bar, a Filters sheet and full-height windows.
- CSV and JSON exports gain purchase_date, store and format at the end.

## 1.5.0 - 2026-12-19
- Card size slider in the toolbar. Each row fits as many cards as the screen allows and stretches them to fill the space; the size is remembered.

## 1.4.0 - 2026-12-19
- Add window: a RAWG / Steam switch chooses where search results come from. Steam needs no key and fills in the cover, release date, genres, description and base price, which helps with newer PC games RAWG doesn't list.

## 1.3.0 - 2026-12-19
- Backup and export: download a zip of the database and covers, or export your games as CSV or JSON, from the new Tools menu.
- Cover upload: upload an image or paste an image address in a game's details.
- Release reminders: a "Releasing soon" strip above your lists, and a calendar feed you can subscribe to.
- My rating and review for every game, shown next to the Metacritic user score.
- Completion status: main story, main + extras, 100% or abandoned.
- Year in review, completion breakdown and "my ratings vs users" in the Stats tab.
- Backlog picker: "What should I play?" by how much time you have.
- Sort, group and filter every list by platform or genre.
- Bulk import: paste a list of titles, or bring in a Steam library (needs STEAM_API_KEY).
- Home Assistant endpoint at /api/ha.
- Optional password (APP_PASSWORD), off by default.
- This "What's new" list, also shown beside the update badge.
- Old pre-upgrade database copies are trimmed to the newest five.

## 1.2.0 - 2026-12-19
- Metacritic user score on every game card, looked up by title, with a Refresh button and a manual field.

## 1.1.0 - 2026-12-19
- Time to beat (Main, Main + Extras, 100%) shown on game cards.
- Games that were never looked up are filled in automatically in the background.

## 1.0.0 - 2026-12-18
- First release: five lists, RAWG search, wishlist events, pre-orders, play sessions, HowLongToBeat times, Steam base price, stats, demo mode and the update badge.
