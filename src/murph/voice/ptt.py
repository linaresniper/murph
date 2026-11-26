"""Push-to-talk: espera una tecla sin necesidad de pulsar Enter."""

from __future__ import annotations

import asyncio
import os
import select
import sys
import termios
import tty


async def wait_for_key(key: str = " ") -> None:
    """Espera a que se presione una tecla en la terminal (por defecto, Espacio)."""
    fd = sys.stdin.fileno()
    if not os.isatty(fd):
        raise RuntimeError("Push-to-talk necesita una terminal interactiva.")
    old_settings = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        while True:
            ready, _, _ = await asyncio.to_thread(select.select, [fd], [], [], 0.2)
            if not ready:
                continue
            data = os.read(fd, 1)
            if not data:
                raise EOFError("Se cerró la terminal.")
            if data.decode(errors="ignore").lower() == key.lower():
                return
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
