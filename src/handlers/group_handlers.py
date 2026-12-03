import re

from telethon import events, functions, types
from telethon.errors import MessageNotModifiedError
from telethon.tl.custom import Button

import handlers.db as db
from functions import (
    button_grid,
    build_bot_kb,
    format_id,
    is_rate_limited,
    profile_carrier,
    send_logs,
)
from localization import SUPPORTED_LANGS, get_text, get_user_lang

temp_selection = {}


# Helper to get user lang
def _get_lang(SENDER):
    return get_user_lang(format_id(SENDER))


# Helper to get user id and lang
async def _get_sender_id_and_lang(event):
    sender = await event.get_sender()
    SENDER = sender.id
    lang = _get_lang(SENDER)
    return SENDER, lang


def _alternation(values):
    return "|".join(re.escape(value) for value in sorted(values))


def register_group_handlers(client, years, specialties, group_list):
    group_texts = {get_text(lang, "btn_choose_group") for lang in SUPPORTED_LANGS}
    settings_texts = {get_text(lang, "btn_settings") for lang in SUPPORTED_LANGS}
    group_pattern = rf"^(?:{_alternation(group_texts)})$"
    settings_pattern = rf"^(?:/settings(?:@\w+)?|{_alternation(settings_texts)})$"

    def menu_context(event, phase):
        context = temp_selection.get(event.sender_id)
        if context and context.get("message_id") == event.message_id and context.get("phase") == phase:
            return context
        return None

    async def reset_menu(event, lang):
        context = temp_selection.get(event.sender_id)
        if context and context.get("message_id") == event.message_id:
            temp_selection.pop(event.sender_id, None)
        text = get_text(lang, "group_session_expired")
        buttons = [[
            Button.inline(get_text(lang, "btn_settings"), data=b"settings_open"),
            Button.inline(get_text(lang, "btn_choose_group"), data=b"select_group"),
        ]]
        try:
            await event.edit(text, buttons=buttons)
        except Exception:
            try:
                await client.send_message(event.sender_id, text, buttons=buttons)
            except Exception:
                pass
        await event.answer(get_text(lang, "group_error_missing"), alert=True)

    def ensure_user(sender):
        if db.is_user_exists(format_id(sender)):
            return True
        result = db.add_new_user(format_id(sender))
        if result:
            send_logs("New user! - " + format_id(sender), 'info')
            return True
        send_logs("Failed to add new user! - " + format_id(sender), 'error')
        return False

    def user_data(sender):
        return db.get_user_for_delivery(format_id(sender)) or {}

    def settings_payload(sender, lang):
        user = user_data(sender)
        language = get_user_lang(format_id(sender)).upper()
        notifications = user.get("noti") == 1
        status = (
            f"{get_text(lang, 'settings_language')}: {language} · "
            f"{get_text(lang, 'settings_notifications')}: "
            f"{get_text(lang, 'settings_on' if notifications else 'settings_off')}"
        )
        try:
            holiday = db.get_app_setting("holiday_mode", "0") == "1"
        except Exception:
            holiday = False
        lines = [profile_carrier(user, lang), status]
        if holiday:
            lines.append(get_text(lang, "settings_holiday_pause"))
        lines.append(get_text(lang, "settings_notif_legend"))
        text = "\n".join(lines)
        buttons = [
            [
                Button.inline(get_text(lang, "btn_settings_group"), data=b"settings_group"),
                Button.inline(get_text(lang, "btn_settings_subgroup"), data=b"settings_subgroup"),
            ],
            [
                Button.inline(get_text(lang, "btn_settings_language"), data=b"settings_lang_menu"),
                Button.inline(
                    get_text(lang, "btn_settings_notif_on" if notifications else "btn_settings_notif_off"),
                    data=b"settings_noti",
                ),
            ],
        ]
        return text, buttons

    async def edit_card(event, text, buttons):
        try:
            await event.edit(text, buttons=buttons)
        except MessageNotModifiedError:
            pass

    async def render_settings(event, sender, lang):
        text, buttons = settings_payload(sender, lang)
        await edit_card(event, text, buttons)

    def start_keyboard(lang):
        return [[Button.text(get_text(lang, "btn_choose_group"), resize=True)]]

    async def render_year_menu(event, sender, lang, source):
        year_butt = [
            Button.inline("  " + year + "  ", data=b"group_year_" + data)
            for data, year in years.items()
            if group_list.get(year.strip())
        ]
        buttons = button_grid(year_butt, 4)
        buttons.append([Button.inline(get_text(lang, "btn_back"), data=b"group_back")])
        await edit_card(
            event,
            get_text(lang, "group_choose_year") if year_butt else get_text(lang, "group_year_unavailable"),
            buttons,
        )
        temp_selection[sender] = {
            "message_id": event.message_id,
            "phase": "year",
            "source": source,
        }

    async def render_spec_menu(event, sender, lang, context, year_key, year):
        spec_items = specialties.get(str(year), {})
        spec_butt = [
            Button.inline(spec, data=b"group_spec_" + data)
            for data, spec in spec_items.items()
        ]
        buttons = button_grid(spec_butt, 4)
        buttons.append([Button.inline(get_text(lang, "btn_back"), data=b"group_back")])
        context.update({
            "message_id": event.message_id,
            "phase": "specialty",
            "source": context.get("source", "onboarding"),
            "year": year,
            "year_key": year_key,
        })
        temp_selection[sender] = context
        await edit_card(event, get_text(lang, "group_choose_spec", year=year), buttons)

    async def render_group_menu(event, sender, lang, context, speciality):
        year = context.get("year")
        group_items = group_list.get(str(year), {}).get(speciality + str(year), {})
        group_butt = [
            Button.inline(group, data=b"group_pick_" + data)
            for data, group in group_items.items()
        ]
        buttons = button_grid(group_butt, 4)
        buttons.append([Button.inline(get_text(lang, "btn_back"), data=b"group_back")])
        context.update({
            "message_id": event.message_id,
            "phase": "group",
            "source": context.get("source", "onboarding"),
            "speciality": speciality,
        })
        temp_selection[sender] = context
        await edit_card(event, get_text(lang, "group_choose_group", spec=speciality), buttons)

    def subgroup_buttons(lang):
        return [
            [
                Button.inline("   1   ", data=b"sub1"),
                Button.inline("   2   ", data=b"sub2"),
            ],
            [Button.inline(get_text(lang, "subgroup_deselect_btn"), data=b"sub0")],
            [Button.inline(get_text(lang, "btn_back"), data=b"group_back")],
        ]

    async def render_subgroup_menu(event, sender, lang, source, extra=None):
        context = dict(extra or {})
        context.update({
            "message_id": event.message_id,
            "phase": "subgroup",
            "source": source,
        })
        temp_selection[sender] = context
        await edit_card(event, get_text(lang, "subgroup_choose"), subgroup_buttons(lang))

    async def send_subgroup_menu(sender, lang, source, extra=None):
        message = await client.send_message(
            sender, get_text(lang, "subgroup_choose"), buttons=subgroup_buttons(lang),
        )
        context = dict(extra or {})
        context.update({
            "message_id": message.id,
            "phase": "subgroup",
            "source": source,
        })
        temp_selection[sender] = context
        return message

    async def alege_grupaa(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        temp_selection.pop(SENDER, None)
        if is_rate_limited(SENDER):
            send_logs(f"Rate limited user: {SENDER}", 'warning')
            return
        if not ensure_user(SENDER):
            await client.send_message(SENDER, get_text(lang, "group_add_error"), parse_mode="HTML")
            return

        # Remove keyboard buttons while choosing a group.
        await client.send_message(SENDER, get_text(lang, "group_selecting"), buttons=Button.clear())
        await client(functions.messages.SetTypingRequest(
            peer=SENDER,
            action=types.SendMessageTypingAction(),
        ))

        year_butt = [
            Button.inline("  " + year + "  ", data=b"group_year_" + data)
            for data, year in years.items()
            if group_list.get(year.strip())
        ]
        if not year_butt:
            await client.send_message(SENDER, get_text(lang, "group_year_unavailable"), parse_mode="HTML")
            return
        buttons = button_grid(year_butt, 4)
        buttons.append([Button.inline(get_text(lang, "btn_back"), data=b"group_back")])
        message = await client.send_message(
            SENDER, get_text(lang, "group_choose_year"), parse_mode="HTML", buttons=buttons,
        )
        temp_selection[SENDER] = {
            "message_id": message.id,
            "phase": "year",
            "source": "onboarding",
        }

    @client.on(events.CallbackQuery(data=b"select_group"))
    async def select_group_callback(event):
        await event.delete()
        await alege_grupaa(event)

    @client.on(events.NewMessage(pattern=group_pattern))
    async def group_button(event):
        await alege_grupaa(event)

    @client.on(events.NewMessage(pattern=settings_pattern))
    async def settings_command(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        if is_rate_limited(SENDER):
            send_logs(f"Rate limited user: {SENDER}", 'warning')
            return
        temp_selection.pop(SENDER, None)
        if not ensure_user(SENDER):
            await client.send_message(SENDER, get_text(lang, "group_add_error"), parse_mode="HTML")
            return
        text, buttons = settings_payload(SENDER, lang)
        await client.send_message(SENDER, text, buttons=buttons)
        send_logs(format_id(SENDER) + " - /settings", 'info')

    @client.on(events.CallbackQuery(data=b"settings_open"))
    async def settings_open(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        if is_rate_limited(SENDER):
            await event.answer()
            return
        temp_selection.pop(SENDER, None)
        await render_settings(event, SENDER, lang)
        await event.answer()

    @client.on(events.CallbackQuery(data=b"settings_group"))
    async def settings_group(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        if is_rate_limited(SENDER):
            await event.answer()
            return
        await render_year_menu(event, SENDER, lang, "settings")
        await event.answer()

    @client.on(events.CallbackQuery(data=b"settings_subgroup"))
    async def settings_subgroup(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        if is_rate_limited(SENDER):
            await event.answer()
            return
        await render_subgroup_menu(event, SENDER, lang, "settings")
        await event.answer()

    @client.on(events.CallbackQuery(data=b"settings_lang_menu"))
    async def settings_lang_menu(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        if is_rate_limited(SENDER):
            await event.answer()
            return
        temp_selection.pop(SENDER, None)
        lang_buttons = [
            Button.inline(label, data=f"settings_lang_{code}".encode())
            for code, label in SUPPORTED_LANGS.items()
        ]
        buttons = button_grid(lang_buttons, 3)
        buttons.append([Button.inline(get_text(lang, "btn_back"), data=b"settings_lang_back")])
        await edit_card(event, get_text(lang, "settings_choose_language"), buttons)
        await event.answer()

    @client.on(events.CallbackQuery(data=b"settings_lang_back"))
    async def settings_lang_back(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        await render_settings(event, SENDER, lang)
        await event.answer()

    @client.on(events.CallbackQuery(pattern=rb"^settings_lang_(ro|ru|en)$"))
    async def settings_lang_callback(event):
        SENDER, _ = await _get_sender_id_and_lang(event)
        chosen_lang = event.data.decode().removeprefix("settings_lang_")
        if chosen_lang not in SUPPORTED_LANGS:
            await event.answer()
            return
        db.update_user_field(format_id(SENDER), 'lang', chosen_lang)
        text, buttons = settings_payload(SENDER, chosen_lang)
        await edit_card(event, text, buttons)
        await event.answer()
        await client.send_message(
            SENDER, get_text(chosen_lang, "lang_changed"), buttons=build_bot_kb(chosen_lang),
        )
        send_logs(format_id(SENDER) + f" - lang set to {chosen_lang}", "info")

    @client.on(events.CallbackQuery(data=b"settings_noti"))
    async def settings_noti(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        if is_rate_limited(SENDER):
            await event.answer()
            return
        user = user_data(SENDER)
        enabled = user.get("noti") != 1
        db.update_user_field(format_id(SENDER), 'noti', 1 if enabled else 0)
        await render_settings(event, SENDER, lang)
        await event.answer(
            get_text(lang, "settings_notif_enabled" if enabled else "settings_notif_disabled")
        )
        send_logs(format_id(SENDER) + (" - settings notif on" if enabled else " - settings notif off"), 'info')

    @client.on(events.CallbackQuery(pattern=rb"^group_year_"))
    async def year_callback(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        context = menu_context(event, "year")
        year_key = event.data.removeprefix(b"group_year_")
        value = years.get(year_key)
        if not context or not isinstance(value, str):
            await reset_menu(event, lang)
            return
        cur_year = value.strip()
        if not specialties.get(cur_year):
            await reset_menu(event, lang)
            return
        await render_spec_menu(event, SENDER, lang, context, year_key, cur_year)
        await event.answer(get_text(lang, "group_year_selected"))
        send_logs(format_id(SENDER) + " - group year - " + cur_year, "info")

    @client.on(events.CallbackQuery(pattern=rb"^group_spec_"))
    async def speciality_callback(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        context = menu_context(event, "specialty")
        year = context.get("year") if context else None
        value = specialties.get(str(year), {}).get(event.data.removeprefix(b"group_spec_"))
        if not context or not isinstance(value, str):
            await reset_menu(event, lang)
            return
        cur_speciality = value.strip()
        await render_group_menu(event, SENDER, lang, context, cur_speciality)
        await event.answer(get_text(lang, "group_spec_selected"))
        send_logs(format_id(SENDER) + " - group spec - " + cur_speciality, "info")

    @client.on(events.CallbackQuery(pattern=rb"^group_pick_"))
    async def group_callback(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        context = menu_context(event, "group")
        cur_speciality = context.get("speciality") if context else None
        year = context.get("year") if context else None
        if not context or not cur_speciality or not year or cur_speciality == 'none':
            await reset_menu(event, lang)
            return
        group_items = group_list.get(str(year), {}).get(cur_speciality + str(year), {})
        value = group_items.get(event.data.removeprefix(b"group_pick_"))
        if not isinstance(value, str) or not specialties.get(str(year), {}).get(
            f"{cur_speciality.lower()}{year}".encode()
        ):
            await reset_menu(event, lang)
            return
        cur_group = value.strip()
        source = context.get("source", "onboarding")
        db.update_user_field(format_id(SENDER), 'group_n', cur_group)
        db.update_user_field(format_id(SENDER), 'year_s', int(year))
        db.update_user_field(format_id(SENDER), 'spec', cur_speciality)
        send_logs(format_id(SENDER) + " - group selected - " + cur_group, "info")
        await event.answer(get_text(lang, "group_group_selected"))

        if source == "settings":
            temp_selection.pop(SENDER, None)
            await render_settings(event, SENDER, lang)
            return

        temp_selection.pop(SENDER, None)
        await client.edit_message(
            SENDER, event.message_id, get_text(lang, "group_selected", group=cur_group),
            parse_mode="HTML",
        )
        await client.send_message(
            SENDER, get_text(lang, "group_selecting_subgroup"),
            parse_mode="HTML", buttons=build_bot_kb(lang),
        )
        await send_subgroup_menu(
            SENDER, lang, "onboarding",
            extra={
                "year": year,
                "year_key": context.get("year_key"),
                "speciality": cur_speciality,
            },
        )
        notification_message = await client.send_message(
            SENDER,
            get_text(lang, "notif_prompt"),
            parse_mode="Markdown",
            buttons=[
                Button.inline(get_text(lang, "notif_yes"), data=b"noti_on"),
                Button.inline(get_text(lang, "notif_no"), data=b"noti_off"),
            ],
        )
        context = temp_selection.get(SENDER)
        if context:
            context["notif_message_id"] = notification_message.id

    @client.on(events.CallbackQuery(data=b"group_back"))
    async def group_back(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        context = temp_selection.get(SENDER)
        if not context or context.get("message_id") != event.message_id:
            await event.answer(get_text(lang, "group_error_missing"), alert=True)
            return
        phase = context.get("phase")
        source = context.get("source", "onboarding")
        if phase == "group":
            await render_spec_menu(event, SENDER, lang, context, context.get("year_key"), context.get("year"))
        elif phase == "specialty":
            await render_year_menu(event, SENDER, lang, source)
        elif phase == "subgroup":
            if source == "settings":
                temp_selection.pop(SENDER, None)
                await render_settings(event, SENDER, lang)
            else:
                notif_message_id = context.get("notif_message_id")
                if notif_message_id:
                    try:
                        await client.delete_messages(SENDER, [notif_message_id])
                    except Exception:
                        pass
                await render_group_menu(event, SENDER, lang, context, context.get("speciality"))
        elif phase == "year":
            if source == "settings":
                temp_selection.pop(SENDER, None)
                await render_settings(event, SENDER, lang)
            else:
                temp_selection.pop(SENDER, None)
                sender = await event.get_sender()
                await event.delete()
                await client.send_message(
                    SENDER,
                    get_text(lang, "start_message", first_name=getattr(sender, "first_name", "")),
                    parse_mode="Markdown",
                    buttons=start_keyboard(lang),
                    link_preview=False,
                )
        await event.answer()

    @client.on(events.CallbackQuery(pattern=lambda x: x in [b"sub0", b"sub1", b"sub2"]))
    async def subgrupa_callback(event):
        SENDER, lang = await _get_sender_id_and_lang(event)
        context = temp_selection.get(SENDER)
        source = context.get("source") if context and context.get("message_id") == event.message_id else "legacy"
        if event.data == b"sub0":
            db.update_user_field(format_id(SENDER), 'subgrupa', 0)
            await event.answer(get_text(lang, "subgroup_deselected"))
            text = get_text(lang, "subgroup_deselected")
            value = 0
        elif event.data == b"sub1":
            db.update_user_field(format_id(SENDER), 'subgrupa', 1)
            await event.answer(get_text(lang, "subgroup_1_selected"))
            text = get_text(lang, "subgroup_1_selected")
            value = 1
        else:
            db.update_user_field(format_id(SENDER), 'subgrupa', 2)
            await event.answer(get_text(lang, "subgroup_2_selected"))
            text = get_text(lang, "subgroup_2_selected")
            value = 2
        temp_selection.pop(SENDER, None)
        if source == "settings":
            await render_settings(event, SENDER, lang)
        else:
            await client.edit_message(SENDER, event.message_id, text, parse_mode="HTML")
        send_logs(format_id(SENDER) + f" - subgroup {value}", "info")
