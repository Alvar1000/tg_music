"""Общий турнир: проверяем смену дней и голоса через HTTP и настоящую SQLite."""
import asyncio
import hashlib
import hmac
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

from aiohttp.test_utils import TestClient, TestServer

import battle
import config
import server
from database import db


def headers(uid):
    fields = {"auth_date": str(int(time.time())), "user": json.dumps({"id": uid})}
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.digest(b"WebAppData", b"test-token", hashlib.sha256)
    fields["hash"] = hmac.digest(secret, check.encode(), hashlib.sha256).hex()
    return {"X-Telegram-Init-Data": urlencode(fields)}


class BattleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir="."))
        self.enterContext(patch.object(db, "DB_PATH", str(Path(folder) / "battle.db")))
        self.enterContext(patch.object(config, "BOT_TOKEN", "test-token"))
        self.enterContext(patch.object(config, "ADMIN_IDS", {99}))
        await db.init_db()
        self.addAsyncCleanup(db.close_db)
        for uid in (1, 2, 3):
            await db.set_subscribed(uid, True)
        self.client = TestClient(TestServer(server.create_app()))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.start = datetime(2026, 12, 20, tzinfo=timezone.utc)
        self.clock = self.enterContext(patch.object(battle, "datetime"))
        self.db_clock = self.enterContext(patch.object(db, "_now"))
        self.set_day(0)
        self.settings = {
            "id": "test", "title": "Рок", "start": self.day,
            "tracks": [{"artist": f"Группа {i}", "title": f"Песня {i}", "url": f"https://example.org/{i}"}
                       for i in range(32)],
        }
        self.enterContext(patch.object(config, "load_content", return_value=self.settings))

    def set_day(self, number):
        now = self.start + timedelta(days=number)
        self.clock.now.return_value = now
        self.day = now.date().isoformat()
        self.db_clock.return_value = now.strftime("%Y-%m-%d %H:%M:%S")

    async def state(self, uid=1):
        res = await self.client.get("/api/battle/state", headers=headers(uid))
        self.assertEqual(res.status, 200)
        return await res.json()

    async def vote(self, uid, pair, side, **fields):
        return await self.client.post("/api/battle/vote", headers=headers(uid), json={
            "id": "test", "date": self.day, "pair": pair, "side": side, **fields,
        })

    async def test_five_days_of_majority_votes(self):
        self.set_day(-1)
        self.assertFalse((await self.state())["rounds"][0]["pairs"])
        self.assertEqual((await self.vote(1, 0, 0)).status, 409)
        # Первый игрок всегда выбирает первую группу. Выигрывает вторая двумя голосами.
        seeds = list(range(32))
        for stage, count in enumerate([16, 8, 4, 2, 1]):
            self.set_day(stage)
            data = await self.state()
            self.assertIsNone(data["champion"])
            pairs = data["rounds"][stage]["pairs"]
            self.assertEqual([i for pair in pairs for i in pair["tracks"]], seeds)
            self.assertTrue(all(not r["pairs"] for r in data["rounds"][stage + 1:]))
            for i in range(count):
                for uid, side in [(1, 0), (2, 1), (3, 1)]:
                    response = await self.vote(uid, i, side)
                    self.assertEqual(response.status, 200)
                result = (await response.json())["rounds"][stage]["pairs"][i]
                self.assertEqual(result["votes"], [1, 2])
                self.assertNotIn("winner", result)
            seeds = seeds[1::2]
        self.set_day(5)
        for uid in (1, 2, 3):
            data = await self.state(uid)
            self.assertEqual(data["champion"], 31)
            self.assertEqual(data["rounds"][-1]["pairs"][0]["winner"], 31)
        self.assertEqual((await self.vote(1, 0, 0)).status, 409)

    async def test_sixteen_songs_all_play_in_first_round(self):
        self.settings["tracks"] = self.settings["tracks"][:16]
        self.settings["tracks"][14]["artist"] = self.settings["tracks"][0]["artist"]
        first = (await self.state())["rounds"][0]
        self.assertNotIn("bye", first)
        self.assertEqual(len(first["pairs"]), 8)
        self.assertEqual(first["pairs"][-1]["tracks"], [14, 15])
        for day, count in enumerate([8, 4, 2, 1]):
            self.set_day(day)
            for pair in range(count):
                self.assertEqual((await self.vote(1, pair, 1)).status, 200)
            data = await self.state(2)
            self.assertIsNone(data["champion"])
            self.assertEqual(data["rounds"][day]["pairs"][-1]["tracks"][1], 15)
        self.set_day(4)
        self.assertEqual((await self.state(2))["champion"], 15)

    async def test_fifteen_songs_and_direct_quarterfinal_place(self):
        self.settings["tracks"] = self.settings["tracks"][:15]
        self.settings["tracks"][14]["artist"] = self.settings["tracks"][0]["artist"]
        first = (await self.state())["rounds"][0]
        self.assertEqual(first["size"], 8)
        self.assertEqual(len(first["pairs"]), 7)
        self.assertEqual(first["bye"], 14)
        for pair in range(7):
            self.assertEqual((await self.vote(1, pair, 0)).status, 200)
        self.assertEqual((await self.vote(1, 7, 0)).status, 400)
        self.assertIsNone((await self.state())["champion"])
        self.set_day(1)
        quarters = (await self.state(2))["rounds"][1]
        self.assertEqual([pair["tracks"] for pair in quarters["pairs"]],
                         [[0, 2], [4, 6], [8, 10], [12, 14]])
        for day, count in [(1, 4), (2, 2), (3, 1)]:
            self.set_day(day)
            for pair in range(count):
                self.assertEqual((await self.vote(2, pair, 1)).status, 200)
        self.set_day(4)
        self.assertEqual((await self.state())["champion"], 14)
        self.settings["tracks"][14] = dict(self.settings["tracks"][0])
        self.assertIsNone(battle.load_settings())

    async def test_privacy_order_retries_and_midnight(self):
        self.assertEqual((await self.client.get("/api/battle/state")).status, 401)
        self.assertEqual((await self.vote(4, 0, 0)).status, 403)
        self.assertEqual((await self.vote(1, 1, 0)).status, 409)
        self.assertEqual((await self.vote(1, 0, 0, id="old")).status, 409)
        for pair, side in [(16, 1), (-1, 0), (0, 2), (0, False), ("0", 1)]:
            self.assertEqual((await self.vote(1, pair, side)).status, 400)
        await asyncio.gather(self.vote(1, 0, 1), self.vote(1, 0, 0))
        pair = (await self.state())["rounds"][0]["pairs"][0]
        self.assertEqual(sum(pair["votes"]), 1)
        self.assertEqual(pair["votes"][pair["choice"]], 1)
        other = (await self.state(2))["rounds"][0]["pairs"][0]
        self.assertNotIn("votes", other)
        self.assertIsNone(other["choice"])
        self.assertEqual((await self.vote(1, 1, 0)).status, 200)
        old_day = self.day
        self.db_clock.return_value = "2026-12-21 00:00:00"
        self.assertEqual((await self.vote(2, 0, 0)).status, 409)
        self.set_day(1)
        self.assertEqual((await self.vote(2, 0, 0, date=old_day)).status, 409)
        self.assertEqual((await self.state(2))["rounds"][0]["pairs"][0]["votes"], pair["votes"])

    async def test_ties_roster_and_restart(self):
        self.settings["tracks"] = self.settings["tracks"][:16]
        await self.vote(1, 0, 0)
        await self.vote(2, 0, 1)
        self.settings["tracks"].reverse()
        self.set_day(1)
        data = await self.state(3)
        self.assertEqual(data["tracks"][0]["artist"], "Группа 0")
        self.assertEqual([r["size"] for r in data["rounds"]], [8, 4, 2, 1])
        winner = data["rounds"][0]["pairs"][0]["winner"]
        self.assertIn(winner, (0, 1))
        self.assertEqual(data["rounds"][1]["pairs"][0]["tracks"][0], winner)
        await db.close_db()
        await db.init_db()
        self.assertEqual((await self.state(3))["rounds"], data["rounds"])
        self.set_day(4)
        self.assertIsNone((await self.state())["champion"])

    async def test_local_preview_without_full_song_link(self):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir="."))
        self.enterContext(patch.object(battle, "AUDIO_DIR", Path(folder)))
        (Path(folder) / "song_preview.mp3").write_bytes(b"ID3-test")
        (Path(folder) / "song.mp3").write_bytes(b"full")
        track = self.settings["tracks"][-1]
        track.update(url="", preview="/battle/audio/song_preview.mp3")
        self.assertEqual((await self.state())["tracks"][-1], track)
        clip = await self.client.get(track["preview"], headers={"Range": "bytes=0-2"})
        self.assertEqual(clip.status, 206)
        self.assertEqual(clip.content_type, "audio/mpeg")
        self.assertEqual(await clip.read(), b"ID3")
        for path in ["/battle/audio/song.mp3", "/battle/audio/missing_preview.mp3"]:
            self.assertEqual((await self.client.get(path)).status, 404)
        for preview in ["", "/battle/audio/song.mp3", "/battle/audio/../song_preview.mp3", "javascript:alert(1)"]:
            track["preview"] = preview
            self.assertIsNone(battle.load_settings())

    async def test_only_admins_see_unscheduled_preview(self):
        self.settings["start"] = None
        with patch.object(config, "WEBAPP_URL", "https://example.org"):
            self.assertIsNone(battle.menu_url(1))
            self.assertEqual(battle.menu_url(99), "https://example.org/battle/")
        self.assertEqual((await self.vote(1, 0, 0)).status, 404)
        draft = await self.state(99)
        self.assertTrue(draft["preview"])
        self.assertEqual((await self.vote(99, 0, 0, id=draft["id"])).status, 200)
        self.settings["start"] = self.day
        self.assertNotIn("votes", (await self.state(99))["rounds"][0]["pairs"][0])
        self.settings["tracks"][0]["url"] = "javascript:alert(1)"
        self.assertIsNone(battle.load_settings())
