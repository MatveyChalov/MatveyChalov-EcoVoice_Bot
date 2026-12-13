# -*- coding: utf-8 -*-
"""Проверка подключения к ИИ-серверу из настроек .env."""

from __future__ import annotations

import os
import sys

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv()

BASE_URL = os.getenv("AI_BASE_URL", "http://127.0.0.1:8080/v1")
API_KEY = os.getenv("AI_API_KEY", "local")
MODEL = os.getenv("AI_MODEL", "qwen2.5-7b-instruct")


def main() -> int:
    client = OpenAI(api_key=API_KEY or "local", base_url=BASE_URL)

    print(f"Сервер: {BASE_URL}")
    print(f"Модель: {MODEL}")

    try:
        models = client.models.list()
        names = [item.id for item in models.data]
        print(f"Доступно моделей: {len(names)}")
        for name in names:
            print(f"  - {name}")
    except Exception as error:
        print(f"Сервер недоступен: {type(error).__name__}: {error}")
        return 1

    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": "Ответь одним словом: работает?"}],
            temperature=0,
        )
        print("Ответ модели:", response.choices[0].message.content.strip())
    except Exception as error:
        print(f"Модель не отвечает: {type(error).__name__}: {error}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())