import asyncio
import pandas as pd
import datetime
import pytz
import os
import glob
import hashlib
import shutil
import tempfile
import secrets
import copy
import re
from pathlib import Path

from telethon import events
from telethon.errors import MessageNotModifiedError
from telethon.tl.custom import Button

import handlers.db as db
import functions as runtime
from functions import activate_schedule, button_grid, send_logs, print_next_course, format_id, load_schedule_file, write_groups_to_json, hours, week_days
from course_classification import classification_counts, sidecar_path
from schedule_ingest import MAX_XLSX_BYTES, MAX_PDF_BYTES, UploadReject, compare_versions, inspect_pdf, inspect_xlsx, parse_version, pdf_version, prepare_upload, schedule_diff, write_diff_csv
from year_migration import plan_year_migration
from bulk_delivery import run_bulk
from localization import get_text

moldova_tz = pytz.timezone('Europe/Chisinau')
MAX_BROADCASTS = 4
# Keep in sync with the ORAR restarter in docker-compose.yml.
RESTART_TIMES = (datetime.time(7), datetime.time(20, 10))
RESTART_BUFFER = datetime.timedelta(minutes=2)

main_admin = "U500303890"  # Your user ID here as string
contributors_df = pd.read_csv('contributors.csv')


def now_local():
    return datetime.datetime.now(moldova_tz)


def parse_broadcast_target(value, now):
    if value.strip().lower() == "now":
        return None
    wall = datetime.datetime.strptime(value.strip(), "%H:%M").time()
    return moldova_tz.localize(datetime.datetime.combine(now.date(), wall), is_dst=None)


def broadcast_schedule_error(target, now):
    if target is not None and (target.date() != now.date() or target <= now):
        return "That time has passed. Enter a later time today, or Now."
    for clock in RESTART_TIMES:
        restart = moldova_tz.localize(datetime.datetime.combine(now.date(), clock), is_dst=None)
        if restart <= now < restart + datetime.timedelta(minutes=1):
            return f"Bot restart at {restart:%H:%M}. Try again after this minute."
        if now < restart:
            cutoff = restart - RESTART_BUFFER
            if (now if target is None else target) > cutoff:
                return f"Bot restarts at {restart:%H:%M}; latest time you can book is {cutoff:%H:%M}."
            break
    return None  # After the evening restart, today's times can't cross tomorrow's 07:00.


async def update_batch_status(client, state, chat_id, text):
    """Keep one live status message per upload batch.

    Bulk uploads must not append a new message per file, so the first status
    message is edited from then on. If it is no longer editable (deleted, too
    old, or gone) a fresh one is sent and remembered.
    """
    token = state["token"]
    buttons = [[Button.inline("Review uploads", f"upload_review_{token}".encode()),
                Button.inline("Cancel", f"cancel_update_schedule_{token}".encode())]]
    message = state.get("status_message")
    if message is not None:
        try:
            await message.edit(text, buttons=buttons)
            return message
        except MessageNotModifiedError:
            return message
        except Exception as error:
            send_logs(f"Batch status message not editable: {error}", "warning")
            state["status_message"] = None
    state["status_message"] = await client.send_message(chat_id, text, buttons=buttons)
    return state["status_message"]


def batch_progress_line(state):
    return ", ".join(f"Year {year}: {'XLSX ' if item.get('xlsx') else ''}{'PDF' if item.get('pdf') else ''}".strip()
                     for year, item in sorted(state["years"].items())) or "no files staged yet"


UPLOAD_STAGE_ROOT = Path("schedules/.uploads")
UPLOAD_MAX_AGE_SECONDS = 1800


def target_fingerprint(path):
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def capture_runtime(year, specialties, group_list):
    return {"sheet": getattr(runtime, f"schedule{year}"),
            "groups": list(getattr(runtime, f"groups{year}")),
            "classes": runtime.classifications_by_schedule.copy(),
            "specialties": copy.deepcopy(specialties), "group_list": copy.deepcopy(group_list)}


def restore_runtime(year, snapshot, specialties, group_list):
    setattr(runtime, f"schedule{year}", snapshot["sheet"])
    setattr(runtime, f"groups{year}", snapshot["groups"])
    runtime.classifications_by_schedule.clear()
    runtime.classifications_by_schedule.update(snapshot["classes"])
    specialties.clear()
    specialties.update(snapshot["specialties"])
    group_list.clear()
    group_list.update(snapshot["group_list"])
    runtime.clear_schedule_caches()


def purge_stale_stages(root=UPLOAD_STAGE_ROOT):
    """Drop staging left by batches that a restart already killed. Active batches keep a fresh mtime."""
    cutoff = datetime.datetime.now().timestamp() - UPLOAD_MAX_AGE_SECONDS
    for path in root.glob("*"):
        if path.is_dir() and path.stat().st_mtime < cutoff:
            shutil.rmtree(path, ignore_errors=True)



def register_admin_handlers(client, admins1, admins2, specialties, group_list):
    draft = {}
    waiting = []
    active = None
    worker = None
    wake = asyncio.Event()
    pending_auto_migrations = {}

    recipient_names = {
        1: "Myself",
        2: "TI-241",
        3: "Notifon users",
        4: "A user",
        5: "All users",
        6: "Year 1",
        7: "Year 2",
        8: "Year 3",
        9: "Year 4",
    }
    language_recipients = {1, 3, 5, 6, 7, 8, 9}

    def remove_media(path):
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError as error:
                send_logs(f"Could not remove broadcast attachment: {error}", "warning")

    def clear_draft():
        nonlocal draft
        remove_media(draft.get("media_path"))
        draft = {}

    def occupied_slots():
        return len(waiting) + (active is not None)

    def queue_view():
        lines = [f"Slots used: {occupied_slots()}/{MAX_BROADCASTS} "
                 f"({int(active is not None)} sending, {len(waiting)} waiting)"]
        buttons = []
        for entry in sorted(waiting, key=lambda job: job["target"]):
            campaign = entry["campaign"]
            when = f"{entry['target']:%H:%M}"
            recipient = recipient_names[campaign["recipient"]]
            if campaign["user_id"]:
                recipient += f" {campaign['user_id']}"
            preview = " ".join(campaign["text"].split())[:40]
            media = " [attachment]" if campaign.get("media_path") else ""
            lines.append(f"{len(buttons) + 1}. {when} → {recipient}{media}: {preview}")
            buttons.append([Button.inline(f"Cancel {len(buttons) + 1} ({when})",
                                          f"bq_cancel:{entry['id']}".encode())])
        buttons.append([Button.inline("Close", b"bq_close")])
        return "\n".join(lines), buttons

    @client.on(events.NewMessage(pattern=r"^/queue$"))
    async def queue_command(event):
        if not event.is_private or format_id(event.sender_id) != main_admin:
            return
        text, buttons = queue_view()
        await event.reply(text, buttons=buttons, parse_mode=None, link_preview=False)

    @client.on(events.CallbackQuery(pattern=rb"^bq_cancel:([0-9a-f]{24})$"))
    async def cancel_queued(event):
        if not event.is_private or format_id(event.sender_id) != main_admin:
            return
        job_id = event.pattern_match.group(1).decode()
        entry = next((job for job in waiting if job["id"] == job_id), None)
        if entry is None:
            await event.answer("That message is no longer waiting.", alert=True)
            return
        waiting.remove(entry)
        wake.set()
        remove_media(entry["campaign"].get("media_path"))
        send_logs(f"Admin broadcast {job_id} cancelled", "info")
        text, buttons = queue_view()
        await event.edit(text, buttons=buttons, parse_mode=None, link_preview=False)

    @client.on(events.CallbackQuery(pattern=rb"^bq_close$"))
    async def close_queue(event):
        if not event.is_private or format_id(event.sender_id) != main_admin:
            return
        message = await event.get_message()
        if message is None:
            await event.answer("This queue view is gone.")
            return
        try:
            await event.edit(message.raw_text, buttons=None, parse_mode=None, link_preview=False)
        except MessageNotModifiedError:
            pass

    @client.on(events.NewMessage(pattern=r'^/cancel_message$'))
    async def cancel_message(event):
        if format_id(event.sender_id) != main_admin:
            return
        if not draft:
            await client.send_message(event.sender_id, "No active message draft. Use /queue for waiting messages.")
            return

        clear_draft()
        await client.send_message(event.sender_id, "Message draft canceled.")

    #/admin_help admin
    @client.on(events.NewMessage(pattern=r'^/admin_help$'))
    async def admin_help(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) not in admins1 and format_id(SENDER) not in admins2:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        text = "Admin commands:\n\n"
        text += "/stats - show statistics\n\n"
        text += "/activity [days] - show user activity\n\n"
        text += "/backup - manual database backup\n\n"
        text += "/use_backup - restore database from backup\n"
        text += "/cancel_restore - cancel a pending database restore\n\n"
        if format_id(SENDER) == main_admin:
            text += "/message - send or schedule a broadcast\n"
            text += "/cancel_message - cancel the current message draft\n"
            text += "/queue - view or cancel waiting broadcasts\n\n"
        text += "/debug_next - debug print next course\n\n"
        text += "/logs - send the latest log file\n\n"
        text += "/auto_migrate - match user years to schedule groups\n\n"
        text += "Change user status:\n"
        text += "/ban - ban a user\n"
        text += "/unban - unban a user\n"
        text += "/list_ban - show banned users\n\n"
        text += "/admin - add a user as admin\n"
        text += "/unadmin - remove admin privileges\n"
        text += "/list_admin - show admin users\n\n"
        text += "/contrib - show contributors\n\n"
        text += "/edit_contrib - edit contributors\n\n"
        text += "/update_schedule - update schedule from file\n\n"
        text += "/holidays - toggle holiday mode (pauses scheduled notifications)\n\n"
        await client.send_message(SENDER, text, parse_mode="HTML")
        send_logs(format_id(SENDER) + " - /admin_help", 'info')
        return
    
    #/stats admin
    @client.on(events.NewMessage(pattern=r'^/stats$'))
    async def statsss(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) not in admins1 and format_id(SENDER) not in admins2:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            send_logs(format_id(SENDER) + " - /stats - no acces", "info")
            return
        
        users_with_groups = db.get_all_users_without('group_n', 'none')
        
        group_counts = users_with_groups['group_n'].value_counts().to_dict()
        
        groups_by_year = {}
        categorized_groups = set()
        
        for group_name, count in group_counts.items():
            try:
                #TI-241 -> 24)
                year = int(group_name[-3:-1])
                
                if year not in groups_by_year:
                    groups_by_year[year] = {}
                
                groups_by_year[year][group_name] = count
                categorized_groups.add(group_name)
            except (ValueError, IndexError):
                pass
        
        text = "📊 Stats:\n\n"
        for year in sorted(groups_by_year.keys(), reverse=True):
            text += (f"🎓 Year {db.get_current_year()-year}")
            sorted_groups = sorted(groups_by_year[year].items(), key=lambda x: (-x[1], x[0]))
            text += f" - {len(sorted_groups)} groups, {sum(count for group, count in sorted_groups)} users\n"

            for group, count in sorted_groups:
                text += f"  • {group}: {count} users\n"
            text += "\n"
        
        other_groups = {g: c for g, c in group_counts.items() if g not in categorized_groups}
        
        if other_groups:
            text += "📋 Other groups:\n"
            for group, count in sorted(other_groups.items(), key=lambda x: (-x[1], x[0])):
                text += f"  • {group}: {count} users\n"
            text += "\n"
        
        total_users = db.get_user_count()
        users_with_groups_count = len(users_with_groups)
        users_with_notifications = len(db.get_all_users_with('noti', 1))
        users_with_subgroups = len(db.get_all_users_without('subgrupa', 0))

        lang_ro = len(db.get_all_users_with('lang', 'ro'))
        lang_ru = len(db.get_all_users_with('lang', 'ru'))
        lang_en = len(db.get_all_users_with('lang', 'en'))
        
        text += f"📈 Summary:\n"
        text += f"  • Total users: {total_users}\n"
        text += f"  • Total users with groups: {users_with_groups_count}\n"
        text += f"  • Users with notifications: {users_with_notifications}\n"
        text += f"  • Users with selected sub-group: {users_with_subgroups}\n"
        delivery_users = db.get_all_users()
        counts = delivery_users['delivery_status'].value_counts()
        text += "📬 Recorded delivery status:\n"
        for status in db.DELIVERY_STATUSES:
            text += f"  • {status}: {counts.get(status, 0)}\n"
        eligible = sum(runtime.reminder_eligible(row.to_dict())
                       for _, row in delivery_users.iterrows())
        text += f"  • Eligible reminder candidates: {eligible}\n"
        text += f"🌐 Languages distribution:\n"
        text += f"  • Romanian: {lang_ro}\n"
        text += f"  • Russian: {lang_ru}\n"
        text += f"  • English: {lang_en}\n"

        await client.send_message(SENDER, text, parse_mode="HTML")
        send_logs(format_id(SENDER) + " - /stats", "info")

    @client.on(events.NewMessage(pattern=r'^/activity(?:\s+(\d+))?$'))
    async def activity_stats(event):
        SENDER = event.sender_id
        db.touch_user_safely(format_id(SENDER))
        if format_id(SENDER) not in admins1 and format_id(SENDER) not in admins2:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return

        days_text = event.pattern_match.group(1)
        if days_text:
            days = int(days_text)
            if not 1 <= days <= 3650:
                await client.send_message(SENDER, "Days must be between 1 and 3650.")
                return
            stats = db.get_activity_for_days(days)
            percent = stats['active'] / stats['total_users'] * 100 if stats['total_users'] else 0
            text = (
                f"User activity: last {days} days\n\n"
                f"Active users: {stats['active']:,} / {stats['total_users']:,} ({percent:.1f}%)"
            )
        else:
            stats = db.get_activity_summary()
            text = (
                "User activity\n\n"
                f"Last 24 hours: {stats['active_1d']:,}\n"
                f"Last 7 days: {stats['active_7d']:,}\n"
                f"Last 30 days: {stats['active_30d']:,}\n"
                f"Inactive over 30 days: {stats['inactive_30d']:,}\n"
                f"Never interacted: {stats['never_active']:,}\n"
                f"Total users: {stats['total_users']:,}"
            )

        await client.send_message(SENDER, text)
        send_logs(f"{format_id(SENDER)} - /activity" + (f" {days_text}" if days_text else ""), "info")

    #/message admin
    @client.on(events.NewMessage(pattern=r'^/message$'))
    async def message_command(event):
        if format_id(event.sender_id) != main_admin:
            await client.send_message(event.sender_id, "Nu ai acces!", parse_mode="HTML")
            return
        if draft:
            await event.reply("Finish or cancel current message draft.")
            return
        if occupied_slots() >= MAX_BROADCASTS:
            await event.reply(f"All {MAX_BROADCASTS} broadcast slots are taken. Check /queue.")
            return

        draft["step"] = "recipient"
        buttons = [
            Button.inline("Myself", data=b"to1"),
            Button.inline("TI-241", data=b"to2"),
            Button.inline("Notifon users", data=b"to3"),
            Button.inline("A user", data=b"to4"),
            Button.inline("Year 1", data=b"to6"),
            Button.inline("Year 2", data=b"to7"),
            Button.inline("Year 3", data=b"to8"),
            Button.inline("Year 4", data=b"to9"),
            Button.inline("All users", data=b"to5")
        ]
        message = await event.reply("Select the recipient:", buttons=button_grid(buttons, 2))
        draft["button_message_id"] = message.id

    @client.on(events.CallbackQuery(pattern=rb"^to[1-9]$"))
    async def message_callback(event):
        if format_id(event.sender_id) != main_admin:
            return
        if draft.get("step") != "recipient" or draft.get("button_message_id") != event.message_id:
            await event.answer("This message draft expired.", alert=True)
            return

        recipient = int(event.data[2:])
        draft.update(recipient=recipient, user_id=0, language=None)
        await event.answer()
        await event.edit("Selected: " + recipient_names[recipient])

        if recipient in language_recipients:
            draft["step"] = "language"
            lang_buttons = [
                Button.inline("RO 🇷🇴", data=b"message_lang_ro"),
                Button.inline("RU 🇷🇺", data=b"message_lang_ru"),
                Button.inline("EN 🇬🇧", data=b"message_lang_en"),
                Button.inline("Not set ❓", data=b"message_lang_notset"),
                Button.inline("All 🌐", data=b"message_lang_all")
            ]
            message = await client.send_message(event.sender_id, "Select the language of the recipients:", buttons=button_grid(lang_buttons, 3))
            draft["button_message_id"] = message.id
        elif recipient == 4:
            draft["step"] = "user"
            draft.pop("button_message_id", None)
            await client.send_message(event.sender_id, "Please enter the user ID(as int):")
        else:
            draft["step"] = "time"
            draft.pop("button_message_id", None)
            await client.send_message(event.sender_id, 'Please enter the time in HH:MM format or "Now":')

    @client.on(events.CallbackQuery(pattern=rb"^message_lang_(ro|ru|en|notset|all)$"))
    async def message_language(event):
        if format_id(event.sender_id) != main_admin:
            return
        if draft.get("step") != "language" or draft.get("button_message_id") != event.message_id:
            await event.answer("This message draft expired.", alert=True)
            return

        draft["language"] = event.data.decode().rsplit("_", 1)[1]
        draft["step"] = "time"
        draft.pop("button_message_id", None)
        await event.answer()
        await event.edit(f"Language selected: {draft['language']}")
        await client.send_message(event.sender_id, 'Please enter the time in HH:MM format or "Now":')

    @client.on(events.NewMessage(from_users=int(main_admin[1:])))
    async def message_input(event):
        user_input = event.text or ""
        if not draft or user_input.startswith("/"):
            return

        step = draft.get("step")
        if step == "user":
            try:
                draft["user_id"] = int(user_input)
            except ValueError:
                await event.reply("User ID must be an integer.")
                return
            draft["step"] = "time"
            await event.reply('Please enter the time in HH:MM format or "Now":')
            return

        if step == "time":
            now = now_local()
            try:
                target = parse_broadcast_target(user_input, now)
            except (pytz.AmbiguousTimeError, pytz.NonExistentTimeError):
                await event.reply('That local time is skipped or repeated today. Pick another time or "Now".')
                return
            except ValueError:
                await event.reply('Invalid time. Use HH:MM or "Now".')
                return
            if error := broadcast_schedule_error(target, now):
                await event.reply(error)
                return
            draft["target"] = target
            if "text" in draft:
                await prompt_confirmation(event)
            else:
                draft["step"] = "content"
                await event.reply("Send your message (text or attach image/file with caption):")
            return

        if step != "content":
            return
        if not user_input and not event.media:
            return

        current = draft
        current["step"] = "downloading"
        try:
            media_path = await event.download_media("temp/") if event.media else None
        except Exception as error:
            if draft is not current:
                return
            draft["step"] = "content"
            send_logs(f"Error downloading media: {error}", "error")
            await event.reply(f"Error with media: {error}")
            return

        if draft is not current:
            remove_media(media_path)
            return
        draft.update(text=user_input, media_path=media_path)
        await prompt_confirmation(event)

    async def prompt_confirmation(event):
        current = draft
        draft["step"] = "confirm"
        summary = f"\nSend to: {recipient_names[draft['recipient']]}"
        if draft["user_id"]:
            summary += f"\nUser ID: {draft['user_id']}"
        if draft["recipient"] in language_recipients:
            summary += f"\nLanguage filter: {draft['language']}"
        target = draft["target"]
        when = "Now" if target is None else f"{target:%H:%M}"
        summary += f"\nTime: {when}\nMessage: \n{draft['text']}"
        message = await event.reply(
            summary,
            buttons=[[Button.inline("Yes", data=b"send_mess_yes"), Button.inline("No", data=b"send_mess_no")]],
        )
        if draft is current:
            draft["button_message_id"] = message.id

    @client.on(events.CallbackQuery(pattern=rb"^send_mess_(yes|no)$"))
    async def message_confirmation(event):
        nonlocal worker, draft
        if format_id(event.sender_id) != main_admin:
            return
        if draft.get("step") != "confirm" or draft.get("button_message_id") != event.message_id:
            await event.answer("This message draft expired.", alert=True)
            return

        if event.data == b"send_mess_no":
            clear_draft()
            await event.answer()
            await event.edit("Message sending canceled.")
            return

        now = now_local()
        scheduled = draft["target"]
        if error := broadcast_schedule_error(scheduled, now):
            draft["step"] = "time"
            draft.pop("button_message_id", None)
            await event.edit(error, buttons=None, parse_mode=None)
            return
        if occupied_slots() >= MAX_BROADCASTS:
            await event.answer(f"All {MAX_BROADCASTS} slots are taken. Check /queue.", alert=True)
            return

        target = now if scheduled is None else scheduled
        waiting.append({"id": secrets.token_hex(12), "target": target, "campaign": draft})
        draft = {}  # The queue owns the old draft's attachment now.
        occupied = occupied_slots()
        wake.set()
        if worker is None:
            worker = asyncio.create_task(dispatch_broadcasts())
        when = "Now" if scheduled is None else f"{target:%H:%M}"
        await event.edit(f"Queued for {when}. Slots used: {occupied}/{MAX_BROADCASTS}.",
                         buttons=None)

    async def dispatch_broadcasts():
        nonlocal active, worker
        try:
            while waiting:
                entry = min(waiting, key=lambda job: job["target"])
                delay = (entry["target"] - now_local()).total_seconds()
                if delay > 0:
                    wake.clear()
                    try:
                        await asyncio.wait_for(wake.wait(), timeout=delay)
                    except TimeoutError:
                        pass
                    continue  # A wake or timeout is not permission to send.
                waiting.remove(entry)
                active = entry
                campaign = entry["campaign"]
                try:
                    send_logs(f"Admin broadcast {entry['id']} starting (target {entry['target']:%H:%M})", "info")
                    await send_campaign(campaign)
                except Exception as error:
                    send_logs(f"Admin broadcast {entry['id']} failed: {error}", "error")
                finally:
                    active = None
                    remove_media(campaign.get("media_path"))
        except asyncio.CancelledError:
            for entry in waiting:
                remove_media(entry["campaign"].get("media_path"))
            waiting.clear()
            raise
        finally:
            worker = None

    async def send_campaign(campaign):
        to_who = campaign["recipient"]
        useridd = campaign["user_id"]
        text = campaign["text"]
        media_path = campaign.get("media_path")
        lang_filter = campaign.get("language")
        try:
            if to_who == 1:
                all_users = db.get_all_users_with('SENDER', main_admin)
            elif to_who == 2:
                all_users = db.get_all_users_with('group_n', 'TI-241')
                send_logs("Sending to TI-241", 'info')
            elif to_who == 3:
                all_users = db.get_all_users_with('noti', '1')
                send_logs("Sending to notification-enabled users", 'info')
            elif to_who == 4:
                all_users = db.get_all_users_with('SENDER', 'U'+str(useridd))
                send_logs("Sending to " + 'U'+str(useridd), 'info')
            elif to_who == 5:
                all_users = db.get_all_users()
                send_logs("Sending to everyone", 'info')
            elif to_who in [6, 7, 8, 9]:
                all_users = db.get_all_users_with('year_s', str(to_who - 5))
                send_logs(f"Sending to Year {to_who - 5}", 'info')
            else:
                send_logs("No users to send a message", 'info')
                return
                
            if len(all_users) == 0:
                send_logs("No users found to send message to", 'warning')
                return
        except Exception as e:
            send_logs(f"Error retrieving users for message: {e}", 'error')
            return
        
        # Apply language filter for group broadcasts
        if lang_filter and lang_filter != 'all' and to_who in [1, 3, 5, 6, 7, 8, 9]:
            if 'lang' in all_users.columns:
                if lang_filter == 'notset':
                    all_users = all_users[all_users['lang'].isna() | (all_users['lang'] == '') | (all_users['lang'] == 'none')]
                else:
                    all_users = all_users[all_users['lang'] == lang_filter]
                send_logs(f"Filtered by language '{lang_filter}': {len(all_users)} users", 'info')
        
        uploaded_media = None
        if media_path and os.path.exists(media_path):
            try:
                uploaded_media = await client.upload_file(media_path)
            except Exception as e:
                send_logs(f"Error uploading media initially: {e}", 'error')

        total_users = len(all_users)
        send_logs(f"Starting broadcast to {total_users} users...", 'info')

        async def send_recipient(user):
            sender = int(user[1:])
            guard = lambda: (db.get_user_for_delivery(user) or {}).get('delivery_status') in ('unknown', 'delivered')
            media = uploaded_media or (media_path if media_path and os.path.exists(media_path) else None)
            if media:
                sent = await client.send_file(sender, media, caption=text, parse_mode="Markdown", bulk=True, delivery_guard=guard)
            else:
                sent = await client.send_message(sender, text, parse_mode="Markdown", bulk=True, delivery_guard=guard)
            return sent is not None

        await run_bulk(all_users['SENDER'].tolist(), send_recipient, 'Admin broadcast', send_logs)

    #/debug_next admin
    @client.on(events.NewMessage(pattern=r'^/debug_next$'))
    async def debugg(event):
        sender = await event.get_sender()
        SENDER = sender.id
        subgrupa = db.locate_field("U"+str(event.sender_id), 'subgrupa')
        if "U"+str(event.sender_id) not in admins1:
            await client.send_message(event.sender_id, "Nu ai acces!", parse_mode="HTML")
            return
        
        week_day = int((datetime.datetime.now(moldova_tz)).weekday())
        is_even = (datetime.datetime.now(moldova_tz)).isocalendar().week % 2
        lang = db.locate_field(format_id(SENDER), 'lang')
        try:
            for i in range(1, 8):
                text = get_text(lang, "next_pair", course=print_next_course(
                    week_day, 'TI-241', is_even, i, subgrupa,
                    study_year=db.locate_field(format_id(SENDER), 'year_s')))
                if text:
                    await client.send_message(SENDER, text, parse_mode="HTML")
                send_logs(format_id(SENDER) + " - /debug_next", 'info')
        except Exception as e:
            send_logs(f"Error in /debug_next: {e}", 'error')
    
    #/backup admin
    @client.on(events.NewMessage(pattern=r'^/backup$'))
    async def manual_backup(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) != main_admin:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        
        try:
            #file
            now = datetime.datetime.now(moldova_tz)
            timestamp = now.strftime("%Y%m%d_%H%M%S")
            os.makedirs("/backups", exist_ok=True)
            backup_filename = f"../backups/BD_backup_{timestamp}.sql"
            if not db.create_mysql_backup(backup_filename):
                raise RuntimeError("Database backup failed; no file sent")
            db_len = db.get_user_count()
            #send
            await client.send_file(
                SENDER,
                backup_filename,
                caption=f"📊 Database backup\n{now.strftime('%Y-%m-%d %H:%M:%S')} - {db_len} users"
            )

            #delete
            # import os
            # if os.path.exists(backup_filename):
            #     os.remove(backup_filename)
                
            send_logs(f"Manual backup sent to {SENDER}", 'info')
        except Exception as e:
            send_logs(f"Error sending manual backup: {str(e)}", 'error')
            await client.send_message(SENDER, f"Error sending backup: {str(e)}", parse_mode="HTML")
    
    #/logs admin
    @client.on(events.NewMessage(pattern=r'^/logs$'))
    async def logs(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) not in admins1:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        
        try:
            log_files = sorted(glob.glob(os.path.join(runtime.log_dir, "orarbot_*.log")),
                               key=os.path.getmtime)
            if not log_files:
                await client.send_message(SENDER, "No log files found!", parse_mode="HTML")
                return
            log_path = log_files[-1]
            now = datetime.datetime.now(moldova_tz)
            await client.send_file(
                SENDER,
                log_path,
                caption=f"Logs\n{now.strftime('%Y-%m-%d %H:%M:%S')}\n{os.path.basename(log_path)}"
            )
            send_logs(f"Log file sent to {SENDER}", 'info')
        except Exception as e:
            send_logs(f"Error sending logs: {str(e)}", 'error')
            await client.send_message(SENDER, f"Error sending logs: {str(e)}", parse_mode="HTML")

    # Dictionary to track users waiting for actions
    user_action_waiting = {}
    
    # Helper function for user status management (ban/unban/admin)
    async def user_status_management(client, event, action_type):
        sender = await event.get_sender()
        SENDER = sender.id
        user_str = "U" + str(SENDER)

        if user_str not in admins1:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return

        # Handle listing
        if action_type.startswith('list_'):
            system = action_type.split('_')[1]  # 'ban' or 'admin'
            if system == 'ban':
                text = "Banned users:\n"
                users = db.get_all_users_with('ban', 1)
                field_to_show_name = 'Time'
                field_to_show = 'ban_time'
                empty_message = "No banned users"
            elif system == 'admin':
                text = "Admin users:\n"
                users = pd.concat([
                    db.get_all_users_with('admins', 1),
                    db.get_all_users_with('admins', 2)
                ], ignore_index=True)
                field_to_show_name = 'Level'
                field_to_show = 'admins'
                empty_message = "No admin users"
            
            # Format and display the list
            if not users.empty:
                for _, row in users.iterrows():
                    user_id = row['SENDER']
                    field_value = row[field_to_show]
                    text += f"{user_id} - {field_to_show_name}: {field_value}\n"
            else:
                text += empty_message
            
            await client.send_message(SENDER, text, parse_mode="HTML")
            send_logs(f"{format_id(SENDER)} - /{action_type}", 'info')
            return
            
        # For actions that require user input (ban, unban, admin, unadmin)
        text = "Please enter the user ID(as int):"
        await client.send_message(SENDER, text)
        
        # Mark this user as waiting for input with the specific action
        user_action_waiting[SENDER] = action_type
        send_logs(f"{format_id(SENDER)} - initiated /{action_type} command", 'info')
        return
    
    # Handler for user input after ban/unban/admin commands
    @client.on(events.NewMessage())
    async def user_action_input_handler(event):
        # Skip command messages
        if event.text and event.text.startswith('/'):
            return
        
        sender = await event.get_sender()
        SENDER = sender.id
        
        # Check if this user is waiting
        if SENDER not in user_action_waiting:
            return
        
        action_type = user_action_waiting[SENDER]
        useridd = event.text
        try:
            useridd = int(useridd)
            user_str = "U" + str(useridd)
            
            # Handle different action types
            if action_type == 'ban':
                ban_time = datetime.datetime.now(moldova_tz) + datetime.timedelta(days=1)
                ban_time = ban_time.strftime("%d-%m-%y %H:%M:%S")
                db.update_user_field(user_str, "ban", 1)
                db.update_user_field(user_str, "ban_time", str(ban_time))
                await client.send_message(SENDER, f"User {user_str} banned", parse_mode="HTML")
            
            elif action_type == 'unban':
                db.update_user_field(user_str, "ban", 0)
                db.update_user_field(user_str, "ban_time", '')
                await client.send_message(SENDER, f"User {user_str} unbanned", parse_mode="HTML")
            
            elif action_type == 'admin':
                if user_str in admins1 or user_str in admins2:
                    await client.send_message(SENDER, f"User {user_str} is already an admin.", parse_mode="HTML")
                else:
                    admins2.append(user_str)
                    db.update_user_field(user_str, "admins", 2)
                    await client.send_message(SENDER, f"User {user_str} added as admin.", parse_mode="HTML")

            elif action_type == 'unadmin':
                if user_str in admins2:
                    admins2.remove(user_str)
                    db.update_user_field(user_str, "admins", 0)
                    await client.send_message(SENDER, f"User {user_str} removed from admins.", parse_mode="HTML")
                else:
                    await client.send_message(SENDER, f"User {user_str} is not an admin.", parse_mode="HTML")
            
            send_logs(f"{format_id(SENDER)} - /{action_type} - {user_str}", 'info')
        
        except ValueError:
            await client.send_message(SENDER, "Invalid user ID!", parse_mode="HTML")
        except Exception as e:
            send_logs(f"Error in {action_type} for user {useridd}: {str(e)}", 'error')
        finally:
            # Remove user from waiting list
            if SENDER in user_action_waiting:
                del user_action_waiting[SENDER]
    
    #/use_backup admin
    backup_to_restore = None

    @client.on(events.NewMessage(pattern=r'^/use_backup$'))
    async def use_backup(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) != main_admin:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        nonlocal backup_to_restore
        try:
            #find all backups
            backup_files = glob.glob("../backups/BD_backup_*.sql")
            if not backup_files:
                await client.send_message(SENDER, "No backup files found!", parse_mode="HTML")
                return
            backup_files.sort(key=os.path.getmtime, reverse=True)
            backup_to_restore = backup_files
            
            #format
            backup_list = "Available backups:\n\n"
            buttons = []
            #most recent 5 backups
            for i, backup_path in enumerate(backup_files[:5]):
                file_name = os.path.basename(backup_path)
                mod_time = datetime.datetime.fromtimestamp(os.path.getmtime(backup_path), moldova_tz)
                #user count
                try:
                    user_count = "Unknown"
                    with open(backup_path, 'r') as f:
                        content = f.read()
                        if "INSERT INTO" in content:
                            user_count = content.count("'U")
                except Exception as e:
                    send_logs(f"Error reading backup file {file_name}: {str(e)}", 'error')
                    pass
                
                backup_list += f"{i+1}. {file_name}\n"
                backup_list += f"   📅 {mod_time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                backup_list += f"   👥 Users: {user_count}\n\n"
                buttons.append(Button.inline(f"{i+1}. {file_name}", data=f"backup_{i}".encode()))
            buttons.append(Button.inline("Cancel", data=b"cancel_restore"))

            await client.send_message( SENDER, backup_list + "Select a backup to restore:", buttons=button_grid(buttons, 1), parse_mode="HTML")
            send_logs(f"User {SENDER} requested database restore options", 'info')
            
        except Exception as e:
            send_logs(f"Error listing backups for restore: {str(e)}", 'error')
            await client.send_message(SENDER, f"Error: {str(e)}", parse_mode="HTML")
    
    @client.on(events.NewMessage(pattern=r'^/cancel_restore$'))
    async def cancel_restore(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) != main_admin:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        global backup_to_restore
        backup_to_restore = None
        await client.edit_message(SENDER, event.message_id, "Database restoration cancelled.")
        send_logs(f"User {SENDER} cancelled database restore", 'info')

    @client.on(events.CallbackQuery(pattern=lambda x: x.startswith(b"backup_")))
    async def backup_selection_callback(event):
        nonlocal backup_to_restore
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) != main_admin:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        
        if not isinstance(backup_to_restore, list):
            await event.answer("No backups available")
            return
            
        try:
            # Get selected backup index
            backup_index = int(event.data.decode('utf-8').split('_')[1])
            selected_backup = backup_to_restore[backup_index]
            backup_to_restore = selected_backup
            
            # Ask for confirmation with the selected backup
            await event.answer(f"Selected: {os.path.basename(selected_backup)}")
            await client.edit_message(SENDER,event.message_id,
                f"⚠️ WARNING: This will replace your current database with backup:\n{os.path.basename(selected_backup)}\n\nDo you want to continue?",
                buttons=[
                    [Button.inline("Yes, restore database", data=b"confirm_restore")],
                    [Button.inline("Cancel", data=b"cancel_restore")]
                ])
            send_logs(f"User {SENDER} selected backup {selected_backup}", 'warning')
            
        except Exception as e:
            send_logs(f"Error processing backup selection: {str(e)}", 'error')
            await event.answer("Error selecting backup")
            await client.edit_message(SENDER, event.message_id, f"Error selecting backup: {str(e)}")

    @client.on(events.CallbackQuery(pattern=lambda x: x in [b"confirm_restore", b"cancel_restore"]))
    async def restore_callback(event):
        nonlocal backup_to_restore
        sender = await event.get_sender()
        SENDER = sender.id
        
        if event.data == b"cancel_restore":
            await event.answer("Restoration cancelled")
            await client.edit_message(SENDER, event.message_id, "Database restoration cancelled.")
            send_logs(f"User {SENDER} cancelled database restore", 'info')
            return
        
        if event.data == b"confirm_restore" and backup_to_restore:
            await event.answer("Starting restoration...")
            await client.edit_message(SENDER, event.message_id, "Database restoration in progress...")
            
            current_user_count = db.get_user_count()
            result = db.restore_backup(backup_to_restore)
            if result:
                #reinitialize
                db.initialize_mysql_connection()
                new_user_count = db.get_user_count()
                send_logs(f"Database restore successful from {backup_to_restore}", 'info')
                await client.edit_message(SENDER, event.message_id, 
                    f"✅ Database restored successfully from {os.path.basename(backup_to_restore)}\n\n" +
                    f"Users before: {current_user_count}\n" +
                    f"Users after: {new_user_count}")
            else:
                send_logs(f"Database restore failed from {backup_to_restore}", 'error')
                await client.edit_message(SENDER, event.message_id, f"❌ Database restore failed")

    @client.on(events.NewMessage(pattern=r'^/auto_migrate$'))
    async def auto_migrate(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) != main_admin:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return

        plan = plan_year_migration(db.get_all_users(), group_list)
        unknown_text = "\n".join(
            f"  {group}: {count}"
            for group, count in plan["unknown"].most_common(20)
        ) or "  none"
        if len(plan["unknown"]) > 20:
            unknown_text += f"\n  ...and {len(plan['unknown']) - 20} more; see logs"
        ambiguous_text = "\n".join(
            f"  {group}: {count}"
            for group, count in plan["ambiguous"].most_common(20)
        ) or "  none"
        if len(plan["ambiguous"]) > 20:
            ambiguous_text += f"\n  ...and {len(plan['ambiguous']) - 20} more; see logs"
        text = (
            "Academic year migration preview\n\n"
            f"Will update: {len(plan['updates'])}\n"
            f"Already correct: {plan['correct']}\n"
            f"No group: {plan['no_group']}\n"
            f"Unknown groups: {sum(plan['unknown'].values())}\n"
            f"Ambiguous groups: {sum(plan['ambiguous'].values())}\n\n"
            f"Unknown:\n{unknown_text}\n\n"
            f"Ambiguous:\n{ambiguous_text}"
        )
        message = await client.send_message(
            SENDER,
            text,
            buttons=[
                [Button.inline("Apply migration", data=b"apply_auto_migrate")],
                [Button.inline("Cancel", data=b"cancel_auto_migrate")],
            ],
        )
        pending_auto_migrations.clear()
        pending_auto_migrations[message.id] = plan["updates"]
        send_logs(
            f"Auto migration preview: {len(plan['updates'])} updates, "
            f"{sum(plan['unknown'].values())} unknown, "
            f"{sum(plan['ambiguous'].values())} ambiguous",
            "info",
        )
        if plan["unknown"]:
            send_logs(f"Auto migration unknown groups: {dict(plan['unknown'])}", "warning")
        if plan["ambiguous"]:
            send_logs(f"Auto migration ambiguous groups: {dict(plan['ambiguous'])}", "warning")

    @client.on(events.CallbackQuery(
        pattern=lambda data: data in {b"apply_auto_migrate", b"cancel_auto_migrate"}
    ))
    async def confirm_auto_migrate(event):
        sender = await event.get_sender()
        SENDER = sender.id

        if format_id(SENDER) != main_admin:
            await event.answer("Nu ai acces!", alert=True)
            return

        updates = pending_auto_migrations.pop(event.message_id, None)
        if updates is None:
            await event.answer("Migration preview expired.", alert=True)
            return

        if event.data == b"cancel_auto_migrate":
            await event.answer("Migration cancelled.")
            await client.edit_message(SENDER, event.message_id, "Academic year migration cancelled.")
            return

        await event.answer("Migrating user years...")
        await client.edit_message(SENDER, event.message_id, "Academic year migration in progress...")
        try:
            changed = db.update_user_years_from_groups(updates)
        except Exception as error:
            send_logs(f"Academic year migration failed: {error}", "error")
            await client.edit_message(
                SENDER,
                event.message_id,
                "Academic year migration failed. No partial update committed.",
            )
            return

        send_logs(f"Academic year migration completed: {changed} users updated", "info")
        await client.edit_message(
            SENDER,
            event.message_id,
            f"Academic year migration completed: {changed} users updated.",
        )

    #/admin/unadmin/list_admin/add_admin commands
    @client.on(events.NewMessage(pattern=r'^/admin$'))
    async def add_admin_command(event):
        await user_status_management(client, event, 'admin')
        return
    @client.on(events.NewMessage(pattern=r'^/unadmin$'))
    async def remove_admin_command(event):
        await user_status_management(client, event, 'unadmin')
        return
    @client.on(events.NewMessage(pattern=r'^/list_admin$'))
    async def admin_list_command(event):
        await user_status_management(client, event, 'list_admin')
        return
    
    #/ban/unban/list_ban commands
    @client.on(events.NewMessage(pattern=r'^/ban$'))
    async def ban_user_command(event):
        await user_status_management(client, event, 'ban')
        return
    @client.on(events.NewMessage(pattern=r'^/unban$'))
    async def unban_user_command(event):
        await user_status_management(client, event, 'unban')
        return
    @client.on(events.NewMessage(pattern=r'^/list_ban$'))
    async def ban_list(event):
        await user_status_management(client, event, 'list_ban')
        return

    # Dean-upload state. Files remain private under schedules until publish.
    purge_stale_stages()
    active_uploads = {}
    year_publish_locks = {year: asyncio.Lock() for year in range(1, 5)}

    def can_update(sender_id, study_year):
        if format_id(sender_id) == main_admin:
            return True
        years = contributors_df[contributors_df['user_id'] == f"U{sender_id}"]['orar'].values
        return bool(years.size and study_year in years)

    def clear_upload(sender_id):
        state = active_uploads.pop(sender_id, None)
        if state:
            task = state.get("expiry_task")
            if task and task is not asyncio.current_task():
                task.cancel()
            shutil.rmtree(state["stage"], ignore_errors=True)

    def touch_upload(state):
        state["deadline"] = asyncio.get_running_loop().time() + UPLOAD_MAX_AGE_SECONDS

    def expired(sender_id, state):
        if asyncio.get_running_loop().time() >= state["deadline"]:
            clear_upload(sender_id)
            return True
        return False

    async def expire_upload(sender_id, state):
        loop = asyncio.get_running_loop()
        while active_uploads.get(sender_id) is state:
            await asyncio.sleep(max(0, state["deadline"] - loop.time()))
            async with state["lock"]:
                if active_uploads.get(sender_id) is not state:
                    return
                if expired(sender_id, state):
                    return

    async def send_stage_file(sender_id, path, name):
        if path.exists():
            await client.send_file(sender_id, str(path), force_document=True, file_name=name)

    async def publish_upload(sender_id, state, year_selected):
        item = state["years"][year_selected]
        prepared = item["prepared"]
        counts = classification_counts(prepared.classifications)
        schedule_dir = Path("schedules")
        target = schedule_dir / f"orar{year_selected}.xlsx"
        sidecar = sidecar_path(target)
        backup = item["stage"] / "previous.xlsx"
        backup_sidecar = item["stage"] / "previous.classifications.json"
        catalog = Path("src/dynamic_group_lists.py")
        catalog_backup = item["stage"] / "previous.dynamic_group_lists.py"
        rollback_dir = schedule_dir / "rollback"
        rollback_dir.mkdir(mode=0o700, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + state["token"]
        snapshot = capture_runtime(year_selected, specialties, group_list)
        files = ((target, backup, rollback_dir / f"orar{year_selected}.{stamp}.xlsx"),
                 (sidecar, backup_sidecar, rollback_dir / f"orar{year_selected}.{stamp}.classifications.json"),
                 (catalog, catalog_backup, rollback_dir / f"orar{year_selected}.{stamp}.dynamic_group_lists.py"))
        present = {path: path.exists() for path, _, _ in files}
        replaced = False
        try:
            for path, staged_backup, durable_backup in files:
                if present[path]:
                    shutil.copy2(path, staged_backup)
                    shutil.copy2(staged_backup, durable_backup)
            os.replace(prepared.xlsx, target)
            replaced = True
            os.replace(prepared.sidecar, sidecar)
            schedule, groups = load_schedule_file(target)
            activate_schedule(schedule, groups, year_selected)
            _, new_specialties, new_group_list = write_groups_to_json()
            if new_specialties is None or new_group_list is None:
                raise RuntimeError("group catalog refresh failed")
            specialties.clear()
            specialties.update(new_specialties)
            group_list.clear()
            group_list.update(new_group_list)
        except Exception as error:
            rollback_errors = []
            if replaced:
                for path, staged_backup, _ in files:
                    try:
                        if present[path]:
                            shutil.copy2(staged_backup, path)
                        else:
                            path.unlink(missing_ok=True)
                    except Exception as restore_error:
                        rollback_errors.append(f"{path.name}: {restore_error}")
            try:
                restore_runtime(year_selected, snapshot, specialties, group_list)
            except Exception as restore_error:
                rollback_errors.append(f"RAM: {restore_error}")
                setattr(runtime, f"schedule{year_selected}", runtime.openpyxl.Workbook().active)
                setattr(runtime, f"groups{year_selected}", [])
                runtime.clear_schedule_caches()
            detail = "; ".join(rollback_errors) if rollback_errors else "files and RAM restored"
            raise RuntimeError(f"{error}; rollback: {detail}; durable copies: {rollback_dir}") from error
        item["published"] = True
        try:
            await client.send_message(
                sender_id,
                f"✅ Year {year_selected} published, version {prepared.version}. Distinct texts: {len(prepared.classifications)}.\n"
                f"Classified: {counts['classified']} · Review: {counts['needs_review']} · "
                f"Unclassified: {counts['unclassified']}. "
                f"Raw display slots: {len({row[:5] for row in prepared.review if row[6] != 'classified_review'})}."
                + ("\n⚠️ Warning: published a same/older revision." if item.get("version_warning") else ""),
            )
        except Exception as error:
            send_logs(f"Year {year_selected} published; Telegram confirmation failed: {error}", "error")
        if all(value.get("published") or value.get("rejected") for value in state["years"].values()):
            clear_upload(sender_id)

    @client.on(events.NewMessage(pattern=r'^/update_schedule$'))
    async def update_schedule(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) != main_admin and f"U{SENDER}" not in contributors_df['user_id'].astype(str).tolist():
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        existing = active_uploads.get(SENDER)
        if existing:
            async with existing["lock"]:
                if active_uploads.get(SENDER) is not existing:
                    return
                clear_upload(SENDER)
        root = UPLOAD_STAGE_ROOT
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=f"{SENDER}-", dir=root))
        token = secrets.token_hex(4)
        state = {"phase": "collect",
                 "stage": stage, "years": {}, "lock": asyncio.Lock(), "token": token}
        active_uploads[SENDER] = state
        touch_upload(state)
        state["expiry_task"] = asyncio.create_task(expire_upload(SENDER, state))
        await update_batch_status(client, state, SENDER,
            "Send 1–8 files: dean XLSX and optional matching PDF for up to four years, any order. "
            "Then tap Review uploads. PDFs without XLSX cannot publish.",
        )
        send_logs(f"User {SENDER} initiated schedule update", 'info')
        return
    
    #cancel update schedule
    @client.on(events.CallbackQuery(pattern=rb"^cancel_update_schedule_([0-9a-f]{8})$"))
    async def cancel_update_schedule(event):
        sender = await event.get_sender()
        SENDER = sender.id
        state = active_uploads.get(SENDER)
        if not state or not event.data.endswith(state["token"].encode()):
            await event.answer("This batch is no longer active.", alert=True)
            return
        await event.answer("Update cancelled.")
        async with state["lock"]:
            if active_uploads.get(SENDER) is state:
                clear_upload(SENDER)
        await client.edit_message(SENDER, event.message_id, "Schedule update cancelled.")
        
        send_logs(f"User {SENDER} cancelled schedule update", 'info')
        return

    async def review_batch(sender_id, state):
        years = state["years"]
        missing = [year for year, item in sorted(years.items()) if item.get("xlsx") and item.get("version") is None]
        if missing:
            state["phase"] = "versions"
            await client.send_message(sender_id, "Send missing versions as YEAR=NUMBER or YEAR=final, one per message: "
                                      + ", ".join(str(year) for year in missing))
            return
        xlsx_years = [year for year, item in sorted(years.items()) if item.get("xlsx")]
        if not xlsx_years:
            if years:
                clear_upload(sender_id)
                await client.send_message(sender_id, "PDF-only years excluded; no publishable XLSX. Start /update_schedule again.")
            else:
                await client.send_message(sender_id, "No dean XLSX uploaded. Send at least one XLSX before reviewing.")
            return
        state["phase"] = "review"
        for year in xlsx_years:
            item = years[year]
            if not can_update(sender_id, year):
                await client.send_message(sender_id, f"Year {year}: permission denied; not staged.")
                item["rejected"] = True
                continue
            if item.get("pdf") and item["pdf_metadata"] != item["metadata"]:
                await client.send_message(sender_id, f"Year {year}: PDF title differs from XLSX; not staged.")
                item["rejected"] = True
                continue
            try:
                prepared = await asyncio.to_thread(
                    prepare_upload, item["xlsx"], item.get("pdf"), item["version"], item["stage"],
                    [week_days[day] for day in sorted(week_days)], [slot[0] for slot in hours],
                )
                target = Path("schedules") / f"orar{year}.xlsx"
                async with year_publish_locks[year]:
                    expected = target_fingerprint(target)
                    if expected is not None:
                        active_value = load_schedule_file(target)[0].cell(1, 1).value
                        newer, reason = compare_versions(prepared.version, active_value)
                        changed, added, removed, differences = await asyncio.to_thread(schedule_diff, target, prepared.xlsx)
                    else:
                        newer, reason = True, "no active schedule yet"
                        changed, added, removed, differences = 0, 0, 0, []
                write_diff_csv(differences, item["stage"] / "changes.csv")
                group_delta = (sum(row[0] == "group added" for row in differences),
                               sum(row[0] == "group removed" for row in differences))
                item["prepared"] = prepared
                item["target_hash"] = expected
                item["version_warning"] = not newer
            except UploadReject as error:
                item["rejected"] = True
                await client.send_message(sender_id, f"Year {year}: rejected ({error}). Active schedule unchanged.")
                await send_stage_file(sender_id, item["stage"] / "audit.csv", f"year-{year}-audit.csv")
                continue
            except Exception as error:
                item["rejected"] = True
                send_logs(f"Year {year} preparation failed: {error}", "error")
                await client.send_message(sender_id, f"Year {year}: processing failed; active schedule unchanged.")
                continue
            scope = "PDF text checked (geometry not checked)" if item.get("pdf") else "XLSX-only"
            approved = sum(finding.status == "approved" for finding in prepared.findings)
            warning = f"Approved covered source cells: {approved}. " if approved else ""
            warning += (f"Other PDF text findings: {len(prepared.findings) - approved}. "
                        if len(prepared.findings) > approved else "")
            counts = classification_counts(prepared.classifications)
            # Owner decision: same/older revisions stay publishable; warn only.
            warning_text = "" if newer else "⚠️ Warning: not newer than the active revision. "
            await client.send_message(
                sender_id,
                f"Year {year}: {scope}, version {prepared.version}. Changed {changed}, added {added}, removed {removed} parity cells; "
                f"groups +{group_delta[0]}/-{group_delta[1]}. "
                f"{warning}{reason}. {warning_text}{item.get('version_advisory', '')}"
                f"Classified {counts['classified']}, "
                f"review variants {len(prepared.review)}. Review before publishing this year.",
                buttons=[[Button.inline(f"Publish Year {year}", data=f"upload_publish_{state['token']}_{year}".encode()),
                          Button.inline("Cancel batch", data=f"cancel_update_schedule_{state['token']}".encode())]],
            )
            if prepared.findings or not newer:
                await send_stage_file(sender_id, prepared.audit_csv, f"year-{year}-audit.csv")
            await send_stage_file(sender_id, item["stage"] / "changes.csv", f"year-{year}-changes.csv")
            if prepared.review_csv:
                await send_stage_file(sender_id, prepared.review_csv, f"year-{year}-classification-review.csv")
        for year, item in sorted(years.items()):
            if not item.get("xlsx"):
                item["rejected"] = True
                await client.send_message(sender_id, f"Year {year}: PDF received without XLSX; cannot publish.")
        if all(item.get("rejected") for item in years.values()):
            clear_upload(sender_id)

    @client.on(events.CallbackQuery(pattern=rb"^upload_review_([0-9a-f]{8})$"))
    async def upload_review(event):
        state = active_uploads.get(event.sender_id)
        if not state or not event.data.endswith(state["token"].encode()) or state["phase"] not in {"collect", "versions"}:
            await event.answer("No open upload batch.", alert=True)
            return
        async with state["lock"]:
            if active_uploads.get(event.sender_id) is not state or state["phase"] not in {"collect", "versions"}:
                await event.answer("No open upload batch.", alert=True)
                return
            if expired(event.sender_id, state):
                await event.answer("Batch expired. Start /update_schedule again.", alert=True)
                return
            touch_upload(state)
            await event.answer("Reviewing uploads.")
            await review_batch(event.sender_id, state)

    @client.on(events.CallbackQuery(pattern=rb"^upload_publish_([0-9a-f]{8})_([1-4])$"))
    async def upload_publish(event):
        state = active_uploads.get(event.sender_id)
        year = int(event.data[-1:])
        if (not state or state["phase"] != "review" or year not in state["years"]
                or not event.data.startswith(f"upload_publish_{state['token']}_".encode())):
            await event.answer("No prepared year in this batch.", alert=True)
            return
        async with state["lock"]:
            if active_uploads.get(event.sender_id) is not state:
                await event.answer("Batch no longer active.", alert=True)
                return
            if expired(event.sender_id, state):
                await event.answer("Batch expired. Start /update_schedule again.", alert=True)
                return
            async with year_publish_locks[year]:
                item = state["years"][year]
                if item.get("published") or item.get("rejected") or not item.get("prepared") or not can_update(event.sender_id, year):
                    await event.answer("Already handled or permission denied.", alert=True)
                    return
                target = Path("schedules") / f"orar{year}.xlsx"
                if "target_hash" not in item or target_fingerprint(target) != item["target_hash"]:
                    clear_upload(event.sender_id)
                    await event.answer("Schedule changed since review; restart upload and review.", alert=True)
                    return
                touch_upload(state)
                await event.answer(f"Publishing Year {year}.")
                try:
                    await publish_upload(event.sender_id, state, year)
                except Exception as error:
                    clear_upload(event.sender_id)
                    send_logs(f"Year {year} publication failed: {error}", "critical")
                    for recipient in {event.sender_id, int(main_admin[1:])}:
                        try:
                            await client.send_message(recipient, f"Year {year}: publication failed. {error}. Start a fresh upload/review.")
                        except Exception as alert_error:
                            send_logs(f"Publication failure alert failed: {alert_error}", "error")

    @client.on(events.NewMessage)
    async def receive_dean_upload(event):
        sender_id = event.sender_id
        state = active_uploads.get(sender_id)
        if not state or not event.is_private or (event.text and event.text.startswith("/")):
            return
        async with state["lock"]:
            if active_uploads.get(sender_id) is not state:
                return
            if expired(sender_id, state):
                await event.reply("Schedule batch expired. Start /update_schedule again.")
                return
            if state["phase"] not in {"collect", "versions"}:
                await event.reply("Batch under review; use its Publish or Cancel buttons.")
                return
            suffix = Path(event.file.name).suffix.casefold() if event.file and event.file.name else ""
            if not event.file:
                match = re.fullmatch(r"([1-4])\s*=\s*(\d{1,2}|final)", (event.raw_text or "").strip(), re.I)
                if (not match or not state["years"].get(int(match.group(1)), {}).get("xlsx")
                        or not can_update(sender_id, int(match.group(1)))):
                    await event.reply("Send YEAR=NUMBER (1–99) or YEAR=final, for a received XLSX.")
                    return
                try:
                    version = parse_version(match.group(2))
                except UploadReject as error:
                    await event.reply(str(error))
                    return
                item = state["years"][int(match.group(1))]
                item.update(version=version, version_source="manual")
                guess = item.get("pdf_version")
                item["version_advisory"] = (f"Warning: manual version {version} overrides PDF version {guess}. "
                                            if guess is not None and guess != version else "")
                touch_upload(state)
                await update_batch_status(client, state, sender_id,
                    f"Year {match.group(1)} version set. {item['version_advisory']}"
                    f"Staged: {batch_progress_line(state)}. Tap Review uploads when ready.")
                return
            if suffix not in {".xlsx", ".pdf"} or (event.file.size or 0) > (MAX_XLSX_BYTES if suffix == ".xlsx" else MAX_PDF_BYTES):
                await event.reply("Send dean XLSX (≤20 MiB) or matching PDF (≤30 MiB), then tap Review uploads.")
                return
            temporary = state["stage"] / f"incoming-{event.id}{suffix}"
            try:
                await event.download_media(str(temporary))
                if temporary.stat().st_size > (MAX_XLSX_BYTES if suffix == ".xlsx" else MAX_PDF_BYTES):
                    raise UploadReject("file exceeds upload size limit")
                metadata = await asyncio.to_thread(inspect_xlsx if suffix == ".xlsx" else inspect_pdf, temporary)
                year = metadata.study_year
                if not can_update(sender_id, year):
                    raise UploadReject(f"no permission for Year {year}")
                item = state["years"].setdefault(year, {"stage": state["stage"] / str(year)})
                key = "xlsx" if suffix == ".xlsx" else "pdf"
                if key in item:
                    raise UploadReject(f"duplicate Year {year} {suffix}; cancel and restart to replace it")
                other = item.get("metadata") if suffix == ".pdf" else item.get("pdf_metadata")
                if other and other != metadata:
                    raise UploadReject(f"Year {year} XLSX/PDF title mismatch")
                item["stage"].mkdir(exist_ok=True)
                destination = item["stage"] / ("dean.xlsx" if suffix == ".xlsx" else "official.pdf")
                os.replace(temporary, destination)
                item[key] = destination
                item["metadata" if suffix == ".xlsx" else "pdf_metadata"] = metadata
                if suffix == ".pdf":
                    guess = pdf_version(Path(event.file.name))
                    item["pdf_version"] = guess
                    if item.get("version_source") == "manual":
                        item["version_advisory"] = (f"Warning: manual version {item['version']} overrides PDF version {guess}. "
                                                    if guess is not None and guess != item["version"] else "")
                    else:
                        item.update(version=guess, version_source="pdf")
                touch_upload(state)
                await update_batch_status(
                    client, state, sender_id,
                    f"📥 Year {year} {suffix} staged. Staged: {batch_progress_line(state)}.\n"
                    f"{item.get('version_advisory', '')}Send more files or tap Review uploads.",
                )
            except (UploadReject, ValueError) as error:
                await update_batch_status(
                    client, state, sender_id,
                    f"❌ File not staged: {error}\nStaged: {batch_progress_line(state)}.",
                )
            except Exception as error:
                send_logs(f"Dean batch file rejected: {error}", "error")
                await update_batch_status(
                    client, state, sender_id,
                    f"❌ File not staged: invalid or unreadable upload.\nStaged: {batch_progress_line(state)}.",
                )
            finally:
                temporary.unlink(missing_ok=True)
    
    #/contrib admin
    @client.on(events.NewMessage(pattern=r'^/contrib$'))
    async def show_contributors(event):
        sender = await event.get_sender()
        SENDER = sender.id

        if format_id(SENDER) not in admins1:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        
        try:
            if contributors_df.empty:
                await client.send_message(SENDER, "No contributors found.", parse_mode="HTML")
                return
            
            text = "Contributors:\n\n"
            for _, row in contributors_df.iterrows():
                user_id = str(row['user_id'])[1:]
                orar = row['orar']
                text += f"<a href='tg://user?id={user_id}'>{user_id}</a> - Orar: {orar}\n"
            
            await client.send_message(SENDER, text, parse_mode="HTML")
            send_logs(f"{format_id(SENDER)} - /contrib", 'info')
        except Exception as e:
            send_logs(f"Error showing contributors: {str(e)}", 'error')
            await client.send_message(SENDER, f"Erroare la afisare contribuitori", parse_mode="HTML")

    #/holidays admin
    def _render_holiday_view():
        state = db.get_app_setting("holiday_mode", "0")
        if state == "1":
            text = "Holiday mode: <b>ON</b>\nScheduled notifications are paused."
            button = Button.inline("Turn OFF", b"holiday_set_0")
        else:
            text = "Holiday mode: <b>OFF</b>\nScheduled notifications are active."
            button = Button.inline("Turn ON", b"holiday_set_1")
        return text, [[button]]

    @client.on(events.NewMessage(pattern=r'^/holidays$'))
    async def holidays_cmd(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) not in admins1:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            send_logs(format_id(SENDER) + " - /holidays - no acces", "info")
            return
        text, buttons = _render_holiday_view()
        await client.send_message(SENDER, text, buttons=buttons, parse_mode="HTML")

    @client.on(events.CallbackQuery(pattern=rb"^holiday_set_(0|1)$"))
    async def holidays_cb(event):
        sender = await event.get_sender()
        SENDER = sender.id
        if format_id(SENDER) not in admins1:
            await event.answer("No access", alert=True)
            return
        requested = event.data.decode().rsplit("_", 1)[1]  # "0" or "1"
        try:
            db.set_app_setting("holiday_mode", requested)
        except Exception as e:
            send_logs(f"{format_id(SENDER)} - holiday_mode write FAILED: {e}", "error")
        actual = db.get_app_setting("holiday_mode", "0")
        text, buttons = _render_holiday_view()
        if actual != requested:
            text = "<b>Write failed — state unchanged.</b>\n\n" + text
        await event.edit(text, buttons=buttons, parse_mode="HTML")
        send_logs(f"{format_id(SENDER)} - holiday_mode requested={requested} actual={actual}", "info")

    #/edit_contrib admin
    @client.on(events.NewMessage(pattern=r'^/edit_contrib$'))
    async def edit_contributors(event):
        sender = await event.get_sender()
        SENDER = sender.id

        if format_id(SENDER) != main_admin:
            await client.send_message(SENDER, "Nu ai acces!", parse_mode="HTML")
            return
        
        text = "Write the user ID(as int)"
        await client.send_message(SENDER, text)
        send_logs(f"{format_id(SENDER)} - /edit_contrib", 'info')

        @client.on(events.NewMessage(from_users=SENDER))
        async def handle_input(event):
            user_input = event.text
            # Skip if it's a command
            if user_input.startswith('/'):
                return
            try:
                remove_contrib = False
                user_id = int(user_input)
                user_str = "U" + str(user_id)

                contributors_df = pd.read_csv('contributors.csv')
                buttons_contrib = [
                    Button.inline("Add Contributor", data=f"add_contrib".encode()),
                    Button.inline("Remove Contributor", data=f"remove_contrib".encode()),
                    Button.inline("Cancel", data=b"cancel_contrib")
                ]

                buttons_year = [
                    Button.inline("Year 1", data=f"set_year_1".encode()),
                    Button.inline("Year 2", data=f"set_year_2".encode()),
                    Button.inline("Year 3", data=f"set_year_3".encode()),
                    Button.inline("Year 4", data=f"set_year_4".encode()),
                    Button.inline("Cancel", data=b"cancel_year")
                ]
                buttons_year = button_grid(buttons_year, 2)
                buttons_contrib = button_grid(buttons_contrib, 2)
                await client.send_message(SENDER, f"Select action for user U{user_id}:", buttons=buttons_contrib)
                client.remove_event_handler(handle_input, events.NewMessage(from_users=SENDER))

                @client.on(events.CallbackQuery(pattern=lambda x: x in [b"add_contrib", b"remove_contrib", b"cancel_contrib"]))
                async def contrib_action_callback(event):
                    sender = await event.get_sender()
                    SENDER = sender.id
                    nonlocal remove_contrib
                    remove_contrib = False
                    if event.data == b"add_contrib":
                        remove_contrib = False
                        await event.answer("Select year to set contributor:")
                        await client.edit_message(SENDER, event.message_id, f"Select year to set contributor U{user_id}:", buttons=buttons_year)
                    elif event.data == b"remove_contrib":
                        remove_contrib = True
                        await event.answer("Select year to remove contributor:")
                        await client.edit_message(SENDER, event.message_id, f"Select year to remove contributor U{user_id}:", buttons=buttons_year)
                    elif event.data == b"cancel_contrib":
                        await event.answer("Action cancelled.")
                        await client.edit_message(SENDER, event.message_id, "Action cancelled.")
                    
                    client.remove_event_handler(contrib_action_callback, events.CallbackQuery())

                @client.on(events.CallbackQuery(pattern=lambda x: x.startswith(b"set_year_")))
                async def set_year_callback(event):
                    nonlocal remove_contrib
                    global contributors_df
                    sender = await event.get_sender()
                    SENDER = sender.id
                    year_selected = int(event.data.decode('utf-8').split('_')[2])
                    
                    if remove_contrib:
                        #remove contributor
                        contributors_df = contributors_df[~((contributors_df['user_id'] == user_str) & (contributors_df['orar'] == year_selected))]
                        contributors_df.to_csv('contributors.csv', index=False)
                        await client.edit_message(SENDER, event.message_id, f"Contributor U{user_id} removed for Year {year_selected} successfully.")
                        send_logs(f"Contributor U{user_id} removed for Year {year_selected} by {SENDER}", 'info')
                    else:
                        #add contributor
                        if not ((contributors_df['user_id'] == user_str) & (contributors_df['orar'] == year_selected)).any():
                            new_row = pd.DataFrame({'user_id': [user_str], 'orar': [year_selected]})
                            contributors_df = pd.concat([contributors_df, new_row], ignore_index=True)
                            contributors_df.to_csv('contributors.csv', index=False)
                            await client.edit_message(SENDER, event.message_id, f"Contributor U{user_id} added for Year {year_selected} successfully.")
                            send_logs(f"Contributor U{user_id} added for Year {year_selected} by {SENDER}", 'info')
                        else:
                            await client.edit_message(SENDER, event.message_id, f"Contributor U{user_id} already exists for Year {year_selected}.")
                    client.remove_event_handler(set_year_callback, events.CallbackQuery())    
            except ValueError:
                await client.send_message(SENDER, "Invalid user ID! Please enter a valid integer.")
            finally:
                client.remove_event_handler(handle_input, events.NewMessage(from_users=SENDER))
