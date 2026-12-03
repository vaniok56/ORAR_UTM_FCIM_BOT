# 📅 ORAR_UTM_FCIM_BOT

[![Telegram Bot](https://img.shields.io/badge/Orar_UTM-bot-blue?logo=telegram)](https://t.me/orar_utm_fcim_bot)
[![Contacts](https://img.shields.io/badge/Contacts-gray?logo=telegram)](https://t.me/vaniok56)

ORAR_UTM_FCIM_BOT is a Telegram bot made for UTM students to simplify access to their class schedules.

Supports Romanian, Russian, and English. See the [release notes](CHANGELOG.md)
for the latest changes and [RUN.md](RUN.md) for installation and upgrades.

## 📋 Table of Contents
- [✨ Features](#-features)
  - [🎛️ Keyboard Buttons](#️-keyboard-buttons)
  - [🔔 Notifications](#-notifications)
- [📖 Usage Guide](#-usage-guide)
  - [Getting Started](#getting-started)
  - [Common Commands](#common-commands)
- [📜 Changelog](CHANGELOG.md)
- [💻 Run](RUN.md)
- [📄 License](#-license)

## ✨ Features

### 🎛️ Keyboard Buttons

Use these buttons to instantly access different parts of your schedule:

<img src="imgs/orar-main-keyboard.png" alt="Main keyboard" width="450">

- **Orar 📅** - Open the interactive schedule with day tabs, `«`/`»` week navigation, and `Azi`.
- **Setări ⚙️** - Change group, subgroup, language, or notifications.
- **SIMU📚** - Quick access to the student portal.
- **Web 🌐** - Open the web schedule.

### 🔔 Notifications

Enable notifications at the start or from `/settings` to receive:

- **Next class alert**: A notification around 15 minutes before your next class (according to your subgroup, if you chose one), showing:
  - Pair number and time
  - 🎙️/📖/🌕 icon and class name
  - Cabinet and professor

<img src="imgs/next_course.png" alt="Next-class reminder" width="350">

- **Next day alert**: Around 20:00, the bot sends the following day's full card with the same day/week buttons. A fresh late start is skipped, and a restart after 20:00 sends nothing. A process that is already running still sends if it reaches the send point.

Times use Europe/Chisinau. Each automatic batch is centered on its target time:
the bot estimates its duration from the prepared recipient count and begins half
that estimate early. Class batches follow class order. Arrivals vary, and if the
calculated start has passed when preparation finishes or the bot starts, that
class batch is skipped. A fresh late tomorrow start is skipped instead. Both alert types
respect the notification toggle in `/settings`, and administrators can pause them with Holiday
Mode. Recipients are snapshotted before waiting and checked again before sending;
new opt-ins after the snapshot may miss that batch. Language is read again when
each reminder is ready to send, including after a flood wait.

`src/bulk_delivery.py` sets the shared pacing target (`BULK_SEND_RATE`, default
25 send starts/second) and the bulk concurrency limit (6). Normal replies share
the rate budget and take priority over waiting bulk sends. Admin `/message`
campaigns also share it, but their scheduled time remains the start time. Rates
above 30/s are allowed with a startup warning; Telegram flood waits and other
delays can reduce actual throughput. Changing these constants requires a restart.


## 📖 Usage Guide

### Getting Started
1. Start the bot by sending `/start`
2. Choose your group with the `Alege grupa 🎓` reply button
3. Open `/settings` to change group, subgroup, language, or notifications

### Common Commands

#### General Commands
- `/start` - Initialize the bot and choose notifications
- `/settings` - Change group, subgroup, language, and notifications
- `/help` - Display available commands
- `/contacts` - Get developer contact info
- `/version` - Compare local/published schedule versions and show repository version/date information
- `/donations` - Donation information

#### Schedule Commands
- `/orar` - Interactive schedule with day tabs, `«`/`»` week navigation, `Azi`, and week parity (`Pară`/`Impară`). A static profile carrier (`group · subgroup · year`) carries the reply keyboard; the card below updates.
- `/hours` - Schedule of hours (class periods + breaks, with break icons)

<img src="imgs/orar-schedule-card.png" alt="Orar schedule card" width="450">

The old `/today`, `/tomorrow`, `/curr_week`, and `/next_week` commands are
removed. Old reply-keyboard labels still open `/orar`.

#### Settings Commands
- `/settings` - Group, subgroup, language, and notification toggle

<img src="imgs/orar-settings-card.png" alt="Settings card" width="450">

The old `/choose_gr`, `/choose_subgr`, `/language`, `/notifon`, and
`/notifoff` commands were replaced by `/settings`. The `Alege grupa 🎓`
reply button still starts group selection during onboarding.

#### Admin Commands
- `/admin_help` - Display admin commands
- `/stats` - View usage statistics
- `/activity [days]` - View recent user activity
- `/backup` - Manual database backup (owner only)
- `/use_backup` - Choose a database backup to restore (owner only)
- `/cancel_restore` - Cancel a pending database restore (owner only)
- `/debug_next` - Print the next course for debugging
- `/logs` - Send the latest log file
- `/auto_migrate` - Match users' academic years to loaded schedule groups
- `/message` - Send or queue a message to users
- `/cancel_message` - Cancel current message draft
- `/queue` - View or cancel waiting broadcasts
- `/holidays` - Pause/resume scheduled notifications
- `/update_schedule` - Review and publish dean XLSX schedules, with optional PDF audit
- `/contrib` - List schedule contributors
- `/edit_contrib` - Manage contributors (owner only)
- `/admin` - Grant admin rights to a user
- `/unadmin` - Remove admin rights
- `/list_admin` - List admins
- `/ban` - Ban a user
- `/unban` - Unban a user
- `/list_ban` - List banned users

Schedule contributors can upload only their assigned study years. Uploads publish
only after review and confirmation; they do not change the active schedule on receipt.
Legacy runtime XLSX files are not accepted by this upload workflow. See
[upload instructions](RUN.md#uploading-schedules) and
[manual replacement](RUN.md#replacing-runtime-workbooks-manually).

Database restoration and year migration can change user data. Review their
confirmation/preview and keep a verified backup before proceeding.

## 📄 License

This project is available as open source under the terms of the MIT License.
