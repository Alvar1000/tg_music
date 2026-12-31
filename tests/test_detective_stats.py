"""Учёт открытий и результатов «Рок-детектива» в отчётах."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from aiohttp.test_utils import TestClient, TestServer

import config
import server
from database import db


class DetectiveStatsTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(db, "DB_PATH", ":memory:"))
        self.enterContext(patch.object(config, "DASHBOARD_TOKEN", "test"))
        await db.init_db()
        self.addAsyncCleanup(db.close_db)
        self.client = TestClient(TestServer(server.create_app()))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.today = datetime.now(timezone.utc).date()
        self.day = self.today.isoformat()
        self.headers = {"Authorization": "Bearer test"}

    async def test_open_refresh_and_first_move(self):
        path = "/api/rock-detective/game"
        self.assertEqual((await self.client.get(path + "?opened=1")).status, 401)
        await db.set_subscribed(1, True)
        with patch("webapp_auth.validate_init_data", return_value={"user": '{"id":1}'}):
            for suffix in ("?opened=1", "", ""):
                response = await self.client.get(path + suffix)
                self.assertEqual(response.status, 200)
            data = await response.json()
            stats = await db.get_detective_stats(1)
            self.assertEqual((stats["opens"], stats["games"]), (1, 0))
            self.assertIsNone(stats["win_pct"])
            self.assertIsNone(stats["avg_attempts"])
            self.assertIsNone(stats["avg_points"])
            draw = await db.detective_draw(data["date"])
            move = {"date": data["date"], "revision": 0, "guess": draw["target"]}
            for _ in range(2):
                result = await self.client.post(path, json=move)
                self.assertEqual((await result.json())["outcome"], "won")
            await self.client.get(path + "?opened=1")
        stats = (await db.get_stats())["detective"]
        self.assertEqual((stats["opens"], stats["games"], stats["wins"]), (2, 1, 1))

    async def test_history_outcomes_and_windows(self):
        await db.save_detective_draw(self.day, "Queen", {})
        wrong = [str(n) for n in range(8)]
        # Победа с нулём очков, исчерпанные попытки, таймер и незавершённая партия.
        await db.save_detective_turn(1, self.day, 0, wrong[:7] + ["Queen"], "debut", 0, 0)
        await db.save_detective_turn(2, self.day, 0, wrong, None, 0, 0)
        await db.save_detective_turn(3, self.day, 0, [], "country", None, 0)
        await db.save_detective_turn(4, self.day, 10**13, wrong[:2], None, None, 0)
        for ago in (6, 7, 29, 30, 89, 90):
            day = (self.today - timedelta(days=ago)).isoformat()
            await db.save_detective_draw(day, "Rush", {})
            await db.save_detective_turn(1, day, 0, ["Rush"], None, 8, 0)

        today = (await db.get_stats())["detective"]
        self.assertEqual(today, {
            "players": 3, "games": 3, "wins": 1, "win_pct": 33.3, "clues": 2,
            "timeouts": 1, "avg_points": 0, "avg_attempts": 5.33, "opens": 0,
        })
        path = "/api/dashboard/rock-detective"
        self.assertEqual((await self.client.get(path)).status, 401)
        for days, games in ((7, 4), (30, 6), (90, 8)):
            response = await self.client.get(f"{path}?days={days}", headers=self.headers)
            summary = await response.json()
            self.assertEqual((summary["players"], summary["games"]), (3, games))
            self.assertEqual(summary["wins"], games - 2)
            if days == 30:
                self.assertEqual(summary, (await db.get_month_stats())["detective"])
                self.assertEqual(summary["avg_points"], 4)
            url = f"/api/dashboard/series?metric=detective_completed&days={days}"
            chart = await self.client.get(url, headers=self.headers)
            series = (await chart.json())["series"]
            self.assertEqual(len(series), days)
            self.assertEqual(sum(row["n"] for row in series), games)
            self.assertEqual(series[-1]["n"], 3)
