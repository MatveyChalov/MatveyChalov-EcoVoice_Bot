# -*- coding: utf-8 -*-
"""Локальный веб-сервер: документация, демо-чат и анализ фотографий."""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import os
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

from openai import OpenAI

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("EcoVoiceWeb")

HOST = "127.0.0.1"
PORT = 8090

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sites", "ecovoice-docs")
INDEX = os.path.join(ROOT, "index.html")

TEXT_BASE_URL = os.getenv("AI_BASE_URL", "http://127.0.0.1:8080/v1")
TEXT_MODEL = os.getenv("AI_MODEL", "qwen2.5-7b-instruct")

VISION_BASE_URL = os.getenv("VISION_BASE_URL", "http://127.0.0.1:8081/v1")
VISION_MODEL = os.getenv("VISION_MODEL", "qwen2.5-vl-3b")

MAX_UPLOAD = 8 * 1024 * 1024
MAX_MESSAGE = 2000

TEXT_SYSTEM = (
    "Ты — EcoVoice Bot, помощник по экологии. Отвечай по-русски кратко: "
    "3–5 предложений, конкретные советы, без вступлений. Если вопрос не про "
    "экологию, всё равно помоги по существу."
)

VISION_PROMPT = (
    "Определи, что изображено: товар, упаковка или чек. Оцени экологичность "
    "по шкале от 0 до 10, объясни решение в двух-трёх предложениях и дай два "
    "практичных совета. Ответ не длиннее 700 знаков."
)


def _client(base_url: str, timeout: int = 120) -> OpenAI:
    return OpenAI(api_key="local", base_url=base_url, timeout=timeout, max_retries=0)


def _model_ready(base_url: str) -> bool:
    try:
        _client(base_url, timeout=3).models.list()
        return True
    except Exception:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "EcoVoiceWeb/1.0"

    def log_message(self, fmt: str, *args) -> None:
        logger.info("%s - %s", self.address_string(), fmt % args)

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path: str) -> None:
        candidate = os.path.abspath(os.path.join(ROOT, unquote(path).lstrip("/")))
        if not candidate.startswith(os.path.abspath(ROOT) + os.sep):
            self.send_error(404)
            return
        if not os.path.isfile(candidate):
            self.send_error(404)
            return

        content_type = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
        with open(candidate, "rb") as file:
            data = file.read()

        self.send_response(200)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8" if content_type.startswith("text/") else content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/health":
            self._send_json(
                200,
                {
                    "text": _model_ready(TEXT_BASE_URL),
                    "vision": _model_ready(VISION_BASE_URL),
                    "text_model": TEXT_MODEL,
                    "vision_model": VISION_MODEL,
                },
            )
            return
        if path in ("", "/"):
            path = "/index.html"
        self._send_file(path)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/chat":
            self._handle_chat()
        elif path == "/api/photo":
            self._handle_photo()
        else:
            self._send_json(404, {"error": "Неизвестный маршрут"})

    def _read_body(self, limit: int) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send_json(400, {"error": "Некорректная длина запроса"})
            return None
        if length <= 0 or length > limit:
            self._send_json(413, {"error": "Слишком большой запрос"})
            return None
        return self.rfile.read(length)

    def _handle_chat(self) -> None:
        raw = self._read_body(64 * 1024)
        if raw is None:
            return
        try:
            payload = json.loads(raw.decode("utf-8"))
            message = str(payload.get("message", "")).strip()
            history = payload.get("history") or []
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._send_json(400, {"error": "Некорректный JSON"})
            return
        if not message:
            self._send_json(400, {"error": "Пустой вопрос"})
            return
        if len(message) > MAX_MESSAGE:
            self._send_json(400, {"error": "Вопрос слишком длинный"})
            return

        messages = [{"role": "system", "content": TEXT_SYSTEM}]
        for item in history[-8:]:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = str(item.get("content", ""))[:MAX_MESSAGE]
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})
        messages.append({"role": "user", "content": message})

        try:
            response = _client(TEXT_BASE_URL).chat.completions.create(
                model=TEXT_MODEL,
                messages=messages,
                temperature=0.5,
                max_tokens=500,
            )
            answer = (response.choices[0].message.content or "").strip()
            if not answer:
                raise RuntimeError("Пустой ответ")
        except Exception as error:
            logger.warning("Текстовая модель недоступна: %s", error)
            self._send_json(502, {"error": "Текстовая модель не отвечает. Проверьте llama-server на порту 8080."})
            return

        self._send_json(200, {"answer": answer})

    def _read_form_image(self) -> tuple[str, bytes] | None:
        header = self.headers.get("Content-Type") or ""
        boundary = ""
        for part in header.split(";")[1:]:
            key, _, value = part.strip().partition("=")
            if key.lower() == "boundary":
                boundary = value.strip('"')
        if not boundary:
            self._send_json(400, {"error": "Некорректная форма"})
            return None

        raw = self._read_body(MAX_UPLOAD + 64 * 1024)
        if raw is None:
            return None

        marker = b"--" + boundary.encode()
        for chunk in raw.split(marker):
            if b"filename=" not in chunk:
                continue
            head, _, body = chunk.partition(b"\r\n\r\n")
            body = body.rstrip(b"\r\n-")
            lowered = head.lower()
            if b"image/jpeg" in lowered:
                mime = "image/jpeg"
            elif b"image/png" in lowered:
                mime = "image/png"
            elif b"image/webp" in lowered:
                mime = "image/webp"
            else:
                mime = "image/jpeg"
            if not body:
                break
            return mime, body

        self._send_json(400, {"error": "В форме нет изображения"})
        return None

    def _handle_photo(self) -> None:
        content_type = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if content_type == "multipart/form-data":
            image = self._read_form_image()
            if image is None:
                return
            mime, raw = image
        elif content_type.startswith("image/"):
            if content_type not in {"image/jpeg", "image/png", "image/webp"}:
                self._send_json(415, {"error": "Поддерживаются JPEG, PNG и WebP"})
                return
            body = self._read_body(MAX_UPLOAD)
            if body is None:
                return
            mime, raw = content_type, body
        else:
            self._send_json(415, {"error": "Пришлите изображение в формате JPEG, PNG или WebP"})
            return

        data_url = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

        try:
            response = _client(VISION_BASE_URL, timeout=240).chat.completions.create(
                model=VISION_MODEL,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": VISION_PROMPT},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                temperature=0.3,
                max_tokens=700,
            )
            answer = (response.choices[0].message.content or "").strip()
            if not answer:
                raise RuntimeError("Пустой ответ")
        except Exception as error:
            logger.warning("Vision-модель недоступна: %s", error)
            self._send_json(502, {"error": "Модель для фото не отвечает. Проверьте llama-server на порту 8081."})
            return

        self._send_json(200, {"answer": answer})


class Server(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def main() -> None:
    if not os.path.isfile(INDEX):
        raise SystemExit(f"Не найден файл сайта: {INDEX}")

    server = Server((HOST, PORT), Handler)
    logger.info("Сайт доступен: http://%s:%s", HOST, PORT)
    if os.getenv("WEB_OPEN_BROWSER") == "1":
        threading.Timer(
            1.5, lambda: webbrowser.open(f"http://{HOST}:{PORT}")
        ).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Сервер остановлен")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()