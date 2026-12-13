# -*- coding: utf-8 -*-
"""AI-сервис: текст и изображения через OpenAI-совместимый API."""

from __future__ import annotations

import base64
import os
import re

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

AI_API_KEY = os.getenv("AI_API_KEY", "")
AI_BASE_URL = os.getenv("AI_BASE_URL", "http://127.0.0.1:8080/v1")
AI_MODEL = os.getenv("AI_MODEL", "qwen2.5-7b-instruct")
AI_VISION_MODEL = os.getenv("AI_VISION_MODEL", AI_MODEL)
AI_VISION_BASE_URL = os.getenv("AI_VISION_BASE_URL", AI_BASE_URL)
AI_VISION_ENABLED = os.getenv("AI_VISION_ENABLED", "true").lower() not in {
    "0",
    "false",
    "no",
    "off",
}

Message = dict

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

_clients: dict[str, OpenAI] = {}


def _get_client(base_url: str) -> OpenAI:
    client = _clients.get(base_url)
    if client is None:
        client = OpenAI(api_key=AI_API_KEY or "local", base_url=base_url)
        _clients[base_url] = client
    return client


def _to_data_url(path: str) -> str:
    with open(path, "rb") as image:
        encoded = base64.b64encode(image.read()).decode("utf-8")

    ext = os.path.splitext(path)[1].lower()
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(ext, "image/jpeg")
    return f"data:{mime};base64,{encoded}"


def _complete(messages: list[Message], temperature: float = 0.3, max_tokens: int = 500) -> str:
    response = _get_client(AI_BASE_URL).chat.completions.create(
        model=AI_MODEL,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    content = response.choices[0].message.content
    if not content:
        raise RuntimeError("Модель вернула пустой ответ.")
    return content.strip()


def _has_foreign_script(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def analyze_text(user_text: str, history: list[Message] | None = None) -> str:
    """Возвращает ответ модели на текстовое сообщение пользователя."""
    messages: list[Message] = [{"role": "system", "content": SYSTEM_PROMPT}]
    if history:
        messages.extend(
            {"role": role, "content": content} for role, content in history
        )
    messages.append({"role": "user", "content": user_text})

    answer = _complete(messages)

    if _has_foreign_script(answer):
        messages.append({"role": "assistant", "content": answer})
        messages.append(
            {
                "role": "user",
                "content": (
                    "Ответь ещё раз строго по-русски, без иероглифов "
                    "и слов на других языках. Кратко."
                ),
            }
        )
        answer = _complete(messages, temperature=0.1)

    if _has_foreign_script(answer):
        return (
            "Не получилось ответить по-русски. Переформулируйте вопрос, "
            "пожалуйста — помогу с экологией, покупками и бытовыми привычками."
        )

    return answer


def analyze_image(image_path: str) -> str:
    """Возвращает экологическую оценку товара, упаковки или чека по фото."""
    if not AI_VISION_ENABLED:
        return (
            "Анализ фотографий сейчас недоступен. Опиши товар или чек "
            "словами — я оценю экологичность и предложу альтернативы."
        )

    prompt = (
        "Определи, что изображено: товар, упаковка или чек. Оцени "
        "экологичность по шкале от 0 до 10, учитывая материал, "
        "перерабатываемость, пластик и упаковку. Дай 2–3 конкретных совета "
        "и заверши блоком КАРТОЧКА."
    )

    response = _get_client(AI_VISION_BASE_URL).chat.completions.create(
        model=AI_VISION_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": _to_data_url(image_path)}},
                ],
            },
        ],
        temperature=0.3,
    )
    content = response.choices[0].message.content
    if not content:
        raise RuntimeError("Модель вернула пустой ответ по изображению.")
    return content.strip()