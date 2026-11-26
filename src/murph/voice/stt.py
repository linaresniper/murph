"""Transcripción de audio: local con faster-whisper o gratis con Groq."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, Protocol


class STTBackend(Protocol):
    name: str

    async def transcribe(self, path: str | Path) -> str: ...


class NullSTT:
    name = "none"

    async def transcribe(self, path: str | Path) -> str:
        raise RuntimeError(
            "STT no configurado. Instala el extra de voz: uv sync --extra voice"
        )


class FasterWhisperSTT:
    name = "faster_whisper"

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self._model: Any | None = None

    def _load(self) -> Any:
        if self._model is None:
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                self.config.get("model", "small"),
                device=self.config.get("device", "cpu"),
                compute_type=self.config.get("compute_type", "int8"),
            )
        return self._model

    async def transcribe(self, path: str | Path) -> str:
        model = await asyncio.to_thread(self._load)

        language = self.config.get("language", "es")

        def run() -> str:
            segments, _ = model.transcribe(str(path), language=language, vad_filter=True)
            return " ".join(segment.text.strip() for segment in segments).strip()

        return await asyncio.to_thread(run)


class GroqSTT:
    name = "groq"

    async def transcribe(self, path: str | Path) -> str:
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise RuntimeError("Groq STT necesita GROQ_API_KEY")
        import httpx

        async with httpx.AsyncClient(timeout=120) as client:
            with open(path, "rb") as audio:
                response = await client.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    data={"model": "whisper-large-v3-turbo"},
                    files={"file": (Path(path).name, audio, "audio/ogg")},
                )
            response.raise_for_status()
            return str(response.json().get("text", "")).strip()


def build_stt(config: dict[str, Any]) -> STTBackend:
    backend = config.get("backend", "none")
    if backend == "faster_whisper":
        return FasterWhisperSTT(config)
    if backend == "groq":
        return GroqSTT()
    return NullSTT()
