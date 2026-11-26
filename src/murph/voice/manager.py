"""Fachada de voz usada por la CLI."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from murph.voice.stt import build_stt
from murph.voice.tts import build_tts, play_audio

if TYPE_CHECKING:
    from murph.config import Settings


class VoiceManager:
    def __init__(self, settings: Settings) -> None:
        config = settings.voice
        self.enabled: bool = bool(config.get("enabled")) or os.getenv("MURPH_VOICE_ENABLE") == "1"
        self.auto_speak: bool = bool(config.get("auto_speak"))
        self.stt = build_stt(config.get("stt", {}))
        self.tts = build_tts(config.get("tts", {}))
        self.output_dir: Path = settings.root / "data" / "voice"
        self.output_dir.mkdir(parents=True, exist_ok=True)

    async def speak(self, text: str) -> Path:
        path = self.output_dir / "last_response.wav"
        await self.tts.synthesize(text, path)
        play_audio(path)
        return path

    async def transcribe(self, path: str | Path) -> str:
        return await self.stt.transcribe(path)

    async def listen(self, max_seconds: float = 12.0) -> tuple[str, Path]:
        """Escucha al usuario, transcribe y devuelve (texto, archivo de audio)."""
        from murph.voice.mic import record_until_silence

        path = self.output_dir / "mic.wav"
        await record_until_silence(path, max_seconds=max_seconds)
        return (await self.transcribe(path)).strip(), path

    def describe(self) -> str:
        return f"STT: {self.stt.name} · TTS: {self.tts.name} · {'activada' if self.enabled else 'desactivada'}"
