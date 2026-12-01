import ast
import datetime
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from test_upload_status import setUpModule, tearDownModule


class CardFormattingTests(unittest.TestCase):
    def setUp(self):
        import handlers.db
        import functions
        from localization import load_locales
        load_locales()
        self.functions = functions

    def test_class_block_has_no_icons_and_keeps_tags(self):
        raw = "c. Baze de date\n6-2\nSaranciuc D."
        from course_classification import classify
        text = self.functions.format_class_block(
            3, raw, {raw: classify(raw)}, "ro",
        )
        self.assertIn("<code>#3 11:30–13:00</code>\n<code>│</code> 🎙️ <b>Baze de date</b>", text)
        self.assertIn("<code>└</code> 6-2 · Saranciuc D.", text)
        for glyph in ("🏫", "🧑‍🏫"):
            self.assertNotIn(glyph, text)

    def test_missing_type_defaults_to_sem(self):
        raw = "PD\n502\nRusu M."
        from course_classification import classify
        text = self.functions.format_class_block(
            1, raw, {raw: classify(raw)}, "ro",
        )
        self.assertIn("<code>│</code> 📖 <b>PD</b>", text)

    def test_multiple_rooms_and_teachers_use_slashes(self):
        raw = "DAS\nPoștaru A.\nZaica M.\n113\n114"
        from course_classification import classify
        text = self.functions.format_class_block(
            1, raw, {raw: classify(raw)}, "ro",
        )
        self.assertIn("<code>└</code> 113 / 114 · Poștaru A. / Zaica M.", text)

    def test_half_lab_tag_and_whole_lab_tag(self):
        from course_classification import classify
        half = "Lab. 0.5 gr.\nIoT\nLitra D.\nA01"
        whole = "lab. CDE\nLitra D.\nA03"
        self.assertIn("🌕 0.5", self.functions.format_class_block(
            1, half, {half: classify(half)}, "ro"))
        self.assertIn("🌕", self.functions.format_class_block(
            1, whole, {whole: classify(whole)}, "ro"))

    def test_half_lab_tag_covers_workbook_variants_and_numeric_boundary(self):
        from course_classification import classify
        variants = (
            "lab. 0.5 gr. Fizica Strucova T.\n303 /304",
            "lab. CDE 0,5 gr. Litra D. 420",
        )
        for raw in variants:
            with self.subTest(raw=raw):
                self.assertIn("🌕 0.5", self.functions.format_class_block(
                    1, raw, {raw: classify(raw)}, "ro"))
        ten = "lab. 10.5 gr. Fizica Strucova T.\n303 /304"
        self.assertNotIn("🌕 0.5", self.functions.format_class_block(
            1, ten, {ten: classify(ten)}, "ro"))

    def test_split_class_uses_one_time_line_and_numbering(self):
        raw = ("1) c. Programarea declarativă\nRusu M.\n6-2\n"
               "2) sem. Programarea declarativă\nSaranciuc D.\n3-3")
        from course_classification import classify
        text = self.functions.format_class_block(
            4, raw, {raw: classify(raw)}, "ro",
        )
        self.assertTrue(text.startswith("<code>#4 13:30–15:00</code>\n<code>│</code> 🎙️ <b>1) Programarea declarativă</b>"))
        self.assertIn("<code>│</code> 🎙️ <b>1) Programarea declarativă</b>", text)
        self.assertIn("<code>│</code> 📖 <b>2) Programarea declarativă</b>", text)
        self.assertEqual(text.count("13:30–15:00"), 1)

    def test_hours_always_keep_coffee_and_lunch_icons(self):
        for lang in ("ro", "en", "ru"):
            text = self.functions.format_hours(lang)
            self.assertIn("☕", text)
            self.assertIn("🍽️", text)
            self.assertTrue(text.endswith("#7 · 18:45–20:15"))


class DailyCourseFilterTests(unittest.TestCase):
    class Cell:
        def __init__(self, row, column, value):
            self.row, self.column, self.value = row, column, value

    class Sheet:
        max_row = 14
        merged_cells = SimpleNamespace(ranges=[])

        def __init__(self, courses):
            self.courses = courses

        def cell(self, row, column):
            if column == 1 and row == 1:
                value = "Luni"
            elif column == 2:
                value = f"{row}.00-{row}.30"
            else:
                value = self.courses.get(row) if column == 3 else None
            return DailyCourseFilterTests.Cell(row, column, value)

    def setUp(self):
        import handlers.db
        import functions
        from localization import load_locales
        load_locales()
        self.functions = functions
        functions.clear_schedule_caches()

    def test_whitespace_only_cell_is_skipped_by_card_path(self):
        sheet = self.Sheet({1: "   ", 2: "PD\n502\nRusu M."})
        courses = self.functions.get_daily_courses(sheet, 0, 3, 0, 0)
        self.assertEqual([raw for _, raw in courses], ["PD\n502\nRusu M."])
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(sheet, ["TI-241"])):
            text = self.functions.week_view_text(
                datetime.date(2026, 11, 30), 0, "TI-241", 0, "ro",
            )
        self.assertIn("PD", text)
        self.assertNotIn("Liber", text)


class DayCardTests(unittest.TestCase):
    def setUp(self):
        import handlers.db
        import functions
        from localization import load_locales
        load_locales()
        self.functions = functions

    def render(self, courses, target=datetime.date(2026, 12, 1), now=None):
        from course_classification import classify
        sheet = object()
        classified = {raw: classify(raw) for _, raw in courses}
        with patch.object(self.functions, "get_schedule_and_groups",
                          return_value=(sheet, ["TI-241"])), \
                patch.object(self.functions, "get_daily_courses", return_value=courses), \
                patch.dict(self.functions.classifications_by_schedule,
                           {id(sheet): classified}):
            return self.functions.week_view_text(
                target, 0, "TI-241", 0, "ro", now,
            )

    def test_header_gap_running_and_no_blank_after_current(self):
        courses = [
            (1, "PD\n502\nRusu M."),
            (3, "c. Baze de date\n6-2\nSaranciuc D."),
            (5, "lab. Programarea declarativă\n3-3 Amdaris\nRusu M."),
        ]
        text = self.render(courses, datetime.date(2026, 12, 1),
                           datetime.datetime(2026, 12, 1, 12, 0))
        self.assertTrue(text.startswith(
            "<b>Marți, 01.12</b> · azi\n<i>Săptămâna curentă · Impară</i>"))
        self.assertIn("⏸ pauză 2h", text)
        self.assertIn("📖", text)
        self.assertIn("🎙️", text)
        self.assertIn("→ acum", text)
        self.assertIn("🌕", text)
        self.assertNotIn("</blockquote>\n\n", text)

    def test_empty_day_is_liber(self):
        text = self.render([], datetime.date(2026, 12, 1))
        self.assertTrue(text.endswith("\n\nLiber"))


class ReminderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = {"SENDER": "U42", "group_n": "SAMPLE", "subgrupa": 0,
                     "year_s": 1, "lang": "ro", "noti": 1, "ban": 0,
                     "delivery_status": "unknown"}
        self.prepared = []

        async def dispatch(sender, text, **kwargs):
            prepare = kwargs.get("delivery_prepare")
            if prepare:
                self.prepared.append(prepare())
            return object()

        self.client = SimpleNamespace(send_message=AsyncMock(side_effect=dispatch))
        self.scope = self.load({
            "db": SimpleNamespace(get_user_for_delivery=Mock(return_value=self.user)),
            "client": self.client,
            "date_has_courses": Mock(return_value=True),
            "week_view_text": Mock(return_value="CARD"),
            "week_view_days": Mock(return_value=[0, 1, 2, 3, 4]),
            "week_view_keyboard": Mock(return_value=[["keys"]]),
            "_orar_week_offset": Mock(return_value=0),
            "reminder_eligible": lambda user, **_kwargs: True,
            "print_next_course": Mock(return_value="COURSE"),
            "get_text": Mock(side_effect=lambda lang, key, **kw: kw.get(
                "course", key)),
            "format_id": lambda sender: "U42",
            "send_logs": Mock(),
            "SUPPORTED_LANGS": ("ro", "en", "ru"),
            "DEFAULT_LANG": "ro",
            "pd": SimpleNamespace(isna=lambda value: False),
            "datetime": datetime,
            "moldova_tz": self._tz(),
        })

    def _tz(self):
        import pytz
        return pytz.timezone("Europe/Chisinau")

    def load(self, scope):
        names = {"send_tomorrow_recipient", "send_notification"}
        tree = ast.parse(Path("src/script.py").read_text(encoding="utf-8"))
        nodes = [node for node in tree.body
                 if isinstance(node, ast.AsyncFunctionDef) and node.name in names]
        for node in nodes:
            node.decorator_list = []
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "src/script.py", "exec"), scope)
        return scope

    async def test_tomorrow_reminder_returns_card_and_keyboard(self):
        result = await self.scope["send_tomorrow_recipient"](42, datetime.date(2026, 12, 1))
        self.assertTrue(result)
        self.assertEqual(self.prepared[0], ("CARD", {"buttons": [["keys"]]}))
        self.scope["week_view_keyboard"].assert_called_once()
        args = self.scope["week_view_keyboard"].call_args
        self.assertEqual(args.args[:4], ("ro", datetime.date(2026, 11, 30),
                                         [0, 1, 2, 3, 4], 1))
        self.assertIsNone(args.kwargs["today"])

    async def test_next_class_fresh_read_failure_skips_reminder(self):
        with patch.object(self.scope["db"], "get_user_for_delivery",
                          side_effect=RuntimeError("offline")):
            result = await self.scope["send_notification"](
                42, (1, "SAMPLE", 0, 3, 0, "ro", 1))
        self.assertFalse(result)
        self.scope["print_next_course"].assert_not_called()
        self.assertEqual(self.prepared, [])

    async def test_tomorrow_fresh_read_failure_skips_reminder(self):
        with patch.object(self.scope["db"], "get_user_for_delivery",
                          side_effect=RuntimeError("offline")):
            result = await self.scope["send_tomorrow_recipient"](
                42, datetime.date(2026, 12, 1))
        self.assertFalse(result)
        self.scope["week_view_text"].assert_not_called()
        self.assertEqual(self.prepared, [])

    async def test_tomorrow_rechecks_opt_out_before_dispatch(self):
        import functions

        async def dispatch(sender, text, **kwargs):
            self.user["noti"] = 0
            ready = kwargs["delivery_prepare"]()
            self.prepared.append(ready)
            return object() if ready is not None else None

        self.client.send_message.side_effect = dispatch
        with patch.object(functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE"])), \
                patch.dict(self.scope, {"reminder_eligible": functions.reminder_eligible}):
            result = await self.scope["send_tomorrow_recipient"](
                42, datetime.date(2026, 12, 1))
        self.assertFalse(result)
        self.assertEqual(self.prepared, [None])

    async def test_waiting_reminders_recheck_language_and_group(self):
        import asyncio
        import functions
        waiting, release = asyncio.Event(), asyncio.Event()
        count = 0

        async def dispatch(sender, text, **kwargs):
            nonlocal count
            count += 1
            if count == 2:
                waiting.set()
            await release.wait()
            ready = kwargs["delivery_prepare"]()
            self.prepared.append(ready)
            return object() if ready is not None else None

        self.client.send_message.side_effect = dispatch
        prepared = (1, "SAMPLE", 0, 3, 0, "ro", 1)
        with patch.object(functions, "get_schedule_and_groups",
                          return_value=(object(), ["SAMPLE", "OTHER"])), \
                patch.dict(self.scope, {"reminder_eligible": functions.reminder_eligible}):
            course = asyncio.create_task(
                self.scope["send_notification"](42, prepared))
            tomorrow = asyncio.create_task(
                self.scope["send_tomorrow_recipient"](42, datetime.date(2026, 12, 1)))
            await waiting.wait()
            self.user["lang"] = "ru"
            release.set()
            self.assertEqual(await asyncio.gather(course, tomorrow), [True, True])
            self.assertEqual(self.scope["print_next_course"].call_args.args[5], "ru")
            self.assertEqual(self.scope["week_view_text"].call_args.args[4], "ru")
            self.user["group_n"] = "OTHER"
            self.assertFalse(await self.scope["send_notification"](42, prepared))

    async def test_next_class_reminder_has_no_emoji_argument(self):
        result = await self.scope["send_notification"](
            42, (1, "SAMPLE", 0, 3, 0, "ro", 1))
        self.assertTrue(result)
        self.assertEqual(self.prepared[0], "COURSE")
        self.scope["print_next_course"].assert_called_once_with(
            1, "SAMPLE", 0, 3, 0, "ro", study_year=1)


class NextCourseReminderTests(unittest.TestCase):
    def test_unclassified_cell_keeps_escaped_raw_text(self):
        import functions
        from html import escape
        from localization import load_locales
        load_locales()
        functions.clear_schedule_caches()
        raw = "sem. PC Rotari A. 201"
        sheet = object()
        with patch.object(functions, "get_schedule_and_groups",
                          return_value=(sheet, ["TI-241"])), \
                patch.object(functions, "get_daily_courses", return_value=[(3, raw)]), \
                patch.dict(functions.classifications_by_schedule,
                           {id(sheet): {raw: {"status": "unclassified"}}}):
            text = functions.print_next_course(0, "TI-241", 0, 3, 0, "ro")
        self.assertEqual(text, escape(raw))
        self.assertNotIn("<b>", text)


class RemovedEmojiTests(unittest.TestCase):
    def test_emoji_command_and_db_helpers_are_gone(self):
        import handlers.db as db
        tree = ast.parse(Path("src/script.py").read_text(encoding="utf-8"))
        names = {node.name for node in tree.body
                 if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertTrue({"emoji_command", "emoji_callback", "emoji_button"}.isdisjoint(names))
        self.assertFalse(hasattr(db, "get_user_emoji"))
        self.assertFalse(hasattr(db, "set_user_emoji"))


if __name__ == "__main__":
    unittest.main()
