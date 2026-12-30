"""Проверки жизненного цикла приглашения на временной БД."""
import asyncio
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from database import db


class ChallengeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir="."))
        self.enterContext(patch.object(db, "DB_PATH", str(Path(folder) / "test.db")))
        await db.init_db()
        self.addAsyncCleanup(db.close_db)
        for user_id, nickname in enumerate(("Author", "Rival", "Other"), 1):
            await db.set_subscribed(user_id, True, nickname)

    async def test_direct_retries_and_access(self):
        create = db.create_duel_challenge
        a, b = await asyncio.gather(create(1, "one", opponent_nickname="@Rival"),
                                    create(1, "one", opponent_nickname="rival"))
        self.assertEqual(a["id"], b["id"])
        with self.assertRaisesRegex(ValueError, "request_conflict"):
            await create(1, "one")
        with self.assertRaisesRegex(ValueError, "duel_not_found"):
            await db.close_duel_challenge(a["id"], 2, "cancel")
        with self.assertRaisesRegex(ValueError, "duel_not_found"):
            await db.close_duel_challenge(a["id"], 3, "decline")
        self.assertEqual(await db.close_duel_challenge(a["id"], 2, "decline"), "declined")
        self.assertEqual(await db.close_duel_challenge(a["id"], 1, "cancel"), "declined")
        self.assertEqual((await create(1, "one", opponent_nickname="Rival"))["status"], "declined")
        self.assertEqual((await create(2, "two", opponent_nickname="Author"))["status"], "pending")

    async def test_competing_invites_and_unrelated_write(self):
        results = await asyncio.gather(
            db.create_duel_challenge(1, "first", opponent_nickname="Rival"),
            db.create_duel_challenge(3, "second", opponent_nickname="Rival"),
            db.save_rockle_result(2, "2026-11-22", 15), return_exceptions=True,
        )
        winners = [r for r in results[:2] if isinstance(r, dict)]
        self.assertEqual(len(winners), 1)
        self.assertIn("player_busy", [str(r) for r in results[:2]])
        self.assertEqual(results[2], 15)
        other = 3 if winners[0]["author_id"] == 1 else 1
        # Откат освободил место автора неудавшегося вызова.
        open_duel = await db.create_duel_challenge(other, "open")
        self.assertEqual(open_duel["mode"], "open")
        self.assertEqual(await db.close_duel_challenge(open_duel["id"], other, "cancel"), "cancelled")
        async with db._db.execute("SELECT COUNT(*) FROM duels") as cur:
            self.assertEqual((await cur.fetchone())[0], 2)

    async def test_open_offer_eligibility_and_rollback(self):
        duel_id = (await db.create_duel_challenge(1, "open", community_chat_id=-100))["id"]
        with self.assertRaisesRegex(ValueError, "self_challenge"):
            await db.open_duel_offer(duel_id, 1)
        busy = await db.create_duel_challenge(2, "direct", opponent_nickname="Other")
        for uid in (2, 3):
            with self.assertRaisesRegex(ValueError, "player_busy"):
                await db.open_duel_offer(duel_id, uid)
            with self.assertRaisesRegex(ValueError, "player_busy"):
                await db.accept_duel(duel_id, uid, {}, open_invite=True)
        with self.assertRaisesRegex(ValueError, "duel_not_found"):
            await db.open_duel_offer(busy["id"], 3)
        await db.close_duel_challenge(busy["id"], 2, "cancel")
        with self.assertRaisesRegex(ValueError, "content_unavailable"):
            await db.accept_duel(duel_id, 2, {}, open_invite=True)
        self.assertIsNone(await db.duel_invite_state(2))
        self.assertEqual((await db.open_duel_offer(duel_id, 3))["status"], "pending")

    async def test_cancel_during_publication_then_retry_cleanup_after_restart(self):
        from duel import process_open_invite_event

        duel_id = (await db.create_duel_challenge(1, "open", community_chat_id=-100))["id"]
        await db.close_duel_challenge(duel_id, 1, "cancel")
        self.assertIsNone(await db.claim_open_invite_event())
        await db.finish_duel_invite(duel_id, message_id=42)
        self.assertEqual((await db.claim_open_invite_event())["event_key"], "delete_invite")
        await db.close_db()
        await db.init_db()
        bot = AsyncMock()
        bot.delete_messages.side_effect = asyncio.TimeoutError()
        bot.send_message.return_value.message_id = 43
        self.assertTrue(await process_open_invite_event(bot))
        self.assertTrue(await process_open_invite_event(bot))
        bot.send_message.assert_awaited_once_with(1, "Твой открытый вызов отменён.")
        self.assertFalse(await process_open_invite_event(bot))
        bot.delete_messages.side_effect = None
        with patch.object(db.time, "time_ns", return_value=time.time_ns() + 31_000_000_000):
            self.assertTrue(await process_open_invite_event(bot))
            self.assertFalse(await process_open_invite_event(bot))
        self.assertEqual(bot.delete_messages.await_count, 2)
        bot.delete_messages.assert_awaited_with(chat_id=-100, message_ids=[42])
        self.assertEqual((await db.open_duel_offer(duel_id, 3))["status"], "cancelled")

    async def test_expired_open_invite_releases_author_and_queues_cleanup(self):
        from duel import process_open_invite_event

        invite = await db.create_duel_challenge(1, "open", community_chat_id=-100)
        duel_id = invite["id"]
        await db.finish_duel_invite(duel_id, message_id=42)
        bot = AsyncMock()
        bot.send_message.return_value.message_id = 43
        deadline = (invite["created_at"] + 24 * 3_600_000) * 1_000_000
        with patch.object(db.time, "time_ns", return_value=deadline - 1_000_000):
            self.assertEqual((await db.open_duel_offer(duel_id, 2))["status"], "pending")
        with patch.object(db.time, "time_ns", return_value=deadline):
            self.assertEqual((await db.accept_duel(duel_id, 2, {}, open_invite=True))["status"], "expired")
            self.assertIsNone(await db.duel_invite_state(1))
            self.assertTrue(await process_open_invite_event(bot))
            self.assertTrue(await process_open_invite_event(bot))
            self.assertFalse(await process_open_invite_event(bot))
        bot.delete_messages.assert_awaited_once_with(chat_id=-100, message_ids=[42])
        bot.send_message.assert_awaited_once_with(1, "За сутки никто не принял твой открытый вызов.")

    async def test_five_hour_game_deadline_starts_at_acceptance(self):
        from duel_content import load_rounds

        rounds, _ = load_rounds()
        direct = await db.create_duel_challenge(1, "direct", opponent_nickname="Rival")
        self.assertEqual(direct["reply_deadline"] - direct["created_at"], 24 * 3_600_000)
        accepted_at = direct["created_at"] + 23 * 3_600_000
        with patch.object(db.time, "time_ns", return_value=accepted_at * 1_000_000):
            await db.accept_duel(direct["id"], 2, rounds)
        async with db._db.execute("SELECT status, accepted_at, play_deadline FROM duels WHERE id=?",
                                  (direct["id"],)) as cur:
            status, accepted, deadline = await cur.fetchone()
        self.assertEqual((status, accepted, deadline), ("active", accepted_at, accepted_at + 5 * 3_600_000))

    async def test_group_messages_never_trigger_private_gate_or_menu(self):
        from aiogram.types import CallbackQuery, Message
        from middlewares.subscription import SubscriptionMiddleware

        user = {"id": 4, "is_bot": False, "first_name": "Rock"}
        message = Message.model_validate({"message_id": 1, "date": 1, "from": user,
                                          "chat": {"id": -100, "type": "supergroup"}, "text": "/start duel_1"})
        callback = CallbackQuery.model_validate({"id": "test", "from": user, "chat_instance": "chat",
                                                 "message": message, "data": "duel:o:1"})
        handler, bot = AsyncMock(), AsyncMock()
        for event in (message, callback):
            await SubscriptionMiddleware()(handler, event, {"bot": bot})
        handler.assert_not_awaited()
        bot.get_chat_member.assert_not_awaited()
        self.assertFalse(await db.duel_user_known(4))

    async def test_duel_report_windows_and_modes(self):
        midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        day = midnight.date().isoformat()
        start = int(midnight.timestamp()) * 1000
        older = start - 30 * 86_400_000
        # Закрытия по обе стороны полуночи, за пределами месяца и в других режимах.
        for key, status, closed, practice in (
            ("today", "finished", start, None), ("yesterday", "finished", start - 1, None),
            ("older", "finished", older, None), ("cancelled", "cancelled", start, None),
            ("pending", "pending", None, None), ("practice", "finished", start, day),
        ):
            await db._db.execute(
                "INSERT INTO duels(author_id,request_id,mode,status,created_at,reply_deadline,closed_at,practice_day) "
                "VALUES (1,?,'open',?,?,?,?,?)", (key, status, older, start, closed, practice),
            )
        await db._db.commit()
        since = (midnight.date() - timedelta(days=2)).isoformat()
        matches = await db.get_daily_metric("duel_finished", since, day)
        self.assertEqual([r["n"] for r in matches], [0, 1, 1])
        today = (await db.get_stats())["duel"]
        month = (await db.get_month_stats())["duel"]
        self.assertEqual(today, {"feature:duel_open": 0, "duel_finished": 1, "duel_practice_started": 1})
        self.assertEqual(month, {**today, "duel_finished": 2})

    async def test_manual_anticheat_command_access_and_pagination(self):
        from aiogram.types import Message
        from handlers.admin import router

        self.enterContext(patch("config.ADMIN_IDS", {1}))
        send = self.enterContext(patch.object(Message, "answer", new_callable=AsyncMock))
        summary = self.enterContext(patch.object(db, "get_duel_absence_summary", new_callable=AsyncMock))
        async def command(text, uid=1, chat_type="private"):
            message = Message.model_validate({"message_id": 1, "date": 1, "text": text,
                "from": {"id": uid, "first_name": "Admin", "is_bot": False},
                "chat": {"id": uid, "type": chat_type}})
            await router.propagate_event("message", message, bot=AsyncMock())

        await command("/anti-cheat")
        await command("/anticheat", uid=2)
        await command("/anticheat", chat_type="group")
        send.assert_not_awaited()
        await command("/anticheat 91")
        summary.assert_not_awaited()
        self.assertIn("от 1 до 90", send.await_args.args[0])
        summary.return_value = [dict(questions=5, exits=12)]
        await command("/anticheat")
        summary.assert_awaited_once_with(7)
        self.assertIn("6 или более вопросов", send.await_args.args[0])
        send.reset_mock()
        summary.return_value = [
            dict(nickname=f"Игрок<{i}>", questions=6, exits=7, returns=1, away_ms=18000, correct=1, answers=1,
                 latest=dict(duel=12, position=2, duration=18000, outcome="верно")) for i in range(40)
        ]
        await command("/anticheat 30")
        summary.assert_awaited_with(30)
        pages = [call.args[0] for call in send.await_args_list]
        self.assertGreater(len(pages), 1)
        self.assertTrue(all(len(page) <= 4096 for page in pages))
        self.assertIn("@Игрок&lt;39&gt;", pages[-1])
        self.assertIn("вопрос 2, 18 с вне игры, верно", pages[-1])

    async def test_deadline_and_restart(self):
        with patch.object(db.time, "time_ns", return_value=1_000_000_000):
            invite = await db.create_duel_challenge(1, "one", opponent_nickname="Rival")
            await db.close_db()
            await db.init_db()
            with self.assertRaisesRegex(ValueError, "player_busy"):
                await db.create_duel_challenge(2, "two")
        boundary = (1000 + 24 * 3600 * 1000) * 1_000_000
        with patch.object(db.time, "time_ns", return_value=boundary):
            self.assertEqual(await db.close_duel_challenge(invite["id"], 1, "cancel"), "expired")
            await db.create_duel_challenge(2, "two", opponent_nickname="Author")
        with patch.object(db.time, "time_ns", return_value=2 * boundary):
            await db.close_db()
            await db.init_db()
            self.assertEqual((await db.create_duel_challenge(2, "two", opponent_nickname="Author"))["status"],
                             "expired")
            self.assertEqual((await db.create_duel_challenge(1, "three"))["status"], "pending")
