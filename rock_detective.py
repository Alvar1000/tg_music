"""Группа дня и рейтинг «Рок-детектива»."""
import secrets
from datetime import datetime, timedelta, timezone

from aiohttp import web

import config
import webapp_auth
from database import db

ATTEMPTS = 8
DURATION = 150
CLUE_COST = 2
RATING_DAYS = 30
MIN_GAMES = 5
FIELDS = ("country", "debut", "genre", "members", "active")
PAGE = config.BASE_DIR / "webapp" / "rock_detective" / "index.html"


async def page(request):
    return web.FileResponse(PAGE)


async def daily_draw(day):
    play_date = day.isoformat()
    draw = await db.detective_draw(play_date)
    if draw:
        return draw
    catalog = config.load_content("rock_detective_bands.json", default={})
    bands = catalog.get("bands", []) if isinstance(catalog, dict) else []
    if len(bands) < 2:
        return None
    yesterday = await db.detective_draw((day - timedelta(days=1)).isoformat())
    previous = yesterday["target"] if yesterday else None
    names = [band["name"] for band in bands if band["name"] != previous]
    return await db.save_detective_draw(play_date, secrets.choice(names), catalog)


def compare(band, target, catalog):
    tiles = []
    for key in FIELDS:
        value, answer = band[key], target[key]
        if key == "genre":
            target_genres = {answer, *target.get("secondary_genres", ())}
            match = next(
                (genre for genre in (value, *band.get("secondary_genres", ())) if genre in target_genres),
                None,
            )
            tiles.append({"grade": "exact" if match else "far", "arrow": "", "genre": match or value})
            continue
        arrow, close = "", False
        if value != answer:
            if key in ("debut", "members"):
                arrow = " ↑" if answer > value else " ↓"
                close = abs(value - answer) <= (5 if key == "debut" else 1)
            elif key == "country":
                close = catalog["countries"][value][2] == catalog["countries"][answer][2]
        grade = "exact" if value == answer else "close" if close else "far"
        tiles.append({"grade": grade, "arrow": arrow})
    return tiles


async def leaderboard(user_id, day, now):
    since = day - timedelta(days=RATING_DAYS - 1)
    rows = await db.detective_standings(user_id, since.isoformat(), day.isoformat(), now, MIN_GAMES)
    entries, mine = [], {"games": 0, "average": None, "place": None}
    for row in rows:
        own = row["user_id"] == user_id
        entry = {key: row[key] for key in ("games", "average", "place")}
        if own:
            mine = entry
        if row["place"] and row["place"] <= 10:
            name = "Ты" if own else f"@{row['username']}" if row["username"] else "Игрок"
            entries.append({**entry, "name": name, "own": own})
    return {"entries": entries, "mine": mine}


async def game(request):
    def reply(status=200, **body):
        return web.json_response(body, status=status, headers={"Cache-Control": "no-store"})

    signed = webapp_auth.validate_init_data(request.headers.get("X-Telegram-Init-Data", ""), config.BOT_TOKEN)
    user_id = webapp_auth.extract_user_id(signed) if signed else None
    if user_id is None:
        return reply(401, message="Открой «Рок-детектив» из меню бота в Telegram.")
    if user_id not in config.ADMIN_IDS and not await db.user_is_subscribed(user_id):
        return reply(403, message="Сначала проверь подписку на канал в меню бота.")

    needs_catalog = request.method == "GET"
    body = {}
    if not needs_catalog:
        try:
            body = await request.json()
        except ValueError:
            return reply(400, message="Не удалось прочитать ход.")
        if not isinstance(body, dict):
            return reply(400, message="Не удалось прочитать ход.")

    now = datetime.now(timezone.utc)
    day = now.date()
    play_date = day.isoformat()
    timestamp = int(now.timestamp() * 1000)
    draw = await daily_draw(day)
    if draw is None:
        return reply(503, message="Группа дня пока недоступна.")
    catalog = draw["catalog"]
    bands = {band["name"]: band for band in catalog["bands"]}
    target = draw["target"]
    round_state = await db.detective_round(user_id, play_date) or {
        "guesses": [], "clue": None, "deadline": None, "points": None, "revision": 0,
    }

    if (not needs_catalog and body.get("date") == play_date
            and type(body.get("revision")) is int and body["revision"] == round_state["revision"]
            and round_state["points"] is None and timestamp < (round_state["deadline"] or timestamp + 1)):
        guess, clue = body.get("guess"), body.get("clue")
        guesses, used_clue = round_state["guesses"], round_state["clue"]
        if isinstance(guess, str) and guess in bands and guess not in guesses and clue is None:
            guesses = [*guesses, guess]
        elif isinstance(clue, str) and clue in FIELDS and not used_clue and guess is None:
            used_clue = clue
        else:
            return reply(400, message="Выбери новую группу или доступную улику.")

        points = None
        if guess == target:
            points = max(0, ATTEMPTS + 1 - len(guesses) - CLUE_COST * bool(used_clue))
        elif len(guesses) == ATTEMPTS:
            points = 0
        next_day = datetime.combine(day + timedelta(days=1), datetime.min.time(), timezone.utc)
        deadline = round_state["deadline"] or min(timestamp + DURATION * 1000, int(next_day.timestamp() * 1000))
        round_state = await db.save_detective_turn(
            user_id, play_date, deadline, guesses, used_clue, points, round_state["revision"]
        )

    guesses, used_clue, deadline, points, revision = (
        round_state[key] for key in ("guesses", "clue", "deadline", "points", "revision")
    )
    outcome = None
    if points is not None:
        outcome = "won" if target in guesses else "attempts"
    elif deadline is not None and timestamp >= deadline:
        outcome, points = "timeout", 0

    data = {
        "date": play_date, "server_time": timestamp, "deadline": deadline, "revision": revision,
        "guesses": [{"name": guess, "tiles": compare(bands[guess], bands[target], catalog)} for guess in guesses],
        "clue": {"key": used_clue, "value": bands[target][used_clue]} if used_clue else None,
        "outcome": outcome, "points": points, "answer": target if outcome else None,
    }
    if needs_catalog or body.get("date") != play_date:
        data.update(catalog=catalog, rules={
            "attempts": ATTEMPTS, "seconds": DURATION, "clue_cost": CLUE_COST,
            "rating_days": RATING_DAYS, "minimum": MIN_GAMES,
        })
    if needs_catalog or outcome or body.get("date") != play_date:
        data["leaderboard"] = await leaderboard(user_id, day, timestamp)
    if needs_catalog and request.query.get("opened") == "1":
        await db.log_feature(user_id, "detective_open")
    return reply(**data)


def register_routes(app):
    app.router.add_get("/rock-detective/", page)
    app.router.add_get("/api/rock-detective/game", game)
    app.router.add_post("/api/rock-detective/game", game)
