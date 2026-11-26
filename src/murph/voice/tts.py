"""Síntesis de voz local/gratuita con backends intercambiables."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
from pathlib import Path
from typing import Any, Protocol


class TTSBackend(Protocol):
    name: str

    async def synthesize(self, text: str, path: Path) -> Path: ...


class NullTTS:
    name = "none"

    async def synthesize(self, text: str, path: Path) -> Path:
        raise RuntimeError("TTS no configurado. Instala: uv sync --extra voice")


class EdgeTTS:
    """Voz neural de Microsoft sin API key (endpoint no documentado)."""

    name = "edge_tts"

    def __init__(self, config: dict[str, Any]) -> None:
        self.voice = config.get("voice", "es-ES-ElviraNeural")

    async def synthesize(self, text: str, path: Path) -> Path:
        import edge_tts
        import soundfile as sf

        mp3 = path.with_suffix(".mp3")
        await edge_tts.Communicate(text, self.voice).save(str(mp3))
        data, rate = await asyncio.to_thread(sf.read, str(mp3))
        await asyncio.to_thread(sf.write, str(path), data, rate, "PCM_16")
        return path


class KokoroTTS:
    """Kokoro-82M: pesos Apache, español con lang_code='e'."""

    name = "kokoro"

    def __init__(self, config: dict[str, Any]) -> None:
        self.voice = config.get("voice", "ef_heart")
        self.lang = config.get("lang_code", "e")
        self._pipeline: Any | None = None

    def _load(self) -> Any:
        if self._pipeline is None:
            from kokoro import KPipeline

            self._pipeline = KPipeline(lang_code=self.lang)
        return self._pipeline

    async def synthesize(self, text: str, path: Path) -> Path:
        import soundfile as sf

        pipeline = await asyncio.to_thread(self._load)
        chunks = []
        generator = pipeline(text, voice=self.voice)
        for _, _, audio in generator:
            chunks.append(audio)
        if not chunks:
            raise RuntimeError("Kokoro no generó audio")
        import numpy as np

        await asyncio.to_thread(
            sf.write, str(path), np.concatenate(chunks), 24000, format="WAV"
        )
        return path


class PiperTTS:
    name = "piper"

    def __init__(self, config: dict[str, Any]) -> None:
        self.model = config.get("model_path", "")
        self.executable = config.get("executable", "piper")

    async def synthesize(self, text: str, path: Path) -> Path:
        if not self.model:
            raise RuntimeError("Piper necesita tts.model_path en la configuración")
        command = [
            self.executable,
            "--model",
            self.model,
            "--output_file",
            str(path),
        ]
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await process.communicate(text.encode("utf-8"))
        if process.returncode != 0:
            raise RuntimeError(stderr.decode("utf-8", "replace"))
        return path


def build_tts(config: dict[str, Any]) -> TTSBackend:
    backend = config.get("backend", "none")
    if backend == "kokoro":
        return KokoroTTS(config)
    if backend == "edge_tts":
        return EdgeTTS(config)
    if backend == "piper":
        return PiperTTS(config)
    return NullTTS()


def play_audio(path: Path) -> None:
    for player in ("ffplay", "mpv", "paplay", "aplay"):
        executable = shutil.which(player)
        if not executable:
            continue
        args = [executable]
        if player == "ffplay":
            args += ["-nodisp", "-autoexit", "-loglevel", "quiet"]
        args.append(str(path))
        try:
            subprocess.run(args, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            continue
    print(f"[voz] Sin reproductor disponible. Audio guardado en: {path}")
