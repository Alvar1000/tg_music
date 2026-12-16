"""Общая битва песен: один раунд в сутки, один голос за каждую пару."""
import hashlib
import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit

from aiohttp import web

import config
import webapp_auth
from database import db

PAGE = config.BASE_DIR / "webapp" / "battle" / "index.html"
AUDIO_DIR = config.CONTENT_DIR / "battle_audio"
LOCAL_PREVIEW = re.compile(r"/battle/audio/([a-z0-9_-]+_preview\.mp3)")
PAIRS_PER_DAY = {15: (7, 4, 2, 1), 16: (8, 4, 2, 1), 32: (16, 8, 4, 2, 1)}


def _https(url):
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme == "https" and bool(parts.hostname)
    except ValueError:
        return False


def _preview_path(url):
    match = LOCAL_PREVIEW.fullmatch(url) if isinstance(url, str) else None
    if not match:
        return None
    path = AUDIO_DIR / match[1]
    return path if not path.is_symlink() and path.is_file() else None


def load_settings() -> dict | None:
    data = config.load_content("song_battle.json", default={})
    if not isinstance(data, dict) or not isinstance(data.get("id"), str):
        return None
    if not re.fullmatch(r"[a-z0-9_-]{1,64}", data["id"]):
        return None
    if not isinstance(data.get("title"), str) or not data["title"].strip():
        return None
    if data.get("start") is not None:
        try:
            start = date.fromisoformat(data["start"])
            if start.isoformat() != data["start"] or start > date.max - timedelta(days=5):
                return None
        except (ValueError, TypeError):
            return None
    tracks = data.get("tracks")
    if not isinstance(tracks, list) or len(tracks) not in PAIRS_PER_DAY:
        return None
    songs = set()
    for track in tracks:
        if not isinstance(track, dict):
            return None
        if any(not isinstance(track.get(k), str) or not track[k].strip() for k in ("artist", "title")):
            return None
        url, preview = track.get("url", ""), track.get("preview", "")
        if not url and not preview:
            return None
        if url != "" and not _https(url):
            return None
        if track.get("cover") and not _https(track["cover"]):
            return None
        if preview and not _https(preview) and _preview_path(preview) is None:
            return None
        songs.add((track["artist"].strip().casefold(), track["title"].strip().casefold()))
    if len(songs) != len(tracks):
        return None
    return data


def menu_url(user_id: int) -> str | None:
    if not config.WEBAPP_URL:
        return None
    settings = load_settings()
    if settings and (settings.get("start") or user_id in config.ADMIN_IDS):
        return f"{config.WEBAPP_URL}/battle/"
    return None


async def _snapshot(settings, today):
    if not settings.get("start"):
        # У админов отдельная пробная сетка. Замена треков сбрасывает только пробу.
        digest = hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()
        return {**settings, "id": f"draft:{digest}", "start": today}
    saved = await db.get_song_battle(settings["id"])
    if saved:
        return saved
    if settings["start"] > today:
        return settings
    # Жребий для каждой возможной ничьей фиксируем до голосования и не выдаём клиенту.
    sizes = PAIRS_PER_DAY[len(settings["tracks"])]
    lot = [[secrets.randbelow(2) for _ in range(size)] for size in sizes]
    return await db.freeze_song_battle({**settings, "lot": lot})


def bracket(settings: dict, today: str, totals: dict) -> dict:
    """Воспроизводим общую сетку из закрытых дней, даже после простоя сервера."""
    start = date.fromisoformat(settings["start"])
    seeds = list(range(len(settings["tracks"])))
    rounds = []
    champion = None
    for number, count in enumerate(PAIRS_PER_DAY[len(seeds)]):
        day = (start + timedelta(days=number)).isoformat()
        pairs = []
        stage = {"date": day, "size": count, "pairs": pairs}
        # При 15 песнях последняя занимает свободное место в 1/4 без голосования.
        if number == 0 and len(seeds) % 2:
            stage["bye"] = seeds[-1]
            stage["size"] += 1
        rounds.append(stage)
        if day > today:
            continue
        winners = []
        for i in range(count):
            opponents = seeds[2 * i:2 * i + 2]
            first, second, choice = totals.get((day, i), (0, 0, None))
            pair = {"tracks": opponents, "choice": choice}
            if day < today or choice is not None:
                pair["votes"] = [first, second]
            if day < today:
                # Пустые пары проходят по жребию. Без голосов в финале титул не присуждаем.
                if count > 1 or first + second:
                    side = settings["lot"][number][i] if first == second else int(second > first)
                    pair["winner"] = opponents[side]
                    winners.append(opponents[side])
            pairs.append(pair)
        if day < today and "bye" in stage:
            winners.append(stage["bye"])
        seeds = winners
        if len(winners) == 1:
            champion = winners[0]
    return {"rounds": rounds, "champion": champion}


def _reply(status=200, **body):
    return web.json_response(body, status=status, headers={"Cache-Control": "no-store"})


async def state(request):
    signed = webapp_auth.validate_init_data(request.headers.get("X-Telegram-Init-Data", ""), config.BOT_TOKEN)
    user_id = webapp_auth.extract_user_id(signed) if signed else None
    if user_id is None:
        return _reply(401, message="Нажми «🎸 БИТВА SIX SEVEN» в меню бота в Telegram.")
    admin = user_id in config.ADMIN_IDS
    if not admin and not await db.user_is_subscribed(user_id):
        return _reply(403, message="Проверь подписку на канал в меню бота.")
    settings = load_settings()
    if not settings or (not settings.get("start") and not admin):
        return _reply(404, message="Битва пока не объявлена.")

    now = datetime.now(timezone.utc)
    today = now.date().isoformat()
    settings = await _snapshot(settings, today)
    battle_id = settings["id"]
    if request.method == "POST":
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            return _reply(400, message="Не удалось прочитать голос.")
        stage = (now.date() - date.fromisoformat(settings["start"])).days
        sizes = PAIRS_PER_DAY[len(settings["tracks"])]
        if body.get("id") != battle_id or body.get("date") != today or not 0 <= stage < len(sizes):
            return _reply(409, message="Этот раунд закрыт. Обнови сетку.")
        pair, side = body.get("pair"), body.get("side")
        if type(pair) is not int or not 0 <= pair < sizes[stage] or type(side) is not int or side not in (0, 1):
            return _reply(400, message="Выбери одну из двух песен в текущей паре.")
        if not await db.vote_in_song_battle(battle_id, today, pair, user_id, side):
            return _reply(409, message="Сетка изменилась. Обнови страницу.")

    totals = await db.song_battle_totals(battle_id, user_id)
    return _reply(id=battle_id, title=settings["title"], tracks=settings["tracks"],
                  preview=battle_id.startswith("draft:"),
                  date=today, server_time=now.timestamp(), **bracket(settings, today, totals))


async def page(request):
    return web.FileResponse(PAGE)


async def preview_audio(request):
    path = _preview_path(request.path)
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Type": "audio/mpeg"})


def register_routes(app):
    app.router.add_get("/battle/", page)
    app.router.add_get("/battle", page)
    art = PAGE.parent / "art"
    if art.is_dir():
        app.router.add_static("/battle/art/", art)
    app.router.add_get("/battle/audio/{filename}", preview_audio)
    app.router.add_get("/api/battle/state", state)
    app.router.add_post("/api/battle/vote", state)
