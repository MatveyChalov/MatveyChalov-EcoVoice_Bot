# -*- coding: utf-8 -*-
"""Telegram-бот EcoVoice: обработка команд, текста и фотографий."""

from __future__ import annotations

import asyncio
import logging
import os
import random

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, Message
from dotenv import load_dotenv

import ai_service
import voice_service

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("EcoVoiceBot")

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
PHOTO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp")
os.makedirs(PHOTO_DIR, exist_ok=True)

MEMORY_LEN = 8
MEMORY_CHARS = 3000

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

HISTORY: dict[int, list[tuple[str, str]]] = {}

MENU_TEXT = (
    "EcoVoice Bot — универсальный помощник.\n\n"
    "Умею:\n"
    "— отвечать на любые вопросы текстом;\n"
    "— анализировать фото товара, упаковки или чека;\n"
    "— помнить контекст беседы;\n"
    "— дублировать ответ голосом.\n\n"
    "Команды:\n"
    "/help — это меню\n"
    "/new — начать новый диалог\n"
    "/tip — случайный экосовет"
)

ECO_TIPS = [
    "Выключай технику из розетки в режиме ожидания — это экономит до 10% энергии.",
    "Короткий душ вместо ванны экономит около 50 литров воды.",
    "Готовь под крышкой: еда доходит быстрее и тратит меньше энергии.",
    "Цифровые чеки вместо бумажных экономят деревья и ресурсы на печать.",
    "Сортируй отходы: раздельный сбор заметно сокращает объём мусора.",
    "Покупай вещи осознанно — качество важнее количества.",
    "Короткие расстояния лучше проходить пешком.",
    "Старые вещи сдавай на переработку, а не выбрасывай.",
]


def _remember(chat_id: int, voice: str, text: str) -> None:
    history = HISTORY.setdefault(chat_id, [])
    history.append((voice, text))
    while history and (
        len(history) > MEMORY_LEN
        or sum(len(message) for _, message in history) > MEMORY_CHARS
    ):
        history.pop(0)


async def send_text_and_voice(message: Message, text: str) -> None:
    try:
        await message.answer(text)
    except TelegramAPIError as error:
        logger.warning("Не удалось отправить текст: %s", error)

    voice_path = None
    try:
        voice_path = await voice_service.text_to_voice(text)
        await message.answer_voice(FSInputFile(voice_path))
    except Exception as error:
        logger.warning("Не удалось отправить голосовое сообщение: %s", error)
    finally:
        voice_service.cleanup_voice(voice_path)


async def safe_answer(message: Message, text: str) -> None:
    try:
        await send_text_and_voice(message, text)
    except Exception:
        logger.exception("Ошибка при отправке ответа")
        try:
            await message.answer(text)
        except TelegramAPIError:
            pass


@dp.message(CommandStart())
async def start(message: Message) -> None:
    HISTORY.pop(message.chat.id, None)
    await safe_answer(
        message,
        "Привет! Я EcoVoice Bot. Задай вопрос или пришли фото. "
        "Все возможности — в /help.",
    )


@dp.message(Command("help", "menu"))
async def help_command(message: Message) -> None:
    await safe_answer(message, MENU_TEXT)


@dp.message(Command("new", "reset", "clear"))
async def new_dialog(message: Message) -> None:
    HISTORY.pop(message.chat.id, None)
    await safe_answer(message, "Начинаем новый диалог. Память очищена.")


@dp.message(Command("tip"))
async def tip(message: Message) -> None:
    await safe_answer(message, random.choice(ECO_TIPS))


@dp.message(F.photo)
async def handle_photo(message: Message) -> None:
    await bot.send_chat_action(message.chat.id, "typing")
    photo_path = None
    try:
        photo = message.photo[-1]
        file = await bot.get_file(photo.file_id)
        photo_path = os.path.join(PHOTO_DIR, f"{photo.file_id}.jpg")
        await bot.download_file(file.file_path, destination=photo_path)
        await safe_answer(message, ai_service.analyze_image(photo_path))
    except Exception:
        logger.exception("Ошибка при обработке фото")
        await safe_answer(message, "Не удалось проанализировать фото. Попробуй ещё раз.")
    finally:
        if photo_path and os.path.exists(photo_path):
            try:
                os.remove(photo_path)
            except OSError:
                pass


@dp.message(F.text)
async def handle_text(message: Message) -> None:
    await bot.send_chat_action(message.chat.id, "typing")
    try:
        answer = ai_service.analyze_text(
            message.text, HISTORY.get(message.chat.id) or []
        )
    except Exception as error:
        logger.exception("Ошибка при обращении к модели")
        await safe_answer(message, f"Не удалось получить ответ: {str(error)[:150]}")
        return
    _remember(message.chat.id, "user", message.text)
    _remember(message.chat.id, "assistant", answer)
    await safe_answer(message, answer)


@dp.errors()
async def handle_error(event) -> None:
    logger.exception("Необработанная ошибка: %r", event.exception)


async def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN не задан. Укажите его в файле .env.")
    logger.info("EcoVoice Bot запущен")
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Бот остановлен")