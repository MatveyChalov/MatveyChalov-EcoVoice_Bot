# -*- coding: utf-8 -*-
"""
EcoVoice Bot — единый файл для запуска в Google Colab или на сервере.
Поднимает локальную модель Qwen через Ollama, синтез речи и Telegram-бота.
"""

# ---------------------------------------------------------------------------
# Настройки
# ---------------------------------------------------------------------------
BOT_TOKEN = ""

TEXT_MODEL = "qwen2.5:7b"
VISION_MODEL = "qwen2.5vl:7b"
VISION_ENABLED = True

OLLAMA_HOST = "127.0.0.1"
OLLAMA_PORT = 11434

MEMORY_LEN = 8
TTS_MAX_CHARS = 1400

# ---------------------------------------------------------------------------
# Зависимости
# ---------------------------------------------------------------------------
import subprocess
import sys

try:
    import aiogram  # noqa: F401
except ImportError:
    subprocess.run(
        "apt-get update -qq && apt-get install -y -qq ffmpeg libopus0",
        shell=True,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "-q",
            "aiogram",
            "openai",
            "edge-tts",
        ],
        check=False,
    )

import asyncio
import base64
import http.client
import logging
import os
import random
import re
import shutil
import subprocess
import time

import edge_tts
from openai import OpenAI

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("EcoVoiceBot")

TEMP = "temp"
os.makedirs(TEMP, exist_ok=True)

HISTORY = {}

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не задан")


# ---------------------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------------------
def ollama_is_up() -> bool:
    try:
        conn = http.client.HTTPConnection(OLLAMA_HOST, OLLAMA_PORT, timeout=3)
        conn.request("GET", "/api/tags")
        conn.getresponse().read()
        conn.close()
        return True
    except OSError:
        return False


def wait_for_ollama(timeout: int = 180) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if ollama_is_up():
            return
        time.sleep(2)
    raise RuntimeError("Ollama не отвечает")


def pull_model(model: str) -> bool:
    result = subprocess.run(
        ["ollama", "pull", model],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def ensure_ollama() -> None:
    if not shutil.which("ollama"):
        result = subprocess.run(
            "curl -fsSL https://ollama.com/install.sh | bash",
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode != 0:
            raise RuntimeError("Не удалось установить Ollama")

    if not ollama_is_up():
        log_path = os.path.join(TEMP, "ollama.log")
        with open(log_path, "w") as log:
            subprocess.Popen(["ollama", "serve"], stdout=log, stderr=subprocess.STDOUT)
        wait_for_ollama()

    if not pull_model(TEXT_MODEL):
        logger.warning("Модель %s недоступна", TEXT_MODEL)


def ensure_vision_model() -> bool:
    if not VISION_ENABLED:
        return False
    if pull_model(VISION_MODEL):
        return True
    logger.warning("Модель %s недоступна, анализ фото отключён", VISION_MODEL)
    return False


ensure_ollama()
VISION_ENABLED = ensure_vision_model()

# ---------------------------------------------------------------------------
# ИИ
# ---------------------------------------------------------------------------
AI_BASE_URL = f"http://{OLLAMA_HOST}:{OLLAMA_PORT}/v1"
_client = None


def get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(api_key="ollama", base_url=AI_BASE_URL)
    return _client


SYSTEM_PROMPT = (
    "Ты — EcoVoice Bot, помощник на русском языке. "
    "Отвечай на любые вопросы, но темы экологии и углеродного следа "
    "считай приоритетными и давай практичные советы. "
    "Пиши кратко, до 700 знаков. Отвечай только по-русски: никаких "
    "китайских иероглифов, английских вставок и слов на других языках. "
    "Не меняй тему и не добавляй того, о чём не спрашивали. "
    "В конце добавляй блок КАРТОЧКА с тезисами на 1–3 строки. "
    "Не выдумывай новости, события и цифры: если не уверен, скажи прямо."
)

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def chat(messages: list, model: str, temperature: float = 0.5, max_tokens: int = 700) -> str:
    response = get_client().chat.completions.create(
        model=model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    content = response.choices[0].message.content
    if not content:
        raise RuntimeError("Пустой ответ модели")
    return content.strip()


def analyze_text(chat_id: int, text: str) -> str:
    history = HISTORY.setdefault(chat_id, [])
    history.append(("user", text))
    if len(history) > MEMORY_LEN:
        history[:] = history[-MEMORY_LEN:]

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += [{"role": role, "content": value} for role, value in history]

    answer = chat(messages, TEXT_MODEL)
    if _CJK_RE.search(answer):
        messages += [
            {"role": "assistant", "content": answer},
            {
                "role": "user",
                "content": (
                    "Ответь ещё раз строго по-русски, без иероглифов "
                    "и слов на других языках. Кратко."
                ),
            },
        ]
        answer = chat(messages, TEXT_MODEL, temperature=0.1)
    if _CJK_RE.search(answer):
        answer = (
            "Не получилось ответить по-русски. Переформулируйте вопрос, "
            "пожалуйста."
        )
    history.append(("assistant", answer))
    if len(history) > MEMORY_LEN:
        history[:] = history[-MEMORY_LEN:]
    return answer


def analyze_image(image_path: str) -> str:
    if not VISION_ENABLED:
        return (
            "Анализ фотографий сейчас недоступен. Опиши товар или чек "
            "словами — я оценю экологичность и предложу альтернативы."
        )

    with open(image_path, "rb") as image:
        encoded = base64.b64encode(image.read()).decode("utf-8")

    prompt = (
        "Определи, что изображено: товар, упаковка или чек. Оцени "
        "экологичность по шкале от 0 до 10, учитывая материал, "
        "перерабатываемость, пластик и упаковку. Дай 2–3 конкретных совета "
        "и заверши блоком КАРТОЧКА."
    )

    return chat(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/jpeg;base64,{encoded}"},
                    },
                ],
            },
        ],
        VISION_MODEL,
        max_tokens=800,
    )


# ---------------------------------------------------------------------------
# Голос
# ---------------------------------------------------------------------------
async def text_to_voice(text: str, output_path: str) -> str:
    mp3_path = output_path + ".mp3"
    last_error = None

    for voice in ("ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural"):
        for attempt in range(3):
            try:
                communicate = edge_tts.Communicate(text, voice, rate="-10%")
                await communicate.save(mp3_path)
                if os.path.getsize(mp3_path) > 0:
                    subprocess.run(
                        [
                            "ffmpeg",
                            "-y",
                            "-loglevel",
                            "error",
                            "-i",
                            mp3_path,
                            "-c:a",
                            "libopus",
                            "-b:a",
                            "48k",
                            output_path,
                        ],
                        capture_output=True,
                    )
                    return output_path
            except Exception as error:
                last_error = error
                await asyncio.sleep(1 + attempt)

    raise RuntimeError(f"Синтез речи не удался: {last_error}")


def cleanup(*paths: str) -> None:
    for path in paths:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Telegram
# ---------------------------------------------------------------------------
from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, Message

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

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


async def send_answer(message: Message, text: str) -> None:
    try:
        await message.answer(text)
    except TelegramAPIError as error:
        logger.warning("Не удалось отправить текст: %s", error)

    voice_path = None
    try:
        voice_text = text[:TTS_MAX_CHARS]
        if len(text) > TTS_MAX_CHARS:
            voice_text += "..."
        voice_path = await text_to_voice(voice_text, os.path.join(TEMP, "voice.ogg"))
        await message.answer_voice(FSInputFile(voice_path))
    except Exception as error:
        logger.warning("Не удалось отправить голосовое сообщение: %s", error)
    finally:
        cleanup(voice_path, os.path.join(TEMP, "voice.ogg"))


async def safe_answer(message: Message, text: str) -> None:
    try:
        await send_answer(message, text)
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
        photo_path = os.path.join(TEMP, f"{photo.file_id}.jpg")
        await bot.download_file(file.file_path, destination=photo_path)
        await safe_answer(message, analyze_image(photo_path))
    except Exception:
        logger.exception("Ошибка при обработке фото")
        await safe_answer(message, "Не удалось проанализировать фото. Попробуй ещё раз.")
    finally:
        cleanup(photo_path)


@dp.message(F.text)
async def handle_text(message: Message) -> None:
    await bot.send_chat_action(message.chat.id, "typing")
    try:
        answer = analyze_text(message.chat.id, message.text)
    except Exception as error:
        logger.exception("Ошибка при обращении к модели")
        await safe_answer(message, f"Не удалось получить ответ: {str(error)[:150]}")
        return
    await safe_answer(message, answer)


@dp.errors()
async def handle_error(event) -> None:
    logger.exception("Необработанная ошибка: %r", event.exception)


# ---------------------------------------------------------------------------
# Запуск
# ---------------------------------------------------------------------------
logger.info("Бот запущен: текст %s, фото %s", TEXT_MODEL, VISION_MODEL if VISION_ENABLED else "выкл")
await bot.delete_webhook(drop_pending_updates=True)
await dp.start_polling(bot)