import ast
import datetime
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from test_upload_status import setUpModule, tearDownModule


def _script_body(names=(), assignments=()):
    tree = ast.parse(Path("src/script.py").read_text(encoding="utf-8"))
    body = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and node.name in names:
            node.decorator_list = []
            body.append(node)
        elif isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in assignments
                for target in node.targets):
            body.append(node)
    return body


def _exec_script(body, scope):
    exec(compile(ast.Module(body=body, type_ignores=[]), "src/script.py", "exec"), scope)
    return scope


class ScheduleHelperTests(unittest.TestCase):
    def setUp(self):
        import handlers.db as db
        import functions
        from localization import load_locales
        load_locales()
        self.db = db
        self.functions = functions

    def test_saturday_tab_appears_only_with_courses(self):
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses",
                             side_effect=lambda sheet, parity, column, day, subgroup:
                             [(1, "x")] if day == 5 else []):
            self.assertEqual(
                self.functions.week_view_days(datetime.date(2026, 11, 30), "SAMPLE", 0),
                [0, 1, 2, 3, 4, 5],
            )
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses", return_value=[]):
            self.assertEqual(
                self.functions.week_view_days(datetime.date(2026, 11, 30), "SAMPLE", 0),
                [0, 1, 2, 3, 4],
            )

    def test_group_has_courses_scans_both_parities(self):
        def daily(sheet, parity, column, day, subgroup):
            return [(1, "x")] if (parity, day) == (1, 2) else []

        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses", side_effect=daily):
            self.assertTrue(self.functions.group_has_courses("SAMPLE", 0))
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses", return_value=[]):
            self.assertFalse(self.functions.group_has_courses("SAMPLE", 0))

    def test_next_course_date_skips_sunday_and_respects_window(self):
        calls = []

        def has_courses(target, *args):
            calls.append(target)
            return target.weekday() == 6

        with patch.object(self.functions, "date_has_courses", side_effect=has_courses):
            result = self.functions.next_course_date(
                datetime.date(2026, 12, 6), datetime.date(2026, 12, 8),
                "SAMPLE", 0,
            )
        self.assertIsNone(result)
        self.assertEqual(
            calls,
            [datetime.date(2026, 12, 7), datetime.date(2026, 12, 8)],
        )

    def test_next_course_date_includes_the_end_date(self):
        with patch.object(self.functions, "date_has_courses", return_value=True):
            result = self.functions.next_course_date(
                datetime.date(2026, 12, 7), datetime.date(2026, 12, 7),
                "SAMPLE", 0,
            )
        self.assertEqual(result, datetime.date(2026, 12, 7))

    def test_last_course_end_uses_the_last_pair(self):
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses",
                             return_value=[(1, "first"), (7, "last")]):
            self.assertEqual(
                self.functions.last_course_end(datetime.date(2026, 11, 30), "SAMPLE", 0),
                datetime.time(20, 15),
            )
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses", return_value=[]):
            self.assertIsNone(
                self.functions.last_course_end(datetime.date(2026, 11, 30), "SAMPLE", 0)
            )

    def day_text(self, courses, target=datetime.date(2026, 11, 30), now=None, lang="ro", offset=0):
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses", return_value=courses):
            return self.functions.week_view_text(target, offset, "SAMPLE", 0, lang, now)

    def test_keyboard_has_week_arrows_day_tabs_and_today(self):
        rows = self.functions.week_view_keyboard(
            "ro", datetime.date(2026, 11, 30), [0, 1, 2, 3, 4], 2,
            today=datetime.date(2026, 12, 1),
        )
        self.assertEqual([button.text for button in rows[0]],
                         ["«", "30.11–4.12", "»"])
        self.assertEqual([button.type.data for button in rows[0]],
                         [b"w:2026-11-23:2", b"w:2026-11-30:2", b"w:2026-12-07:2"])
        self.assertEqual([button.text for button in rows[1]],
                         ["Lu 30", "Ma 1 •", "›Mi 2", "Jo 3", "Vi 4"])
        self.assertEqual(rows[1][0].type.data, b"w:2026-11-30:0")
        self.assertEqual([(button.text, button.type.data) for button in rows[2]],
                         [("Azi", b"w:today")])

        rows = self.functions.week_view_keyboard(
            "ro", datetime.date(2026, 11, 30), [0, 1, 2, 3, 4, 5], 5,
            today=datetime.date(2026, 11, 30),
        )
        self.assertEqual(rows[0][1].text, "30.11–5.12")
        self.assertEqual(rows[1][5].text, "›Sâ 5")

        rows = self.functions.week_view_keyboard(
            "ro", datetime.date(2026, 11, 30), [0, 1, 2, 3, 4], 1,
            today=datetime.date(2026, 12, 1),
        )
        self.assertEqual(rows[1][1].text, "›Ma 1 •")

        rows = self.functions.week_view_keyboard(
            "ro", datetime.date(2026, 11, 30), [0, 1, 2, 3, 4], 1,
            today=datetime.date(2026, 12, 1), header_id=77,
        )
        self.assertEqual(rows[0][1].type.data, b"w:2026-11-30:1:77")
        self.assertEqual(rows[2][0].type.data, b"w:today:77")

    def test_header_marks_today_and_names_the_week(self):
        text = self.day_text([], datetime.date(2026, 12, 1),
                             datetime.datetime(2026, 12, 1, 10, 0))
        self.assertTrue(text.startswith(
            "<b>Marți, 01.12</b> · azi\n<i>Săptămâna curentă · Impară</i>"))
        text = self.day_text([], datetime.date(2026, 12, 7), offset=1)
        self.assertTrue(text.startswith(
            "<b>Luni, 07.12</b>\n<i>Săptămâna viitoare · Pară</i>"))
        text = self.day_text([], datetime.date(2026, 12, 14), offset=2)
        self.assertIn("<i>14.12 – 20.12 · Impară</i>", text)

    def test_pairs_have_tags_details_breaks_and_now_marker(self):
        courses = [
            (1, "c. Programare Web\nPopa A.\n3-101"),
            (2, "sem. Programare Web\nPopa A.\n412"),
            (5, "lab. Baze de date\nCeban I.\n509"),
        ]
        text = self.day_text(courses, datetime.date(2026, 11, 30),
                             datetime.datetime(2026, 11, 30, 10, 0))
        self.assertIn("<code>#1 08:00–09:30</code>\n<code>│</code> 🎙️ <b>Programare Web</b>", text)
        self.assertIn("<blockquote><code>#2 09:45–11:15</code> → acum\n<code>│</code> 📖 <b>Programare Web</b>"
                      "\n<code>└</code> 412 · Popa A.</blockquote>\n⏸ pauză 4h", text)
        self.assertIn("<code>#5 15:15–16:45</code>\n<code>│</code> 🌕 <b>Baze de date</b>", text)
        self.assertEqual(text.count("→ acum"), 1)
        # No blank line after the running class.
        self.assertNotIn("</blockquote>\n\n", text)
        # The 30-minute lunch break is not a gap; two hours is.
        self.assertNotIn("pauză", self.day_text([(3, "x"), (4, "y")]))
        self.assertIn("⏸ pauză 2h", self.day_text([(1, "x"), (3, "y")]))
        # Other days never get the marker.
        self.assertNotIn("→ acum", self.day_text(courses, datetime.date(2026, 12, 1),
                                            datetime.datetime(2026, 11, 30, 10, 0)))

    def test_empty_day_text_in_all_languages(self):
        phrases = {"ro": "Liber", "en": "Free", "ru": "Свободно"}
        day_names = {"ro": "Luni", "en": "Monday", "ru": "Понедельник"}
        for lang, phrase in phrases.items():
            with self.subTest(lang=lang):
                text = self.day_text([], lang=lang)
                self.assertIn(f"<b>{day_names[lang]}, 30.11</b>", text)
                self.assertTrue(text.endswith("\n\n" + phrase))

    def test_longest_realistic_day_stays_under_telegram_limit(self):
        raw = "c. " + "x" * 200 + "\nName A.\n101"
        text = self.day_text([(index, raw) for index in range(1, 8)])
        self.assertLess(len(text), 4096)

    def test_reply_keyboard_has_two_rows(self):
        for lang in ("ro", "en", "ru"):
            with self.subTest(lang=lang):
                rows = self.functions.build_bot_kb(lang)
                self.assertEqual([len(row) for row in rows], [2, 2])
                self.assertEqual(rows[0][0].button.text,
                                 self.functions.get_text(lang, "btn_orar"))
                self.assertEqual(rows[0][1].button.text,
                                 self.functions.get_text(lang, "btn_settings"))
                self.assertEqual(rows[1][0].text, "SIMU📚")
                self.assertEqual(rows[1][1].type.url,
                                 "https://fcim.utm.md/procesul-de-studii/orar")


class OrarScriptTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import handlers.db as db
        import functions
        from localization import get_text, load_locales, SUPPORTED_LANGS
        from telethon import types
        from telethon.errors import MessageNotModifiedError
        load_locales()
        self.db = db
        self.functions = functions
        self.get_text = get_text
        self.supported_langs = SUPPORTED_LANGS
        self.types = types
        self.message_not_modified = MessageNotModifiedError
        self.user = {"group_n": "SAMPLE", "subgrupa": 0, "year_s": 1}
        self.scope = self.load_scripts()
        self.scope["_orar_payload_real"] = self.scope["_orar_payload"]
        self.scope["_orar_callback_payload_real"] = self.scope["_orar_callback_payload"]
        self.scope["_orar_payload"] = Mock()
        self.scope["_orar_callback_payload"] = Mock()

    def load_scripts(self):
        body = _script_body(
            names={
                "OrarNoGroup", "OrarUnavailable",
                "_orar_user", "_orar_default_date", "_orar_week_offset",
                "_orar_date", "_orar_render", "_orar_payload",
                "_orar_callback_payload", "orar_command", "week_view_callback",
            },
        )
        scope = {
            "datetime": datetime,
            "moldova_tz": self.functions.moldova_tz,
            "group_has_courses": Mock(return_value=True),
            "last_course_end": Mock(return_value=None),
            "next_course_date": Mock(return_value=None),
            "week_view_days": Mock(return_value=[0, 1, 2, 3, 4]),
            "week_view_header": self.functions.week_view_header,
            "week_view_text": self.functions.week_view_text,
            "week_view_keyboard": self.functions.week_view_keyboard,
            "db": SimpleNamespace(get_user_for_delivery=Mock(return_value=self.user)),
            "format_id": self.functions.format_id,
            "get_text": self.get_text,
            "client": AsyncMock(),
            "functions": SimpleNamespace(messages=SimpleNamespace(
                SetTypingRequest=lambda **kwargs: object())),
            "types": self.types,
            "is_rate_limited": Mock(return_value=False),
            "_get_sender_id_and_lang": AsyncMock(return_value=(42, "ro")),
            "send_logs": Mock(),
            "MessageNotModifiedError": self.message_not_modified,
            "ORAR_TEXTS": {
                self.get_text(lang, "btn_orar") for lang in self.supported_langs
            },
            "OLD_REPLY_TEXTS": {
                self.get_text(lang, key)
                for lang in self.supported_langs
                for key in ("btn_today", "btn_tomorrow", "btn_current_week", "btn_next_week")
            },
            "build_bot_kb": self.functions.build_bot_kb,
            "profile_carrier": self.functions.profile_carrier,
        }
        return _exec_script(body, scope)

    def test_default_day_keeps_today_while_a_class_remains(self):
        now = datetime.datetime(2026, 11, 30, 10, 0)
        self.scope["last_course_end"].return_value = datetime.time(11, 15)
        self.assertEqual(
            self.scope["_orar_default_date"](self.user, now),
            datetime.date(2026, 11, 30),
        )
        self.scope["next_course_date"].assert_not_called()

    def test_default_day_moves_to_the_next_non_empty_day(self):
        now = datetime.datetime(2026, 11, 30, 12, 0)
        self.scope["last_course_end"].return_value = datetime.time(11, 15)
        self.scope["next_course_date"].return_value = datetime.date(2026, 12, 1)
        self.assertEqual(
            self.scope["_orar_default_date"](self.user, now),
            datetime.date(2026, 12, 1),
        )
        self.scope["next_course_date"].assert_called_once_with(
            datetime.date(2026, 12, 1),
            datetime.date(2026, 12, 13),
            "SAMPLE", 0, 1,
        )

    def test_sunday_start_scans_only_current_and_next_week(self):
        now = datetime.datetime(2026, 12, 6, 12, 0)
        self.scope["next_course_date"].return_value = datetime.date(2026, 12, 7)
        self.assertEqual(
            self.scope["_orar_default_date"](self.user, now),
            datetime.date(2026, 12, 7),
        )
        self.scope["next_course_date"].assert_called_once_with(
            datetime.date(2026, 12, 7),
            datetime.date(2026, 12, 13),
            "SAMPLE", 0, 1,
        )

    def test_missing_group_and_unavailable_schedule_raise_different_errors(self):
        with self.assertRaises(self.scope["OrarNoGroup"]):
            self.scope["_orar_default_date"](
                {"group_n": "", "subgrupa": 0, "year_s": 1},
                datetime.datetime(2026, 11, 30, 10, 0),
            )
        self.scope["group_has_courses"].assert_not_called()

        self.scope["group_has_courses"].return_value = False
        with self.assertRaises(self.scope["OrarUnavailable"]) as caught:
            self.scope["_orar_default_date"](
                self.user, datetime.datetime(2026, 11, 30, 10, 0),
            )
        self.assertEqual(caught.exception.args[0], "SAMPLE")

        self.scope["group_has_courses"].side_effect = ValueError("unknown group")
        with self.assertRaises(self.scope["OrarUnavailable"]):
            self.scope["_orar_default_date"](
                self.user, datetime.datetime(2026, 11, 30, 10, 0),
            )

    def test_fallback_opens_today_when_it_has_a_tab(self):
        now = datetime.datetime(2026, 11, 30, 12, 0)
        self.scope["week_view_days"].return_value = [0, 1, 2, 3, 4]
        self.assertEqual(
            self.scope["_orar_default_date"](self.user, now),
            datetime.date(2026, 11, 30),
        )

    def test_fallback_opens_next_monday_when_today_has_no_tab(self):
        saturday = datetime.datetime(2026, 12, 5, 12, 0)
        self.scope["week_view_days"].return_value = [0, 1, 2, 3, 4]
        self.assertEqual(
            self.scope["_orar_default_date"](self.user, saturday),
            datetime.date(2026, 12, 7),
        )
        self.scope["week_view_days"].return_value = [0, 1, 2, 3, 4, 5]
        self.assertEqual(
            self.scope["_orar_default_date"](self.user, saturday),
            datetime.date(2026, 12, 5),
        )

    def test_week_offset_and_callback_date(self):
        now = datetime.datetime(2026, 12, 2, 10, 0)
        self.assertEqual(
            self.scope["_orar_week_offset"](datetime.date(2026, 12, 4), now), 0)
        self.assertEqual(
            self.scope["_orar_week_offset"](datetime.date(2026, 12, 7), now), 1)
        self.assertEqual(
            self.scope["_orar_week_offset"](datetime.date(2026, 11, 23), now), -1)
        self.assertEqual(
            self.scope["_orar_date"](now, "w:2027-03-01:2"), datetime.date(2027, 3, 3))
        for data in ("w:2026-12-01:0", "w:2026-13-01:0"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.scope["_orar_date"](now, data)

    def test_azi_uses_default_date_and_old_callback_still_works(self):
        now = datetime.datetime(2026, 12, 2, 10, 0)
        render = Mock(return_value=("BODY", [["day"]]))
        default = Mock(return_value=datetime.date(2026, 12, 3))
        self.scope["_orar_render"] = render
        self.scope["_orar_default_date"] = default
        self.scope["_orar_callback_payload_real"](42, "ro", "w:today", now)
        default.assert_called_once_with(self.user, now)
        self.assertEqual(render.call_args.args[2], datetime.date(2026, 12, 3))

        render.reset_mock()
        self.scope["_orar_callback_payload_real"](42, "ro", "wv:1:2", now)
        self.assertEqual(render.call_args.args[2], datetime.date(2026, 12, 9))

    def test_saturday_fallback_to_monday_when_target_week_has_no_tab(self):
        self.scope["week_view_days"].return_value = [0, 1, 2, 3, 4]
        now = datetime.datetime(2026, 12, 5, 10, 0)
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.object(self.functions, "get_daily_courses", return_value=[]):
            body, buttons = self.scope["_orar_render"](
                self.user, "ro", datetime.date(2026, 12, 5), now,
            )
            self.assertIn("<b>Luni, 30.11</b>", body)
            self.assertIn("Liber", body)
            self.assertEqual(buttons[1][0].text, "›Lu 30")
            self.assertEqual(buttons[0][1].type.data, b"w:2026-11-30:0")

            body, buttons = self.scope["_orar_render"](
                self.user, "ro", datetime.date(2026, 12, 12), now,
            )
        self.assertIn("<b>Luni, 07.12</b>", body)
        self.assertIn("Săptămâna viitoare", body)

    async def test_orar_handler_sends_carrier_and_card(self):
        self.scope["_orar_payload"].return_value = (
            datetime.date(2026, 12, 1), "BODY", [["day"], ["week"]],
        )
        await self.scope["orar_command"](SimpleNamespace(raw_text="/orar"))
        calls = self.scope["client"].send_message.await_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].args, (42, "SAMPLE · fără subgrupă · anul 1"))
        self.assertTrue(calls[0].kwargs["silent"])
        self.assertNotIn("buttons", calls[0].kwargs)
        self.assertEqual(calls[1].args, (42, "BODY"))
        self.assertEqual(calls[1].kwargs["buttons"], [["day"], ["week"]])
        self.assertTrue(calls[1].kwargs["silent"])

    async def test_orar_reply_button_refreshes_reply_keyboard(self):
        self.scope["_orar_payload"].return_value = (
            datetime.date(2026, 12, 1), "BODY", [["day"]],
        )
        event = SimpleNamespace(raw_text=self.get_text("ro", "btn_orar"))
        await self.scope["orar_command"](event)
        calls = self.scope["client"].send_message.await_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].args, (42, "SAMPLE · fără subgrupă · anul 1"))
        self.assertTrue(calls[0].kwargs["silent"])
        buttons = calls[0].kwargs["buttons"]
        self.assertEqual([len(row) for row in buttons], [2, 2])
        self.assertEqual(
            [getattr(button, "button", button).text for button in buttons[0]],
            ["Orar 📅", "Setări ⚙️"],
        )
        self.assertEqual(
            [getattr(button, "button", button).text for button in buttons[1]],
            ["SIMU📚", "Web 🌐"],
        )

    async def test_old_reply_label_refreshes_reply_keyboard(self):
        self.scope["_orar_payload"].return_value = (
            datetime.date(2026, 12, 1), "BODY", [["day"]],
        )
        event = SimpleNamespace(raw_text=self.get_text("ro", "btn_today"))
        await self.scope["orar_command"](event)
        calls = self.scope["client"].send_message.await_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0].args, (42, "SAMPLE · fără subgrupă · anul 1"))
        self.assertTrue(calls[0].kwargs["silent"])
        self.assertEqual(calls[1].args, (42, "BODY"))
        buttons = calls[0].kwargs["buttons"]
        self.assertEqual([len(row) for row in buttons], [2, 2])
        self.assertEqual(
            [getattr(button, "button", button).text for button in buttons[0]],
            ["Orar 📅", "Setări ⚙️"],
        )
        self.assertEqual(
            [getattr(button, "button", button).text for button in buttons[1]],
            ["SIMU📚", "Web 🌐"],
        )

    async def test_old_reply_label_error_attaches_reply_keyboard(self):
        self.scope["_orar_payload"].side_effect = self.scope["OrarNoGroup"]()
        event = SimpleNamespace(raw_text=self.get_text("ro", "btn_tomorrow"))
        await self.scope["orar_command"](event)
        call = self.scope["client"].send_message.await_args
        self.assertEqual(call.args, (42, self.get_text("ro", "error_no_group")))
        buttons = call.kwargs["buttons"]
        self.assertEqual([len(row) for row in buttons], [2, 2])
        self.assertEqual(
            [getattr(button, "button", button).text for button in buttons[0]],
            ["Orar 📅", "Setări ⚙️"],
        )
        self.assertEqual(
            [getattr(button, "button", button).text for button in buttons[1]],
            ["SIMU📚", "Web 🌐"],
        )

    async def test_orar_handler_has_three_distinct_error_replies(self):
        cases = (
            (self.scope["OrarNoGroup"](), "error_no_group"),
            (self.scope["OrarUnavailable"]("TI-241"), "schedule_unavailable"),
            (RuntimeError("database down"), "schedule_error"),
        )
        for error, key in cases:
            with self.subTest(key=key):
                self.scope["client"].reset_mock()
                self.scope["_orar_payload"].side_effect = error
                await self.scope["orar_command"](SimpleNamespace())
                text = self.scope["client"].send_message.call_args.args[1]
                if key == "schedule_unavailable":
                    self.assertEqual(
                        text,
                        self.get_text("ro", "schedule_unavailable", group="TI-241"),
                    )
                else:
                    self.assertEqual(text, self.get_text("ro", key))

    async def test_callback_edits_card(self):
        self.scope["_orar_callback_payload"].return_value = (
            datetime.date(2026, 12, 7), "BODY", [["day"]],
        )
        event = SimpleNamespace(data=b"w:2026-12-07:2",
                                edit=AsyncMock(), answer=AsyncMock())
        await self.scope["week_view_callback"](event)
        event.edit.assert_awaited_once_with(
            "BODY", parse_mode="HTML", buttons=[["day"]],
        )
        event.answer.assert_awaited_once_with()
        self.scope["client"].edit_message.assert_not_awaited()
        self.scope["client"].send_message.assert_not_awaited()

    async def test_active_tap_swallows_message_not_modified(self):
        self.scope["_orar_callback_payload"].return_value = (
            datetime.date(2026, 11, 30), "BODY", [["day"]],
        )
        event = SimpleNamespace(
            data=b"w:2026-11-30:2",
            edit=AsyncMock(side_effect=self.message_not_modified(request=object())),
            answer=AsyncMock(),
        )
        await self.scope["week_view_callback"](event)
        event.answer.assert_awaited_once_with()
        self.scope["client"].edit_message.assert_not_awaited()

    async def test_callback_errors_are_alerts(self):
        cases = (
            (self.scope["OrarNoGroup"](), "error_no_group"),
            (self.scope["OrarUnavailable"]("TI-241"), "schedule_unavailable"),
            (RuntimeError("database down"), "schedule_error"),
        )
        for error, key in cases:
            with self.subTest(key=key):
                event = SimpleNamespace(
                    data=b"w:today", edit=AsyncMock(), answer=AsyncMock(),
                )
                self.scope["_orar_callback_payload"].side_effect = error
                await self.scope["week_view_callback"](event)
                expected = (self.get_text("ro", "schedule_unavailable", group="TI-241")
                            if key == "schedule_unavailable"
                            else self.get_text("ro", key))
                event.answer.assert_awaited_once_with(expected, alert=True)
                event.edit.assert_not_awaited()

    def test_pattern_matches_orar_and_old_reply_labels_only(self):
        body = _script_body(
            names={"_alternation"},
            assignments={"ORAR_TEXTS", "OLD_REPLY_TEXTS", "ORAR_PATTERN"},
        )
        scope = _exec_script(body, {
            "re": re,
            "get_text": self.get_text,
            "SUPPORTED_LANGS": self.supported_langs,
        })
        pattern = scope["ORAR_PATTERN"]
        labels = set(scope["ORAR_TEXTS"]) | set(scope["OLD_REPLY_TEXTS"])
        for text in ("/orar", "/orar@orar_bot", *labels):
            with self.subTest(text=text):
                self.assertIsNotNone(re.match(pattern, text))
        for text in ("/today", "/tomorrow", "/curr_week", "/next_week",
                     "/orar monday", "Orar 📅 extra"):
            with self.subTest(text=text):
                self.assertIsNone(re.match(pattern, text))

    def test_old_schedule_handlers_are_gone(self):
        tree = ast.parse(Path("src/script.py").read_text(encoding="utf-8"))
        names = {node.name for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertTrue({"mainee", "azii", "sapt_curr", "sapt_viit"}.isdisjoint(names))

    async def test_set_bot_commands_registers_the_new_menu(self):
        body = _script_body(
            names={"register_bot_commands"}, assignments={"BOT_COMMANDS"},
        )
        request = Mock()
        scope = _exec_script(body, {
            "types": self.types,
            "functions": SimpleNamespace(bots=SimpleNamespace(
                SetBotCommandsRequest=request)),
            "client": AsyncMock(),
            "send_logs": Mock(),
        })
        await scope["register_bot_commands"]()
        request.assert_called_once()
        kwargs = request.call_args.kwargs
        self.assertEqual(kwargs["lang_code"], "")
        self.assertEqual(
            [command.command for command in kwargs["commands"]],
            ["help", "settings", "contacts", "orar", "hours",
             "donations", "version", "admin_help"],
        )
        self.assertNotIn("today", [command.command for command in kwargs["commands"]])
        self.assertEqual(kwargs["commands"][3].description, "interactive schedule")

        request.side_effect = RuntimeError("telegram down")
        await scope["register_bot_commands"]()
        scope["send_logs"].assert_called()


if __name__ == "__main__":
    unittest.main()
