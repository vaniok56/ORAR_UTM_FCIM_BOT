# Changelog

All notable changes to ORAR_UTM_FCIM_BOT will be documented in this file.

## [Unreleased]

### Added
- `/settings` card with group, subgroup, language, and notification toggle.
  Group and subgroup pickers edit the card in place and include Back.
- `Setări ⚙️` reply button. Main keyboard is now two rows:
  `Orar 📅` / `Setări ⚙️`, then `SIMU📚` / `Web 🌐`.
- `/orar` time-first card: pair number and time, 🎙️/📖/🌕 icon,
  subject, then room and teacher on one line.
- Header shows week parity after the week name or date range: `Pară` / `Impară`.
- `/orar` sends a static profile carrier (`group · subgroup · year`) before the card.
  The carrier carries the reply keyboard and has no date, so it cannot go stale.
  The full card below keeps its own header, without the group, and updates on tabs. Telegram does not allow
  editing messages that carry reply keyboards.
- `«`/`»` week navigation, dated day tabs, and `Azi`.
- `Azi` opens today while a class remains, otherwise the next day with classes.
- `⏸ pauză` gaps of an hour or more, `→ acum` for the running class, and `Liber`
  for empty days.
- Settings card shows a holiday-mode pause banner, the reminder legend
  (`15 min before class · tomorrow's card at 20:00`), and 🔔/🔕 notification
  state.
- Expired group/subgroup callbacks recover with `Setări` and `Alege grupa`
  buttons instead of dead inline controls.
- Tomorrow reminder uses the full card and keyboard.

### Changed
- `/choose_gr`, `/choose_subgr`, `/language`, `/notifon`, and `/notifoff`
  are removed. Use `/settings` or the `Setări ⚙️` reply button.
- Course lines start with monospace `│`; detail lines start with monospace `└`.
- Multiple rooms and teachers are separated by `/`; rooms and teachers are
  separated by `·`.
- Missing course type defaults to 📖. Half labs use 🌕 0.5.
- Selected day tab uses `›`; today uses `•`.
- `/emoji` and all `settings.emoji` reads/writes are removed. Course tags remain
  fixed; `/hours` keeps its break icons.
- README screenshots now sit with their matching sections: two-row keyboard,
  schedule card, settings card, and next-class reminder.
- Reminders use the `/orar` card layout.

### Fixed
- Tomorrow reminder always targets the next day. A fresh late start is skipped, and
  a restart after 20:00 sends nothing; a process that is already running still
  sends if it reaches the send point.
- Whole-lab courses no longer print the subject twice.

## [0.18.0] - 2026-11-30

### TL;DR
The admin message flow is now a four-slot queue. One dispatcher sends
campaigns in target order, one at a time, and `/queue` lets the main admin
cancel waiting entries. Scheduling rejects past times, DST gaps, and targets
that the daily restart would drop. No database migration required.

### Added
- Four slots (`MAX_BROADCASTS`), including the campaign being sent.
  `/message` refuses a fifth at the start and at confirmation.
- `/queue` lists waiting campaigns with target time, recipient, attachment
  marker, and a 40-character preview. Each entry has a Cancel button; Close
  hides them.
- Restart guard for 07:00 and 20:10 Europe/Chisinau. Targets after the
  two-minute cutoff are rejected because a restart would drop the queue; the
  reply gives the latest bookable time. `Now` is blocked inside the buffer and
  during the restart minute.
- DST gaps and repeated times get a retry prompt instead of a guess.

### Changed
- Campaigns send in target order, one at a time. Equal times keep the order
  the admin queued them. A failed campaign is logged and the next still runs.
- Times must be later today. Past times are rejected instead of sliding to
  tomorrow. `Now` starts after overdue campaigns and before future ones.
- A campaign accepted before midnight still starts after midnight if earlier
  sends delay it.
- Confirmation rechecks the time and slot count. An expired target returns the
  draft to the time prompt and invalidates the old Yes button.
- `/cancel_message` stays draft-only; with no draft it points to `/queue`.
  Cancelling a waiting entry does not stop the active send. Manual restarts
  and crashes still drop the queue.
- Restart times live in both `admin_handlers.py` and `docker-compose.yml`.
  Change both.

### Fixed
- A download that finishes after its draft was replaced is deleted, not
  attached to the next draft.
- Attachments are removed after send, failure, or cancel. Cleanup errors are
  logged.
- `/admin_help` shows broadcast commands only to the main admin.

## [0.17.1] - 2026-11-03

### TL;DR
Bulk sends now keep the configured interval even when the eligibility check
takes time. Before, the check duration was added to every interval. Delivered
writes are batched. Batch logs are shorter and use local time. No database
migration required.

### Changed
- Removed the manual `BULK_EXTRA_SECONDS_PER_RECIPIENT` allowance. The estimate
  is now `recipients / BULK_SEND_RATE`. Batches start later than in 0.17.0 and
  can finish after target when throughput is below 25/s.
- Batch log times use Europe/Chisinau `HH:MM:SS.mmm`, with no date or offset.
  Success uses two lines and `Current-class` for next-class batches. Planned
  and skipped lines use the same time format. Planned and failure lines remain
  `Next-class`.
- For scheduled batches, the success line reports `rate` (attempts per second)
  and `elapsed` with its delta from the estimate. It no longer reports
  `attempts`, `sent/s`, `flood_retried`, `target`, or `estimate`. `flood` is
  the wait count and requested seconds.

### Fixed
- Pacing starts when a send is admitted, so time in the eligibility check no
  longer counts toward the interval. A check longer than one interval gets a
  full interval before the next send.
- Delivered status uses one batched update per second instead of one write per
  send. It can lag by one second. A crash can drop one second of markers.
  `unknown` and `delivered` both remain eligible, so only `/stats` can
  undercount.
- A late `delivered` write cannot overwrite `blocked` or `deleted`.

## [0.17.0] - 2026-11-03

### TL;DR
Reminder and admin broadcasts now share one paced send queue. Automatic batches
start early enough to be centered on their target, reminders are rebuilt from
fresh account data when each send is admitted, and an explicit Telegram flood
wait pauses every sender before the rejected send is retried. Daily database
backups no longer depend on a bot restart. No database migration required.

### Added
- Shared delivery module (`src/bulk_delivery.py`): send gate, bulk concurrency
  limit, batch runner, and pacing settings `BULK_SEND_RATE` (25 send
  starts/second), `BULK_MAX_IN_FLIGHT` (6), and
  `BULK_EXTRA_SECONDS_PER_RECIPIENT` (0.008, manual estimate allowance). A rate
  above 30/s logs a startup warning.
- One summary log line per batch with target, calculated start, prepared count,
  first send, completion, elapsed time, sent/skipped/failed counts, starts per
  second, and flood retries.
- Next-class batches deliver in the background, so a slow batch does not block
  scheduling the next class.

### Changed
- Automatic batches are centered on 15 minutes before class or 20:00
  Europe/Chisinau. Each starts half the estimated duration before that target,
  using the recipient count prepared before the wait; if the calculated start
  has already passed, the batch is skipped.
- Class reminders follow class order across dates. A late-evening pass now
  rolls into the following day instead of waiting on a stale current-day slot,
  and a slot with no recipients waits until its target before advancing.
- Recipients are snapshotted before the wait. Eligibility, language, emoji
  preference, group selection, and message text are read again when a send is
  admitted, including after a Telegram flood wait.
- Reminder rendering reuses the fresh user record, so the emoji preference is
  read once per recipient instead of a second settings query.
- Class reminders and tomorrow's schedule use the shared runner. Admin
  broadcasts use it too, so all three respect the same rate, concurrency limit,
  priority rules, and flood pauses. Temporary broadcast media is removed only
  after all workers have stopped.
- Normal replies keep priority over waiting bulk sends and share the same rate
  budget. Actual throughput and arrival times depend on Telegram and other
  delays.

### Fixed
- Automatic database backups reschedule daily at 20:00 Europe/Chisinau, even
  without a bot restart. A failed backup no longer stops later daily attempts.
- A recipient already busy with another send no longer holds the shared queue
  head, so sends to unrelated recipients keep moving.
- Reminder text prepared before a long wait no longer keeps an old language,
  emoji preference, or group selection.

## [0.16.0] - 2026-10-22

### TL;DR
Adds localized schedule shortcuts and makes official PDF checks more responsive.
The main keyboard can refresh itself, `/version` links directly to the latest
PDFs, and checks run on startup and twice daily. No database migration required.

### Added
- Localized `Orar 🌐` / `Schedule 🌐` / `Расписание 🌐` button opens the official
  FCIM full-time schedule page in Telegram's web view.
- `/version` now includes four direct PDF buttons and the last successful check
  time in `Europe/Chisinau`, without seconds.
- Official PDF checks now run after every bot start and at 12:30 and 18:00
  `Europe/Chisinau`. A successful check up to five minutes before a scheduled
  slot counts as fresh.

### Changed
- Schedule-button responses refresh the main keyboard; slash commands leave the
  current keyboard untouched. Group selection now uses the same keyboard builder.
- Pending PDF alerts use distinct keys, so multiple changes on the same day are
  not overwritten.

### Fixed
- Startup failures no longer advance the two-scheduled-failure outage threshold.
- Per-slot database claims prevent duplicate scheduled checks and reduce
  simultaneous startup/scheduled conflicts.

## [0.15.2] - 2026-10-20

### TL;DR
Adds a daily official FCIM schedule watcher and persistent Telegram delivery
status. Reminders and broadcasts now skip accounts Telegram reports as blocked
or deleted, `/stats` shows delivery and eligibility counts, and `/version`
reads cached observations instead of fetching PDFs. Existing databases need the
manual procedure upgrade before this code starts.

### Added
- Daily 18:00 `Europe/Chisinau` check of the official FCIM full-time timetable
  link and its four year PDFs, with no startup fetch, no missed-run catch-up and
  no automatic publication. The first successful scheduled observation seeds
  the baseline silently; change alerts contain the affected year, official link
  and observation time and go only to the configured owner.
- One outage alert after two consecutive failed daily checks per source/year,
  repeat suppression during the same outage, and one recovery notice after an
  alerted outage. State and a retryable notice outbox persist in `app_settings`.
- `settings.delivery_status` with `unknown`, `delivered`, `blocked` and
  `deleted`; successful normal sends, private returns and Telegram stop/restart
  updates maintain it. Temporary failures do not change status or preferences.
- `/stats` all-account delivery-status counts and eligible reminder candidates,
  plus startup validation of the column and the four user-read procedures.

### Changed
- Course reminders and tomorrow schedules re-read each account before sending;
  blocked, deleted, banned, opted-out and invalid-group accounts are excluded.
  Admin broadcasts keep their selected audience but skip known-undeliverable
  accounts.
- `/version` is compact and reads saved observations only: local workbook
  revision versus the official PDF filename revision, with check marks for
  numeric values. Unchecked, interrupted, stale and unavailable observations
  are shown separately instead of being reported as missing schedules.
- Daily database backup recipient comes from the explicit `fcim_owner_id`
  app setting instead of mutable admin-list ordering. Startup now requires
  the MySQL global time zone to be `Europe/Chisinau` and seeds/validates
  `fcim_owner_id` so backups and alerts cannot silently stop.
- Existing databases require `init/upgrade_delivery.sql.template` to expose
  `delivery_status` from the four read procedures before this code starts.
  Fresh installs already include the column.

### Fixed
- Reminder eligibility is checked again immediately before each send, and a
  failed delivery-status write no longer turns a successful Telegram send into
  a retried duplicate.
- Stale or unavailable user caches fail closed for scheduled delivery rather
  than falling back to an uncertain recipient list.
- Watcher observation and notice sending are serialized so a daily check cannot
  race a pending owner alert.

### Removed
- The old landing-page PDF scraper behind `/version`; website data is no longer
  fetched on demand.

## [0.15.1] - 2026-10-07

### TL;DR
Follow-up to 0.15.0. Database restore now fails loudly and keeps the password out of the command line, `/logs` works, `/version` reads the release from the changelog, and repository metadata was cleaned up.

### Added
- CI runs `schedule_parser.test_parser`, which existed but was never executed. Three of its tests run without private fixtures and cover layout resolution.

### Changed
- Tests live in `tests/`. Run them with `python -m unittest discover -s tests -t tests -p 'test_*.py'`.
- `/version` takes the newest release entry from `CHANGELOG.md`, locally or from GitHub, instead of guessing from a commit message. The image keeps `CHANGELOG.md` for this.
- Ignore rules now cover `.env.*`, `*.session-wal`, `*.session-shm`, and the private parser knowledge doc. Removed a duplicate dockerignore entry.
- `requirements.txt` drops the unused `DateTime` pin and pins `numpy`, which is imported directly.
- `/admin_help` and the README admin list match the registered commands.

### Fixed
- `restore_backup` passed the database password on a shell command line and ignored the client exit status, so `/use_backup` reported success after a failed restore. It now runs the MySQL client with `MYSQL_PWD` and the dump on standard input, and reports failure.
- `/logs` opened a file the logger never wrote. It now sends the newest `logs/orarbot_*.log`.
- Emoji migration wording now matches behaviour: existing users stay OFF, new users start ON.

### Removed
- `init/migrate_current_year_activity.sql`, an already-applied one-time script that was unsafe to rerun. Recoverable with `git show 65ae1eb:init/migrate_current_year_activity.sql`.
- The tracked VS Code workspace file.
- Unused imports, commented-out debug lines, and unused GROQ keys in the config template.

## [0.15.0] - 2026-10-07

### TL;DR
Adds optional emoji display and reviewed dean-workbook uploads. Classifications
are saved alongside schedules, database upgrades are manual, and failed backups
are no longer reported as successful. Released through [PR #4](https://github.com/vaniok56/ORAR_UTM_FCIM_BOT/pull/4).

### Added
- `/emoji` with a saved per-user preference and localized preview. It controls
  schedule output, `/hours`, and both reminder types without changing menu/status
  emojis. Existing users initialize OFF through manual migration; new users default ON.
- Structured subject/teacher/room display using workbook-hash-matched classification
  JSON. Lectures use 🎙️; whole-group labs render inline without a book icon.
  Source lab spelling/case is preserved; uncertain entries retain raw text.
- Dean XLSX parsing, optional PDF audit, and per-year review/diff reports before
  publication through `/update_schedule`. Supports Telegram albums, explicit version
  selection, upload expiry, stale-target checks, and rollback of caught publish failures.
- Isolated test Compose configuration, synthetic regression tests, Python 3.11/3.14
  CI checks, and a regular-image smoke test.

### Changed
- `/update_schedule` now accepts dean-layout XLSX, not legacy runtime workbooks.
  Legacy `orarN.xlsx` files still load from `schedules/`; manual replacement requires
  a bot restart. PDF-only and Sunday/seven-day uploads are rejected.
- Startup validates `settings.emoji` instead of creating or altering tables.
  Existing databases require manual preparation before deployment; fresh-install
  SQL includes the new column. Existing `app_settings` must also be provisioned.
- Pinned runtime dependencies/base image, added PDF extraction tooling, and mounted
  production Telegram config read-only. Test/stage configuration and sessions remain separate.
- Reworked operating guide around first run, configuration, updates, and troubleshooting.

### Fixed
- Next-class slot selection avoids repeatedly sending an already-due notification.
- Emoji-preference read failures fall back to raw formatting rather than skipping
  output. The settings screen reports read failure instead of claiming a saved state.
- Backups require successful dump completion and nonempty output, have a bounded
  runtime, and publish `0600` files atomically. Failed dumps preserve existing backups
  and are not sent; dump passwords no longer appear in command arguments.
- Schedule handling tolerates inactive years and rejects malformed or mismatched sidecars.

### Credits
- Thanks to [@Studentul404](https://github.com/Studentul404) for the structured-display
  idea and initial [PR #3](https://github.com/vaniok56/ORAR_UTM_FCIM_BOT/pull/3).
  This release uses a separate implementation with saved classifications.

## [0.14.1] - 2026-09-28

### TL;DR
This update adds admin user-activity statistics and a configurable academic-year base, improves schedule version and group availability handling, and clarifies notification settings.

### Added
- **User Activity** ([`src/handlers/db.py`](./src/handlers/db.py), [`src/script.py`](./src/script.py), [`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Record the last interaction timestamp for recognized private commands, reply-keyboard buttons, and inline callbacks; scheduled messages are not counted.
    - Added admin-only `/activity` with 1-, 7-, and 30-day totals, inactive and never-active counts, plus `/activity [days]` for a custom rolling period.
- **Current Academic Year Setting** ([`init/init.sql.template`](./init/init.sql.template), [`src/handlers/db.py`](./src/handlers/db.py)):
    - Added `app_settings.current_year` (default `27`), validated and loaded once at startup for schedule lookup and admin year statistics.

### Updated
- **Database Schema** ([`init/init.sql.template`](./init/init.sql.template), [`src/handlers/db.py`](./src/handlers/db.py)):
    - Replaced unused `last_cmd` with indexed, nullable `last_interaction_at` and updated migration and user-selection fields.
- **Schedule Versions** ([`src/functions.py`](./src/functions.py), [`src/schedule_groups.py`](./src/schedule_groups.py), [`src/script.py`](./src/script.py)):
    - Normalized numbered and final versions, improved online PDF filename parsing, and distinguish missing local or online schedules in `/version`.
- **Notification Copy** ([`locales/en.json`](./locales/en.json), [`locales/ro.json`](./locales/ro.json), [`locales/ru.json`](./locales/ru.json)):
    - Clarified that notification settings control both 15-minute class reminders and the daily 20:00 tomorrow schedule.

### Fixed
- **Group Selection** ([`src/handlers/group_handlers.py`](./src/handlers/group_handlers.py)):
    - Hide years without loaded groups and reject unavailable specialty selections.
- **Admin Statistics** ([`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Count enabled notifications using stored numeric value `1`.

## [0.14.0] - 2026-08-27

### TL;DR
This release introduces Holiday Mode for pausing notifications during breaks, automated academic year migration (`/auto_migrate`), hot-reloading schedule validation, direct catalog group lookup, major admin broadcast refactoring with media support and cancellation, notification rate pacing, and critical memory/event-listener leak fixes.

### Added
- **Holiday Mode** ([`src/handlers/db.py`](./src/handlers/db.py), [`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py), [`src/script.py`](./src/script.py)):
    - Created `app_settings` key-value table in MySQL for persistent global flags.
    - Added `/holidays` admin toggle command to pause/resume background notification loops without stopping the bot.
- **Academic Year Auto-Migration** ([`src/year_migration.py`](./src/year_migration.py), [`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py), [`src/handlers/db.py`](./src/handlers/db.py)):
    - Implemented `/auto_migrate` to automatically match users' registered groups against loaded schedule groups.
    - Provides a dry-run preview showing updates, correct, unknown, and ambiguous groups before executing a single atomic batch transaction (`db.update_user_years_from_groups`).
- **Live Schedule Validation & Hot Reload** ([`src/functions.py`](./src/functions.py), [`src/schedule_groups.py`](./src/schedule_groups.py), [`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Added `load_schedule_file()` to strictly validate sheet structure, group name regex (`[A-Za-z]+-\d{3}`), duplicate group keys, weekday blocks, and course-time ranges before applying changes.
    - Added `activate_schedule()` to atomically update schedule globals and clear all lookup caches.
    - Updated group selection callbacks in [`src/handlers/group_handlers.py`](./src/handlers/group_handlers.py) to dynamic matching, enabling immediate recognition of new groups upon `/update_schedule` without restarting the process.
- **Direct Catalog Group Lookup & Index Guards** ([`src/functions.py`](./src/functions.py)):
    - `get_schedule_and_groups()` searches loaded memory group catalogs directly across all study years before falling back to year math.
    - Added membership safety guards in `print_day()` and `print_sapt()` to eliminate unhandled `list.index(x): x not in list` exceptions.
- **Admin Broadcast Improvements** ([`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Added `/cancel_message` command to abort in-flight message drafts and clean up downloaded media.
    - Support for media attachments (photos/files) with captions.
    - Background broadcast tasks tracked via `asyncio.Task` references to prevent concurrent duplicate broadcasts.

### Updated
- **Notification Loops & Rate Limiting** ([`src/script.py`](./src/script.py), [`src/functions.py`](./src/functions.py)):
    - Background loops (`send_curr_course_users`, `send_schedule_tomorrow`) dynamically evaluate current timestamp, weekday, and parity on each tick instead of using stale startup arguments.
    - Paced bulk deliveries using `bulk_send_interval` (15 msg/s) and shifted delivery time by `bulk_send_shift_earlier` (1 minute) to avoid Telegram FloodWait rate limits.
- **Container Configuration** ([`docker-compose.yml`](./docker-compose.yml)):
    - Tuned MySQL healthcheck intervals to 10s and retries to 60.
    - Updated restarter schedule to `20:10` and `07:00` with host localtime mount.
- **Documentation & File Tracking** ([`README.md`](./README.md), [`.gitignore`](./.gitignore)):
    - Replaced `/new_year` command reference with `/auto_migrate`.
    - Added `transform*` and `schedule_parser*` to `.gitignore`.

### Fixed
- **Telethon Event Handler Leaks** ([`src/script.py`](./src/script.py), [`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Converted `/start` language selection callback and admin message callbacks to static top-level handlers, eliminating repeated handler registrations and memory leaks.
- **Localization Sync** ([`src/handlers/db.py`](./src/handlers/db.py)):
    - Passed user `lang` column into the MySQL `migrate` stored procedure call during DataFrame save.

### Removed
- **Obsolete `/new_year` Command**:
    - Removed naive `+1` year increment command in favor of `/auto_migrate`.
- **Outdated Locale Limitations** ([`locales/`](./locales/)):
    - Removed outdated notice stating only years 1 and 2 schedules are available from `en.json`, `ro.json`, and `ru.json`.

## [0.13.3] - 2026-03-09

### TL;DR
This release enhances the admin broadcast system with language-based filtering, fixes Excel schedule loading to use the first sheet dynamically, removes the obsolete static `group_lists.py` file, and includes several minor robustness improvements.

### Added
- **Admin Broadcasts — Language Filter** ([`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - When sending a broadcast to groups, admins can now select the target language (Romanian 🇷🇴, Russian 🇷🇺, English 🇬🇧, or All 🌐) via inline buttons before composing the message.
    - The selected language filter is shown in the send confirmation summary.
    - The `send_mess` function now filters `all_users` by the `lang` column when a language filter is active.

### Updated
- **Schedule Loading** ([`src/functions.py`](./src/functions.py)):
    - Excel workbooks are now opened using `wb.sheetnames[0]` (the first sheet by name) instead of the hardcoded `"Table 2"` sheet name.
- **File Tracking** ([`.gitignore`](./.gitignore)):
    - Replaced individual `orar1.xlsx` / `orar2.xlsx` ignore rules with the wildcard `orar*.xlsx`.

### Fixed
- **Admin Broadcasts — Robustness** ([`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Fixed a division-by-zero crash in broadcast progress logging when `total_users` is less than 10, by using `max(1, total_users // 10)` as the chunk size.
    - Fixed `"now"` time comparison to be case-insensitive.
    - Fixed a stray `return`.
- **Database — DataFrame Schema** ([`src/handlers/db.py`](./src/handlers/db.py)):
    - Added the missing `'lang'` column to all fallback empty DataFrame definitions in `get_all_users()` and `get_all_users_with()`.

### Removed
- **Static Group Lists** :
    - Deleted the obsolete `src/group_lists.py` file, which is fully superseded by the `src/dynamic_group_lists.py`.

## [0.13.2] - 2026-03-02

### TL;DR
This release standardizes bot commands by renaming Romanian commands to their English equivalents. It also brings improvements to the Docker configuration to ensure more reliable startup and better build contexts.

### Updated
- **Bot Commands** ([`src/script.py`](./src/script.py), [`src/handlers/group_handlers.py`](./src/handlers/group_handlers.py), [`locales/`](./locales/), [`README.md`](./README.md)):
    - Renamed all Romanian commands to standardized English commands for global consistency:
        - `/azi` -> `/today`
        - `/maine` -> `/tomorrow`
        - `/ore` -> `/hours`
        - `/sapt_curenta` -> `/curr_week`
        - `/sapt_viitoare` -> `/next_week`
        - `/alege_grupa` -> `/choose_gr`
        - `/alege_subgrupa` -> `/choose_subgr`
        - `/donatii` -> `/donations`
    - Reordered the output for the `/help` command.
    - Updated `lang_callback` to send a new localized keyboard as a separate message instead of replacing the old one inline.
- **Docker Configuration** ([`docker-compose.yml`](./docker-compose.yml), [`.dockerignore`](./.dockerignore)):
    - Increased MySQL container healthcheck interval to `5s` and retries to `60` to prevent timeout failures on slower systems.
    - Added `condition: service_healthy` to `orar_bot` dependency on `mysql` to prevent premature startup.
    - Refactored `.dockerignore` to use wildcards `**` (e.g. `**.env`, `**.DS_Store`, etc.) and ensure `Dockerfile`, macOS/Windows system files, and backups are correctly ignored.
- **Documentation** ([`RUN.md`](./RUN.md), [`README.md`](./README.md)):
    - Updated `README.md` to reflect new standardized command aliases and fixed formatting issues.
    - Fixed formatting and markdown block indentation in `RUN.md`.

## [0.13.1] - 2026-02-22

### TL;DR
This release focuses on improving the Docker setup and documentation, fixing database backup automation, and cleaning up database logging.

### Updated
- **Docker Configuration** ([`docker-compose.yml`](./docker-compose.yml)):
    - Removed the hardcoded `user: "1000:1000"` from the MySQL service to prevent permission issues on different host systems.
    - Added `env_file: configs/mysql.env` to the MySQL service to properly load environment variables.
    - Renamed the bot service and image from `orarbot` to `orar_bot` for consistency.
    - Mounted the entire `./src` directory instead of just `./src/dynamic_group_lists.py`.
- **Documentation** ([`RUN.md`](./RUN.md)):
    - Completely overhauled the setup instructions.
- **File Tracking** ([`.gitignore`](./.gitignore)):
    - Updated the ignore rule for `dynamic_group_lists.py` to `/src/dynamic_group_lists.py`.

### Fixed
- **Database Backup Automation** ([`src/script.py`](./src/script.py)):
    - Added a check in `backup_database()` if admins exist before attempting to send backup files.
- **Database Logging** ([`src/handlers/db.py`](./src/handlers/db.py)):
    - Removed unnecessary "No users found" info logs from `get_all_users_with` and `get_all_users_without`.

## [0.13.0] - 2026-02-22

### TL;DR
This release introduces full localization support (Romanian, Russian, English), allowing users to choose their preferred language. It also includes database updates to store language preferences, enhancements to admin statistics to track language usage, and fixes for user data caching.

### Added
- **Localization System** ([`src/localization.py`](./src/localization.py), [`locales/`](./locales/)):
    - Implemented a new localization module to handle multi-language support.
    - Added translation files for English (`en.json`), Romanian (`ro.json`), and Russian (`ru.json`).
    - Added a new `/language` command for users to switch their preferred language.
    - The `/start` command now prompts new users to select their language before proceeding.
- **Database Updates** ([`init/init.sql.template`](./init/init.sql.template)):
    - Added a `lang` column to the `settings` table to store user language preferences.
    - Updated stored procedures (`migrate`, `get_all_users`, `select_all_user_data`, etc.) to include the new `lang` field.

### Updated
- **Bot Commands & Handlers** ([`src/script.py`](./src/script.py), [`src/handlers/group_handlers.py`](./src/handlers/group_handlers.py), [`src/functions.py`](./src/functions.py)):
    - Refactored all user-facing messages, keyboards, and notifications to use the new localization system.
    - Keyboard buttons (`bot_kb`, `start_kb`) are now generated dynamically per language (`build_bot_kb`, `build_start_kb`).
    - Updated schedule formatting functions (`print_day`, `print_daily`, `print_next_course`, `print_sapt`) to support localized weekday names and labels.
    - Background tasks (`prepare_next_courses`, `send_schedule_tomorrow`, `send_notification`) now fetch and use the user's preferred language for notifications.
    - The `/donatii` command now includes a "Buy me a coffee" inline button with a URL.
- **Admin Statistics** ([`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - The `/stats` command now tracks and displays the distribution of users across different languages (Romanian, Russian, English).
- **File Tracking** ([`.gitignore`](./.gitignore)):
    - Stopped tracking `src/dynamic_group_lists.py` in version control.

### Fixed
- **Database Caching** ([`src/handlers/db.py`](./src/handlers/db.py)):
    - Fixed an issue where the user data cache was not being properly refreshed after calling `update_user_field` by explicitly calling `locate_field` to refresh the cache.

## [0.12.3] - 2026-01-27

### TL;DR
This release improves logging robustness, optimizes broadcast messaging by uploading media only once, enhances schedule version parsing from the website, and cleans up error reporting for notifications.

### Updated
- **Logging & Paths** ([`src/functions.py`](./src/functions.py)):
    - Improved log directory resolution to correctly locate the project root relative to the source file.
    - Added fallbacks for log directory creation and file handling to prevent crashes on permission errors.
    - Updated `write_groups_to_json` to correctly resolve the path for `dynamic_group_lists.py` and skip writing if no groups are loaded.
- **Schedule Parsing** ([`src/functions.py`](./src/functions.py)):
    - Enhanced `get_online_schedule_versions` to more robustly locate the correct table row on the FCIM website (`Orar Semestrul de`).
    - Updated filename regex to handle more variations in schedule filenames (e.g., lowercase roman numerals, extra dates).
- **Admin Tools** ([`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Optimized `/message` broadcast: media is now uploaded once and reused for all recipients, significantly speeding up large broadcasts.
    - Added progress logging and summary statistics (sent/errors) for broadcasts.
    - Added error handling to `/debug_next` to prevent crashes.
- **Notifications** ([`src/script.py`](./src/script.py)):
    - Reduced log noise in `prepare_next_courses` by aggregating error counts instead of logging each failure individually.

### Fixed
- **Admin Handlers** ([`src/handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Fixed an issue in `user_status_management` where cleaning up the waiting state could raise a KeyError.

## [0.12.2] - 2026-01-23

### TL;DR
This release enhances the schedule versioning system to support "final" versions, introduces a contributors role for managing schedules without full admin access, and updates the bot's startup sequence.

### Added
- **Contributors System** ([`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - New `/contrib` command to list authorized contributors.
    - New `/edit_contrib` command (Main Admin only) to add/remove contributors and assign them permissions for specific academic years.
    - Contributors can now use `/update_schedule` for their assigned years.
    - Mounted `contributors.csv` in `docker-compose.yml` to persist contributor data.

### Updated
- **Schedule Versioning** ([`functions.py`](./src/functions.py), [`script.py`](./src/script.py)):
    - Optimized `/version` command to correctly display and compare "final" schedule versions (filenames without numbers) alongside numbered versions (e.g., "v12").
    - Improved parsing logic in `get_online_schedule_versions` and `get_local_schedule_versions` to handle various data types (floats, strings) and filenames.
- **Bot Startup** ([`script.py`](./src/script.py)):
    - Refactored entry point to use `asyncio.run(main())` because python 3.11+ deprecates `get_event_loop()`.
- **Admin Rate Limiting** ([`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Removed rate limit checks for admin commands to ensure smoother administration.

### Fixed
- **Docker**: Removed `*.csv` from `.dockerignore` and added volume mapping for `contributors.csv`.

## [0.12.1] - 2025-09-27

### TL;DR
Patch release with configurations path fixes, small robustness improvements to schedule parsing and database handling, and documentation updates.

### Added
- Added repository templates and configuration under `configs/` (`config.ini.template`, `mysql.env.template`, `my.cnf`) to centralize configuration files.

### Updated
- Packages versions in `requirements.txt`. Tested for stability.
- Docker & compose (`Dockerfile`, `docker-compose.yml`): simplified docker-cli base image, fixed mounted config paths to `configs/`, and improved healthcheck timing.
- Script & config paths (`script.py`, `RUN.md`): updated to read `configs/config.ini` and reference `configs/mysql.env` for consistent file locations.
- Database connection handling (`handlers/db.py`): improved connection-pool initialization, explicit port usage, unique pool naming, and more robust stored-procedure result processing when preloading users.

### Fixed
- Corrected stored-procedure result processing to avoid unread-result errors when preloading user cache (`handlers/db.py`).
- Minor parsing and type-conversion fixes to prevent crashes when Excel cells contain NaN or unexpected types (`functions.py`).

## [0.12.0] - 2025-09-11

### TL;DR
This release introduces a major feature: automatic schedule update checking. The bot now monitors the official FCIM website for new schedule versions and notifies admins if local files are outdated. The `/version` command has been enhanced to show a side-by-side comparison of local and online schedule versions. Additionally, the project structure has been cleaned up by moving schedule files into a dedicated `schedules` directory.

### Added
- **Schedule Update Checker** ([`functions.py`](./src/functions.py), [`script.py`](./src/script.py)):
    - The bot now fetches schedule version numbers from the FCIM website by running the command `/version`. 
    - It compares online versions with the versions of the local `orar*.xlsx` files.
- **Dynamic Schedule Loading & Updating** ([`functions.py`](./src/functions.py), [`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Added a function to process and reload schedule files dynamically.
    - Introduced a new `/update_schedule` command for admins to upload new schedule files directly to the bot.
    - Caches are now cleared automatically when a new schedule file is processed.

### Updated
- **`/version` Command** ([`script.py`](./src/script.py)):
    - The command output now includes a detailed comparison of local versus online schedule versions for each academic year, making it easy to see what's current.
- **File Structure**:
    - All schedule Excel files (`orar*.xlsx`) have been moved from the root directory to the [`schedules/`](./schedules/) directory for better organization.
    - Code in [`functions.py`](./src/functions.py) has been updated to reflect the new file paths.
- **Documentation** ([`RUN.md`](./RUN.md)): Completely rewritten to provide a comprehensive, step-by-step guide for setup, configuration, and management.
- **Docker & Git** ([`.dockerignore`](./.dockerignore), [`.gitignore`](./.gitignore)): Updated to align with the new file structure and improve build context.

### Removed
- **Obsolete Files**:
    - Removed the old, unused `migrate.py` script.
    - Deleted `orar1.xlsx` and `orar2.xlsx` from the root directory, as they are now managed in the `schedules/` directory. Now only the example schedule is keeped in repository.

### Fixed
- **Admin Commands** ([`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)):
    - Refactored user management commands (`/ban`, `/unban`, `/admin`) for improved reliability and code structure.
    - Replaced hardcoded main admin ID with a dedicated constant.

## [0.11.2] - 2025-09-04

### TL;DR
This update enhances logging, refines the Docker environment, and improves the user experience for group selection. Key changes include moving to date-stamped log files in a dedicated `logs` directory, adding a MySQL configuration file for timezone and performance, and streamlining the initial bot interaction flow.

### Added
- [`my.cnf`](./configs/my.cnf): New MySQL configuration file to set the timezone, optimize performance, and disable binary logging.
- [`sessions/.gitkeep`](./sessions/.gitkeep): Added to ensure the `sessions` directory is tracked by Git.

### Updated
- Logging ([`functions.py`](./src/functions.py)):
    - Logs are now stored in the `logs/` directory with date-stamped filenames (e.g., `orarbot_04_09_25.log`).
    - The application ensures the `logs` directory exists at startup.
- Docker ([`docker-compose.yml`](./docker-compose.yml)):
    - Set the timezone for the MySQL container to `Europe/Chisinau`.
    - Mounted the new `logs/` directory into the `orarbot` container instead of a single log file.
    - Added `PYTHONUNBUFFERED=1` to the bot's environment for better log output.
- Group Selection Flow ([`handlers/group_handlers.py`](./src/handlers/group_handlers.py), [`script.py`](./src/script.py)):
    - The `/start` command now presents a cleaner initial interface, prompting users to select their group immediately.
    - The group selection process (`/alege_grupa`) now feels smoother, clearing old buttons and showing the main keyboard upon completion.
- Code Refinements ([`functions.py`](./src/functions.py)):
    - Minor improvements to schedule and group constant definitions for better readability.

### Fixed
- Group Selection ([`handlers/group_handlers.py`](./src/handlers/group_handlers.py)): Fixed a bug where the wrong button variable was used when displaying the group selection menu.
- [`.gitignore`](./.gitignore): Adjusted to correctly handle session files and no longer ignore `.cnf` files.

## [0.11.1] - 2025-09-03

### TL;DR
This update focuses on improving Docker setup robustness, database connection stability, and adding comprehensive setup documentation. Key changes include adding a `RUN.md` guide, a SQL initialization template, and refining the Docker configuration for better reliability.

### Added
- [`RUN.md`](./RUN.md): A new comprehensive guide on how to set up and run the bot using Docker.
- [`init/init.sql.template`](./init/init.sql.template): A template for database initialization to simplify first-time setup.

### Updated
- [`docker-compose.yml`](./docker-compose.yml):
    - Set a fixed `user` for the MySQL service to avoid permission issues.
    - Set `restart: always` for the `restarter` service to ensure it always comes back online.
- [`handlers/db.py`](./src/handlers/db.py): Explicitly defined the MySQL port in connection settings and backup/restore commands for more reliable connections.
- [`.gitignore`](./.gitignore): Now ignores specific shell scripts (`*.sh`) and only the `init.sql` file instead of the whole directory.

### Fixed
- [`script.py`](./src/script.py): Removed an unnecessary `keep_network_alive` task.
- [`functions.py`](./src/functions.py): Added a `try-except` block to handle potential errors when converting `subgrupa` to an integer, preventing crashes.

## [0.11.0] - 2025-09-01

### TL;DR
Refactored schedule and group handling to be fully dynamic, generating group lists from Excel files at startup. Introduced dynamic versioning via the GitHub API. Added new admin commands for restoring backups (`/use_backup`) and advancing user academic years (`/new_year`).

### Added
- `dynamic_group_lists.py` to store group information generated at runtime from schedule files.
- `/use_backup` admin command to restore the database from a selection of recent backups in [`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py).
- `/new_year` admin command to increment the academic year for all users in [`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py).
- `requests` library to [`requirements.txt`](./requirements.txt) for making GitHub API calls.
- `backups/` directory to [`.gitignore`](./.gitignore).

### Updated
- Refactored schedule data loading in [`functions.py`](./src/functions.py) to be dynamic, removing hardcoded file paths and adapting to available `orar*.xlsx` files.
- The bot now automatically generates group selection menus from schedule Excel files on startup ([`functions.py`](./src/functions.py), [`script.py`](./src/script.py)).
- The `/version` command now dynamically fetches the version and last update date from the latest GitHub commit ([`functions.py`](./src/functions.py), [`script.py`](./src/script.py)).
- Database backups are now stored in the `/backups/` directory with a full timestamp and are no longer deleted after being sent ([`script.py`](./src/script.py), [`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py)).
- [`docker-compose.yml`](./docker-compose.yml) to mount the `backups` and `dynamic_group_lists.py` files.
- [`.dockerignore`](./.dockerignore) and [`.gitignore`](./.gitignore) for better file management and to include new backup/volume paths.
- [`README.md`](./README.md) and `/admin_help` command to include the new admin commands.
- `/start` message in [`script.py`](./src/script.py) to clarify that only 1st and 2nd-year schedules are currently available.

### Fixed
- Added error handling in [`handlers/group_handlers.py`](./src/handlers/group_handlers.py) for the year selection callback to prevent crashes if a selected year's schedule is not available.

## [0.10.4] - 2025-05-07

### TL;DR
Fixed several `CallbackQuery` handlers to use specific patterns, improving reliability and preventing unintended triggers. Added MySQL config file mounting in Docker and ignored it in git. Minor improvements to start and contact messages.

### Fixed
- Corrected `CallbackQuery` patterns in [`handlers/group_handlers.py`](./src/handlers/group_handlers.py) for year, specialty, group, and subgroup selection to use specific checks instead of generic handlers.
- Corrected `CallbackQuery` patterns in [`handlers/admin_handlers.py`](./src/handlers/admin_handlers.py) for the custom message feature (`/message`) confirmation steps.
- Corrected notification button data in `group_callback` in [`handlers/group_handlers.py`](./src/handlers/group_handlers.py) to use `b"noti_on"`/`b"noti_off"`.
- Corrected `CallbackQuery` pattern for notification preference handler (`notiff`) in [`script.py`](./src/script.py).

### Updated
- Added `*.cnf` to [`.gitignore`](./.gitignore) to ignore MySQL config files.
- Mounted `my.cnf` into the MySQL container in [`docker-compose.yml`](./docker-compose.yml).
- Improved `/start` message in [`script.py`](./src/script.py) to include the user's first name, disable link preview and warn users about not all schedules implemented.
- Removed unnecessary `link_preview=False` from `/contacts` message in [`script.py`](./src/script.py).

## [0.10.3] - 2025-04-30

### TL;DR
Fixed subgroup schedule display, database stored procedure handling, and background notification task logic. Improved database connection pooling and caching.

### Fixed
- Corrected schedule display for subgroup 1 when a course is split between subgroups in [`functions.py`](./src/functions.py).
- Resolved potential "unread result" errors by correctly handling stored procedure results in database functions in [`handlers/db.py`](./src/handlers/db.py).
- Fixed logic error in the background task for sending current course notifications (`send_curr_course_users`) in [`script.py`](./src/script.py).
- Improved reliability and logic of the background task for sending tomorrow's schedule notifications (`send_schedule_tomorrow`) in [`script.py`](./src/script.py).

### Updated
- Enhanced MySQL connection pool management (increased size, unique names, reinitialization on errors) for better stability and performance in [`handlers/db.py`](./src/handlers/db.py).
- Improved user data caching strategy, including preloading and fallback mechanisms during database issues in [`handlers/db.py`](./src/handlers/db.py).

## [0.10.2] - 2025-04-28

### TL;DR
Refactored group selection logic to use temporary storage, improving reliability. Fixed database functions for user count and existence checks. Corrected admin ID usage in background tasks and fixed notification logic. Updated version command and removed minor logging.

### Updated
- Refactored group selection flow in [`handlers/group_handlers.py`](./src/handlers/group_handlers.py) to use a temporary dictionary (`temp_selection`) for storing year and specialty choices before final database update.
- Ensured `backup_database` and `keep_network_alive` in [`script.py`](./src/script.py) use dynamically fetched admin IDs.
- Updated `/version` command in [`script.py`](./src/script.py) with the current version `0.10.2` and date `28-04-2025`.

### Fixed
- Corrected `get_user_count` in [`handlers/db.py`](./src/handlers/db.py) to properly retrieve and return the user count by processing all result sets.
- Corrected `is_user_exists` in [`handlers/db.py`](./src/handlers/db.py) to correctly check the cache first before querying the database.
- Corrected notification check in `send_notification` in [`script.py`](./src/script.py) to use `noti == 1` instead of `noti != 'on'`.
- Added missing log entry after successfully sending a notification in `send_notification` in [`script.py`](./src/script.py).

### Removed
- Removed some redundant debug logging calls from `update_user_field` and `locate_field` in [`handlers/db.py`](./src/handlers/db.py).

## [0.10.1] - 2025-04-27

### TL;DR
Improved new user onboarding with an inline group selection button. Optimized Docker builds and fixed `docker-compose` configurations. Adjusted rate limits, fixed notification logic, and resolved database admin retrieval issues. Added typing indicators for better UX.

### Removed
- Some commented-out code

### Added
- Callback handler for inline "Select Group" button on `/start` for new users.
- `.dockerignore` file to exclude unnecessary files from the Docker image.
- Added `SetTypingRequest` calls in several command handlers to show a "typing..." status

### Updated
- Optimized Dockerfile build process to leverage layer caching for requirements.
- Reduced `MAX_MESSAGES_PER_MINUTE` from 10 to 5.
- Modified `/start` command flow for new users to use an inline button instead of sending a command message.
- Added notifications and subgroup selection prompt that appears after a user changes their group
- Moved imports and variables for `is_rate_limited` to top
- `keep_network_alive` now calls Telethon to keep the its session active
- Admin lists are initialized just from db

### Fixed
- Fixed `get_admins` function in `handlers/db.py` to correctly parse results.
- Fixed scheduled tomorrow notification
- `docker-compose.yml` updated the container name targeted by the restarter, adjusted the restart times
- Changed volume paths in `docker-compose.yml` from absolute to relative.

## [0.10.0] - 2025-04-16

### Removed
- Games feature

### Added
- This changelog file (`CHANGELOG.md`)
- MySQL database integration for storing user and schedule data
- Migration script/process from `.csv` to MySQL
- User data caching mechanism
- VS Code workspace file (`*.code-workspace`)
- `.gitignore` file for better repository management

### Updated
- Updated Python version and package requirements in `requirements.txt`
- Refactored codebase to utilize MySQL for all data operations
- Enhanced logging output with colored level names
