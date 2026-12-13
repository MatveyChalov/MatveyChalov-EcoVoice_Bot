# -*- coding: utf-8 -*-
"""Синтез речи через edge-tts и конвертация в OGG/Opus."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile

import edge_tts

TTS_VOICE = "ru-RU-SvetlanaNeural"
TTS_FALLBACK_VOICES = ("ru-RU-DmitryNeural",)
TTS_RATE = "-10%"
VOICE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp")


def _find_ffmpeg() -> str | None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        return ffmpeg
    configured = os.getenv("FFMPEG_PATH")
    if configured and os.path.exists(configured):
        return configured
    return None


def _to_opus(mp3_path: str, ogg_path: str, ffmpeg: str) -> bool:
    result = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-loglevel",
            "error",
            "-i",
            mp3_path,
            "-c:a",
            "libopus",
            "-b:a",
            "48k",
            ogg_path,
        ],
        capture_output=True,
    )
    return os.path.exists(ogg_path) and result.returncode == 0


async def _synthesize(text: str, path: str) -> None:
    """Синтезирует речь с повторами и запасным голосом."""
    last_error = None
    for voice in (TTS_VOICE,) + TTS_FALLBACK_VOICES:
        for attempt in range(3):
            try:
                communicate = edge_tts.Communicate(text, voice=voice, rate=TTS_RATE)
                await communicate.save(path)
                if os.path.getsize(path) > 0:
                    return
            except Exception as error:
                last_error = error
                await asyncio.sleep(1 + attempt)
    raise RuntimeError(f"Синтез речи не удался: {last_error}")


async def text_to_voice(
    text: str,
    output_path: str | None = None,
    output_format: str = "opus",
) -> str:
    """Генерирует речь из текста; возвращает путь к аудиофайлу."""
    os.makedirs(VOICE_DIR, exist_ok=True)

    if output_path is None:
        suffix = ".ogg" if output_format == "opus" else ".mp3"
        with tempfile.NamedTemporaryFile(dir=VOICE_DIR, suffix=suffix, delete=False) as tmp:
            output_path = tmp.name

    intermediate = None
    try:
        if output_format == "opus":
            intermediate = output_path.rsplit(".", 1)[0] + "_raw.mp3"
            ffmpeg = _find_ffmpeg()
            if ffmpeg:
                await _synthesize(text, intermediate)
                if not _to_opus(intermediate, output_path, ffmpeg):
                    shutil.copy2(intermediate, output_path)
                return output_path

        await _synthesize(text, output_path)
        return output_path
    finally:
        if intermediate and os.path.exists(intermediate):
            os.remove(intermediate)


def cleanup_voice(*paths: str | None) -> None:
    for path in paths:
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass


if __name__ == "__main__":
    demo = asyncio.run(text_to_voice("Привет! Я помогу снизить углеродный след."))
    print("Создан файл:", demo)
    cleanup_voice(demo)