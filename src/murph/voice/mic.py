"""Captura de micrófono con arecord y detección de silencio por volumen."""

from __future__ import annotations

import asyncio
import shutil
import wave
from pathlib import Path

import numpy as np

RATE = 16_000
CHUNK_BYTES = 4_096


async def record_until_silence(
    path: Path,
    max_seconds: float = 12.0,
    silence_seconds: float = 0.7,
    threshold: int = 350,
) -> Path:
    """Graba hasta que detecta pausa tras hablar, o hasta max_seconds."""
    executable = shutil.which("arecord")
    if not executable:
        raise RuntimeError("Necesito arecord para escuchar. Instala alsa-utils (sudo apt install alsa-utils).")

    process = await asyncio.create_subprocess_exec(
        executable,
        "-t", "raw",
        "-f", "S16_LE",
        "-r", str(RATE),
        "-c", "1",
        "-q",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    if process.stdout is None:
        raise RuntimeError("No pude abrir el flujo de audio del micrófono.")

    frames = bytearray()
    voiced = False
    quiet_chunks = 0
    chunk_seconds = CHUNK_BYTES / (RATE * 2)
    needed = max(1, int(silence_seconds / chunk_seconds))

    try:
        while len(frames) / (RATE * 2) < max_seconds:
            try:
                data = await asyncio.wait_for(process.stdout.read(CHUNK_BYTES), timeout=1.0)
            except TimeoutError:
                break
            if not data:
                break
            frames.extend(data)

            samples = np.frombuffer(data, dtype="<i2")
            if samples.size:
                rms = float(np.sqrt(np.mean(samples.astype("float32") ** 2)))
            else:
                rms = 0.0

            if rms >= threshold:
                voiced = True
                quiet_chunks = 0
            elif voiced:
                quiet_chunks += 1
                if quiet_chunks >= needed:
                    break
    finally:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=2)
            except TimeoutError:
                process.kill()
                await process.wait()

    if not frames:
        raise RuntimeError("No capturé audio. Revisa que el micrófono esté conectado y no esté silenciado.")

    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(bytes(frames))
    return path
