import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import handlers.db as db  # noqa: E402
import functions  # noqa: E402
import handlers.group_handlers as group  # noqa: E402
from localization import get_text, load_locales  # noqa: E402


class ProfileCarrierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_locales()

    def test_carrier_matches_schedule_header(self):
        user = {"group_n": "TI-241", "subgrupa": 2, "year_s": 3}
        self.assertEqual(
            functions.profile_carrier(user, "ro"),
            "TI-241 · subgrupa 2 · anul 3",
        )

    def test_no_subgroup_and_no_group(self):
        self.assertEqual(
            functions.profile_carrier({"group_n": "TI-241", "subgrupa": 0, "year_s": 3}, "ro"),
            "TI-241 · fără subgrupă · anul 3",
        )
        self.assertEqual(
            functions.profile_carrier({"group_n": "none", "subgrupa": 0, "year_s": 0}, "ro"),
            "Grupa nu este aleasă",
        )


class SettingsHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        load_locales()
        self.client = AsyncMock()
        self.handlers = {}
        self.client.on = Mock(
            side_effect=lambda _: lambda handler: self.handlers.setdefault(handler.__name__, handler)
        )
        group.register_group_handlers(
            self.client,
            {b"ye1": "  1  "},
            {"1": {b"ti1": "  TI  "}},
            {"1": {"TI1": {b"g1": "  TI-241  "}}},
        )
        self.user = {
            "group_n": "TI-241",
            "subgrupa": 2,
            "year_s": 3,
            "noti": 1,
            "lang": "ro",
        }
        self.holiday = patch.object(group.db, "get_app_setting", return_value="0")
        self.holiday.start()
        self.addCleanup(self.holiday.stop)
        group.temp_selection.clear()

    def event(self, data=None, message_id=1):
        return SimpleNamespace(
            sender_id=42,
            message_id=message_id,
            data=data,
            answer=AsyncMock(),
            edit=AsyncMock(),
            delete=AsyncMock(),
            get_sender=AsyncMock(return_value=SimpleNamespace(first_name="Ion")),
        )

    def patch_runtime(self, **overrides):
        defaults = {
            "is_rate_limited": False,
            "get_user_lang": "ro",
            "is_user_exists": True,
            "add_new_user": True,
            "get_user_for_delivery": self.user,
        }
        defaults.update(overrides)
        return (
            patch.object(group, "_get_sender_id_and_lang", new=AsyncMock(return_value=(42, "ro"))),
            patch.object(group, "is_rate_limited", return_value=defaults["is_rate_limited"]),
            patch.object(group, "get_user_lang", return_value=defaults["get_user_lang"]),
            patch.object(group.db, "is_user_exists", return_value=defaults["is_user_exists"]),
            patch.object(group.db, "add_new_user", return_value=defaults["add_new_user"]),
            patch.object(group.db, "get_user_for_delivery", return_value=defaults["get_user_for_delivery"]),
            patch.object(group.db, "update_user_field", return_value=True),
        )

    async def test_settings_command_sends_card(self):
        patches = self.patch_runtime()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            await self.handlers["settings_command"](self.event())

        self.client.send_message.assert_awaited_once()
        text = self.client.send_message.await_args.args[1]
        self.assertIn("TI-241 · subgrupa 2 · anul 3", text)
        self.assertIn("Limba: RO · Notificări: pornite", text)
        self.assertIn(get_text("ro", "settings_notif_legend"), text)
        buttons = self.client.send_message.await_args.kwargs["buttons"]
        self.assertEqual([len(row) for row in buttons], [2, 2])
        self.assertEqual(
            [button.text for row in buttons for button in row],
            [
                get_text("ro", "btn_settings_group"),
                get_text("ro", "btn_settings_subgroup"),
                get_text("ro", "btn_settings_language"),
                get_text("ro", "btn_settings_notif_on"),
            ],
        )

    async def test_settings_card_shows_holiday_pause(self):
        patches = self.patch_runtime()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6], \
                patch.object(group.db, "get_app_setting", return_value="1"):
            await self.handlers["settings_command"](self.event())

        text = self.client.send_message.await_args.args[1]
        self.assertIn(get_text("ro", "settings_holiday_pause"), text)

    async def test_stale_callback_offers_settings_and_group_restart(self):
        group.temp_selection.clear()
        patches = self.patch_runtime()
        event = self.event(data=b"group_year_ye1")
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            await self.handlers["year_callback"](event)

        event.edit.assert_awaited_once()
        self.assertEqual(event.edit.await_args.args[0], get_text("ro", "group_session_expired"))
        labels = [button.text for row in event.edit.await_args.kwargs["buttons"] for button in row]
        self.assertEqual(labels, [
            get_text("ro", "btn_settings"),
            get_text("ro", "btn_choose_group"),
        ])

    async def test_settings_creates_missing_user(self):
        patches = self.patch_runtime(is_user_exists=False)
        with patches[0], patches[1], patches[2], patches[3], patches[4] as add_user, patches[5], patches[6]:
            await self.handlers["settings_command"](self.event())

        add_user.assert_called_once_with(functions.format_id(42))
        self.client.send_message.assert_awaited_once()

    async def test_settings_notification_toggle_disables(self):
        patches = self.patch_runtime()
        event = self.event(data=b"settings_noti")
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6] as update:
            await self.handlers["settings_noti"](event)

        update.assert_called_once_with(functions.format_id(42), "noti", 0)
        event.edit.assert_awaited_once()
        event.answer.assert_awaited_once_with(get_text("ro", "settings_notif_disabled"))

    async def test_settings_language_edits_card_and_refreshes_keyboard(self):
        patches = self.patch_runtime(get_user_lang="ru")
        event = self.event(data=b"settings_lang_ru")
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6] as update:
            await self.handlers["settings_lang_callback"](event)

        update.assert_called_once_with(functions.format_id(42), "lang", "ru")
        event.edit.assert_awaited_once()
        edited = event.edit.await_args.args[0]
        self.assertIn("Язык: RU", edited)
        self.client.send_message.assert_awaited_once()
        kwargs = self.client.send_message.await_args.kwargs
        self.assertEqual([len(row) for row in kwargs["buttons"]], [2, 2])

    async def test_settings_group_opens_year_picker_with_back(self):
        patches = self.patch_runtime()
        event = self.event(data=b"settings_group")
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            await self.handlers["settings_group"](event)

        event.edit.assert_awaited_once()
        buttons = event.edit.await_args.kwargs["buttons"]
        self.assertEqual(buttons[-1][0].text, get_text("ro", "btn_back"))
        self.assertEqual(group.temp_selection[42]["source"], "settings")
        self.assertEqual(group.temp_selection[42]["phase"], "year")

    async def test_settings_group_pick_returns_to_card_without_subgroup_prompt(self):
        group.temp_selection[42] = {
            "message_id": 1,
            "phase": "group",
            "source": "settings",
            "year": "1",
            "year_key": b"ye1",
            "speciality": "TI",
        }
        patches = self.patch_runtime()
        event = self.event(data=b"group_pick_g1")
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6] as update:
            await self.handlers["group_callback"](event)

        self.assertEqual(
            [call.args[1:] for call in update.call_args_list],
            [("group_n", "TI-241"), ("year_s", 1), ("spec", "TI")],
        )
        self.client.send_message.assert_not_awaited()
        event.edit.assert_awaited_once()
        self.assertIn("Notificări: pornite", event.edit.await_args.args[0])

    async def test_settings_back_walks_group_steps_to_card(self):
        patches = self.patch_runtime()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            await self.handlers["settings_group"](self.event(data=b"settings_group"))
            await self.handlers["year_callback"](self.event(data=b"group_year_ye1"))
            self.assertEqual(group.temp_selection[42]["phase"], "specialty")
            await self.handlers["speciality_callback"](self.event(data=b"group_spec_ti1"))
            self.assertEqual(group.temp_selection[42]["phase"], "group")

            await self.handlers["group_back"](self.event(data=b"group_back"))
            self.assertEqual(group.temp_selection[42]["phase"], "specialty")
            await self.handlers["group_back"](self.event(data=b"group_back"))
            self.assertEqual(group.temp_selection[42]["phase"], "year")
            await self.handlers["group_back"](self.event(data=b"group_back"))

        self.assertNotIn(42, group.temp_selection)

    async def test_onboarding_subgroup_back_removes_notification_prompt(self):
        group.temp_selection[42] = {
            "message_id": 1,
            "phase": "subgroup",
            "source": "onboarding",
            "year": "1",
            "year_key": b"ye1",
            "speciality": "TI",
            "notif_message_id": 99,
        }
        patches = self.patch_runtime()
        event = self.event(data=b"group_back")
        with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5], patches[6]:
            await self.handlers["group_back"](event)

        self.client.delete_messages.assert_awaited_once_with(42, [99])
        event.edit.assert_awaited_once()
        self.assertEqual(group.temp_selection[42]["phase"], "group")


if __name__ == "__main__":
    unittest.main()
