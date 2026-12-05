"""Команда /start и проверка подписки (гейт)."""
import logging
import re

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, Message

from database import db
from handlers.duel import open_invite_gate, show_open_offer
from handlers.menu import show_main_menu
from middlewares.subscription import is_subscribed, show_gate

logger = logging.getLogger(__name__)
router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message, command: CommandObject) -> None:
    user = message.from_user
    await db.upsert_user(user.id, user.username, user.full_name)

    subscribed = await is_subscribed(message.bot, user.id)
    await db.set_subscribed(user.id, subscribed, user.username, user.full_name)

    if command.args and command.args.startswith("duel_"):
        match = re.fullmatch(r"duel_([0-9]{1,18})", command.args)
        if not match:
            await message.answer("Этот вызов недоступен.")
        elif subscribed:
            await show_open_offer(message, int(match[1]))
        else:
            await open_invite_gate(message.bot, user.id, int(match[1]))
    elif subscribed:
        await show_main_menu(message, greeting=True)
    else:
        await show_gate(message)


@router.callback_query(F.data == "check_sub")
async def check_subscription(callback: CallbackQuery) -> None:
    user = callback.from_user
    subscribed = await is_subscribed(callback.bot, user.id)
    await db.set_subscribed(user.id, subscribed, user.username, user.full_name)

    if subscribed:
        await callback.answer("Готово! Добро пожаловать 🤘")
        await show_main_menu(callback, greeting=True)
    else:
        # show_gate сам покажет всплывающий алерт «ещё не подписан».
        await show_gate(callback)
