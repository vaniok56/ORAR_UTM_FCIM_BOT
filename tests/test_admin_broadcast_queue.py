import asyncio
import datetime
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_upload_status import setUpModule, tearDownModule


class BroadcastQueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        import pandas as pd
        from handlers import admin_handlers as admin
        self.admin = admin
        self.now = self.at(19)
        self.handlers = {}
        self.client = SimpleNamespace(
            on=lambda _: lambda handler: self.handlers.setdefault(handler.__name__, handler),
            send_message=AsyncMock(),
        )
        admin.register_admin_handlers(self.client, [admin.main_admin, "U1"], [], {}, {})
        handler = self.handlers["message_confirmation"]
        self.state = dict(zip(handler.__code__.co_freevars, handler.__closure__))
        self.bulk = self.start_patch(admin, "run_bulk", new_callable=AsyncMock)
        self.start_patch(admin, "now_local", side_effect=lambda: self.now)
        self.start_patch(admin.db, "get_all_users_with", return_value=pd.DataFrame([{"SENDER": admin.main_admin}]))
        self.log = self.start_patch(admin, "send_logs")
        self.addAsyncCleanup(self.stop_worker)

    def start_patch(self, obj, name, **kwargs):
        patcher = patch.object(obj, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def at(self, hour, minute=0, day=23, month=11):
        return self.admin.moldova_tz.localize(datetime.datetime(2026, month, day, hour, minute))

    def value(self, name):
        return self.state[name].cell_contents

    async def stop_worker(self):
        if worker := self.value("worker"):
            worker.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await worker

    async def call(self, name, **fields):
        event = SimpleNamespace(
            sender_id=int(self.admin.main_admin[1:]), is_private=True, message_id=1,
            text="", media=None, reply=AsyncMock(return_value=SimpleNamespace(id=2)),
            edit=AsyncMock(), answer=AsyncMock(), get_message=AsyncMock(),
            get_sender=AsyncMock(return_value=SimpleNamespace(id=int(self.admin.main_admin[1:]))),
        )
        vars(event).update(fields)
        await self.handlers[name](event)
        return event

    async def confirm(self, target, text, media_path=None):
        self.value("draft").update(step="confirm", button_message_id=1, recipient=1, user_id=0,
                                   language="all", target=target, text=text, media_path=media_path)
        return await self.call("message_confirmation", data=b"send_mess_yes")

    async def test_earliest_first_no_early_send_tie_capacity_and_error(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def send(*_):
            if not entered.is_set():
                entered.set()
                await release.wait()
                raise RuntimeError("first failed")
        self.bulk.side_effect = send
        await self.confirm(self.at(19, 45), "later")
        await asyncio.sleep(0)
        for text in ("first", "second", "third"):
            await self.confirm(self.at(19, 15), text)
        await asyncio.sleep(0)
        self.bulk.assert_not_awaited()
        full = await self.call("message_command")
        self.assertIn("All 4", full.reply.await_args.args[0])
        self.now = self.at(19, 15)
        self.value("wake").set()
        await asyncio.wait_for(entered.wait(), 1)
        self.assertEqual(self.value("occupied_slots")(), 4)
        self.assertEqual([job["campaign"]["text"] for job in self.value("waiting")], ["later", "second", "third"])
        self.bulk.assert_awaited_once()
        full_confirm = await self.confirm(None, "fifth")
        full_confirm.answer.assert_awaited_once()
        self.now = self.at(19, 45)
        release.set()
        await asyncio.wait_for(self.value("worker"), 1)
        self.assertEqual(self.bulk.await_count, 4)
        starts = [call.args[0] for call in self.log.call_args_list if "starting (target" in call.args[0]]
        self.assertEqual([line.rsplit(" ", 1)[-1] for line in starts], ["19:15)"] * 3 + ["19:45)"])
        self.assertTrue(any("first failed" in call.args[0] for call in self.log.call_args_list))

    async def test_help_lists_queue_only_for_broadcast_admin(self):
        await self.call("admin_help")
        self.assertIn("/queue - view or cancel", self.client.send_message.await_args.args[1])
        await self.call("admin_help", get_sender=AsyncMock(return_value=SimpleNamespace(id=1)))
        self.assertNotIn("/queue", self.client.send_message.await_args.args[1])

    async def test_now_follows_overdue_and_confirmed_job_can_start_after_midnight(self):
        first_two = asyncio.Event()

        async def send(*_):
            if self.bulk.await_count == 2:
                first_two.set()

        self.bulk.side_effect = send
        self.now = self.at(23, 55)
        await self.confirm(self.at(23, 56), "will become due")
        await self.confirm(self.at(23, 59), "future")
        self.now = self.at(23, 57)
        await self.confirm(None, "now")
        await asyncio.wait_for(first_two.wait(), 1)
        starts = [call.args[0].split("(target ")[1] for call in self.log.call_args_list
                  if "starting (target " in call.args[0]]
        self.assertEqual(starts, ["23:56)", "23:57)"])
        self.now = self.at(0, 1, day=24)
        self.value("wake").set()
        await asyncio.wait_for(self.value("worker"), 1)
        self.assertEqual(self.bulk.await_count, 3)

    async def test_cancel_close_stale_and_owner_controls(self):
        media = Path("queued-attachment.bin")
        media.write_bytes(b"media")
        await self.confirm(self.at(19, 30), "<b>literal</b>", str(media))
        await asyncio.sleep(0)
        await self.confirm(self.at(19, 45), "keep")
        view = await self.call("queue_command")
        text = view.reply.await_args.args[0]
        buttons = view.reply.await_args.kwargs["buttons"]
        self.assertIn("<b>literal</b>", text)
        self.assertIsNone(view.reply.await_args.kwargs["parse_mode"])
        self.assertEqual(buttons[-1][0].type.data, b"bq_close")
        match = re.fullmatch(rb"bq_cancel:([0-9a-f]{24})", buttons[0][0].type.data)
        outsider = await self.call("cancel_queued", sender_id=1, pattern_match=match)
        outsider.edit.assert_not_awaited()
        close = await self.call("close_queue", get_message=AsyncMock(return_value=SimpleNamespace(raw_text=text)))
        self.assertEqual(close.edit.await_args.args[0], text)
        self.assertIsNone(close.edit.await_args.kwargs["buttons"])
        await self.call("cancel_message")
        self.assertEqual(len(self.value("waiting")), 2)
        cancelled = await self.call("cancel_queued", pattern_match=match)
        self.assertNotIn("<b>literal</b>", cancelled.edit.await_args.args[0])
        self.assertFalse(media.exists())
        stale = await self.call("cancel_queued", pattern_match=match)
        self.assertIn("no longer waiting", stale.answer.await_args.args[0])
        self.now = self.at(19, 45)
        self.value("wake").set()
        await asyncio.wait_for(self.value("worker"), 1)
        self.bulk.assert_awaited_once()

    async def test_expired_attachment_retime_requires_fresh_yes(self):
        media = Path("draft-attachment.bin")
        media.write_bytes(b"media")
        expired = await self.confirm(self.at(23, 59, day=22), "", str(media))
        self.assertIn("has passed", expired.edit.await_args.args[0])
        self.assertTrue(media.exists())
        self.assertFalse(self.value("waiting"))
        prompt = await self.call("message_input", text="19:15")
        prompt.reply.assert_awaited_once()
        self.assertIn("Time: 19:15", prompt.reply.await_args.args[0])
        buttons = prompt.reply.await_args.kwargs["buttons"]
        self.assertEqual([button.type.data for button in buttons[0]], [b"send_mess_yes", b"send_mess_no"])
        self.assertEqual(self.value("draft")["media_path"], str(media))
        old = await self.call("message_confirmation", data=b"send_mess_yes")
        old.answer.assert_awaited_once()
        new = await self.call("message_confirmation", data=b"send_mess_yes", message_id=2)
        self.assertIn("Queued for 19:15", new.edit.await_args.args[0])
        await asyncio.sleep(0)
        self.bulk.assert_not_awaited()

    def test_restart_buffer_and_dst(self):
        import pytz
        parse = self.admin.parse_broadcast_target
        error = self.admin.broadcast_schedule_error
        for now, okay, blocked in [(self.at(6), "06:58", "06:59"), (self.at(19), "20:08", "20:09")]:
            self.assertIsNone(error(parse(okay, now), now))
            self.assertIn("restarts", error(parse(blocked, now), now))
        self.assertIsNone(error(None, self.at(20, 8)))
        self.assertIsNotNone(error(None, self.at(20, 9)))
        self.assertIsNotNone(error(None, self.at(20, 10)))
        self.assertIsNotNone(error(parse("20:30", self.now), self.now))
        self.assertIsNotNone(error(parse("19:00", self.now), self.now))
        spring, fall = self.at(0, day=29, month=3), self.at(0, day=25, month=10)
        with self.assertRaises(pytz.NonExistentTimeError):
            parse("03:30", spring)
        with self.assertRaises(pytz.AmbiguousTimeError):
            parse("03:30", fall)
        self.assertEqual(parse("10:00", fall).utcoffset(), datetime.timedelta(hours=2))
