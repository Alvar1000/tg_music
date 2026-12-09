"""Разовая блокировка игрока и аннулирование матчей из Shell сервиса Render."""

import argparse
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from duel_scoring import season_at, season_ratings


def show_rating_changes(db, user_id, affected_seasons):
    for season, (start, end) in affected_seasons.items():
        games = db.execute(
            "SELECT a.user_id, a.nickname, b.user_id, b.nickname, d.result_json FROM duels d "
            "JOIN duel_players a ON a.duel_id=d.id AND a.role='author' "
            "JOIN duel_players b ON b.duel_id=d.id AND b.role='opponent' "
            "WHERE d.status='finished' AND d.closed_at>=? AND d.closed_at<? ORDER BY d.closed_at, d.id",
            (int(start.timestamp()) * 1000, int(end.timestamp()) * 1000),
        )
        matches = [(a, an, b, bn, json.loads(result)["winner_id"]) for a, an, b, bn, result in games]
        before = season_ratings(matches)
        after = season_ratings(m for m in matches if user_id not in (m[0], m[2]))
        print(f"\n{season} · изменение Эло")
        for uid, old in before.items():
            if uid == user_id:
                continue
            new = after.get(uid, {"rating": 1500, "played": 0})
            if new["rating"] != old["rating"] or new["played"] != old["played"]:
                delta = new["rating"] - old["rating"]
                print(f"  @{old['nickname']}  {old['rating']} → {new['rating']} ({delta:+d})"
                      f" · матчей {old['played']} → {new['played']}")


def moderate(db, args):
    players = db.execute("SELECT user_id, username FROM users WHERE username=? COLLATE NOCASE",
                         (args.nickname.removeprefix("@"),)).fetchall()
    if len(players) != 1:
        raise SystemExit("По этому нику нужен один однозначно найденный игрок в базе.")
    user_id, nickname = players[0]
    if args.apply is not None and user_id != args.apply:
        raise SystemExit("Ник в базе относится к другому Telegram ID. Проверь игрока.")
    games = db.execute(
        "SELECT d.* FROM duel_players p JOIN duels d ON d.id=p.duel_id "
        "WHERE p.user_id=? AND d.practice_day IS NULL AND d.status IN ('finished', 'active', 'pending') "
        "ORDER BY d.closed_at, d.id", (user_id,),
    ).fetchall()
    ranked = [game for game in games if game["status"] == "finished"]
    print(f"@{nickname}, Telegram ID {user_id}")
    print(f"Матчей к аннулированию: {len(ranked)}. Активных игр и вызовов к закрытию: {len(games) - len(ranked)}.")
    seasons = {}
    for game in ranked:
        when = datetime.fromtimestamp(game["closed_at"] / 1000, timezone.utc)
        season, start, end = season_at(when)
        seasons[season] = (start, end)
        opponent, = db.execute("SELECT nickname FROM duel_players WHERE duel_id=? AND user_id!=?",
                               (game["id"], user_id)).fetchone()
        print(f"  №{game['id']} · {when:%Y-%m-%d} UTC · @{opponent}")
    show_rating_changes(db, user_id, seasons)
    if args.apply is None:
        return
    if len(ranked) != args.count:
        raise SystemExit("Число матчей отличается от указанного. Повтори предварительный просмотр.")

    now = time.time_ns() // 1_000_000
    db.execute("CREATE TABLE IF NOT EXISTS duel_bans (user_id INTEGER PRIMARY KEY REFERENCES users(user_id), "
               "banned_at INTEGER NOT NULL)")
    db.execute("INSERT OR IGNORE INTO duel_bans(user_id, banned_at) VALUES (?,?)", (user_id, now))
    for game in games:
        duel_id = game["id"]
        result = {"status": "cancelled", "reason": "moderation"}
        if game["result_json"] is not None:
            result["original_result"] = json.loads(game["result_json"])
        status = "annulled" if game["status"] == "finished" else "cancelled"
        db.execute("UPDATE duels SET status=?, closed_at=COALESCE(closed_at, ?), result_json=? WHERE id=?",
                   (status, now, json.dumps(result), duel_id))
        db.execute("UPDATE duel_players SET released_at=? WHERE duel_id=? AND released_at IS NULL", (now, duel_id))
        db.execute("UPDATE duel_notifications SET state='failed', finished_at=?, error=? "
                   "WHERE duel_id=? AND state='pending' AND event_key LIKE 'result:%'",
                   (now, "Результат аннулирован", duel_id))
        if game["status"] == "pending" and game["mode"] == "open":
            db.execute("INSERT OR IGNORE INTO duel_notifications "
                       "(duel_id,event_key,recipient_id,state,started_at,message_id) "
                       "SELECT duel_id,'delete_invite',recipient_id,'pending',?,message_id FROM duel_notifications "
                       "WHERE duel_id=? AND event_key='invite' AND state='sent'", (now, duel_id))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nickname", help="Ник игрока в Telegram")
    parser.add_argument("--apply", type=int, metavar="ID", help="Применить для проверенного Telegram ID")
    parser.add_argument("--count", type=int, metavar="N", help="Ожидаемое число рейтинговых матчей при применении")
    args = parser.parse_args()
    if (args.apply is None) != (args.count is None):
        parser.error("Для применения укажи одновременно --apply ID и --count N.")
    path = os.environ.get("DB_PATH")
    if not path:
        raise SystemExit("Укажи DB_PATH или открой Shell основного сервиса Render.")
    mode = "ro" if args.apply is None else "rw"
    with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode={mode}", uri=True, timeout=15)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN" if args.apply is None else "BEGIN IMMEDIATE")
        moderate(db, args)
    print("\nПредварительный просмотр завершён." if args.apply is None
          else "\nБлокировка сохранена. Пересчёт Эло вступил в силу.")


if __name__ == "__main__":
    main()
