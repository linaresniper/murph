"""Murph en Telegram: mismo cerebro, mismas herramientas, desde el celular."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from murph.agent.loop import Agent
from murph.agent.permissions import ApprovalRequest, Policy
from murph.agent.tools import ToolRegistry
from murph.brain.router import ModelRouter, RouterError
from murph.config import Settings
from murph.memory.history import ConversationStore
from murph.voice.manager import VoiceManager
from murph.voice.stt import GroqSTT

MAX_MESSAGE = 4000
logger = logging.getLogger(__name__)


class TelegramStreamer:
    """Publica el texto a medida que el modelo lo genera, editando un mismo mensaje."""

    def __init__(self, application: Application, chat_id: int) -> None:
        self.application = application
        self.chat_id = chat_id
        self.buffer = ""
        self.queue: asyncio.Queue[str | None] = asyncio.Queue()
        self.message_id: int | None = None
        self.task = asyncio.create_task(self._run())

    def __call__(self, text: str) -> None:
        self.queue.put_nowait(text)

    async def _publish(self) -> None:
        text = self.buffer[:MAX_MESSAGE] or "…"
        if self.message_id is None:
            message = await self.application.bot.send_message(chat_id=self.chat_id, text=text)
            self.message_id = message.message_id
        else:
            await self.application.bot.edit_message_text(
                text=text,
                chat_id=self.chat_id,
                message_id=self.message_id,
            )

    async def _run(self) -> None:
        last = 0.0
        while True:
            chunk = await self.queue.get()
            if chunk is None:
                break
            self.buffer += chunk
            now = asyncio.get_running_loop().time()
            if self.message_id is None or now - last >= 0.8:
                try:
                    await self._publish()
                    last = now
                except Exception as exc:  # un edit fallido no debe matar la respuesta
                    logger.debug("No pude publicar el stream: %s", exc)
                    continue
        if self.buffer:
            try:
                await self._publish()
            except Exception as exc:
                logger.debug("No pude publicar el final: %s", exc)
                return

    async def close(self) -> None:
        await self.queue.put(None)
        await self.task


async def serve(config: str) -> None:
    settings = Settings.load(config)
    channel = settings.raw.get("channels", {}).get("telegram", {})
    token = os.getenv(channel.get("token_env", "TELEGRAM_BOT_TOKEN"), "").strip()
    if not token:
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN en .env. Crea el bot con @BotFather.")

    raw_owner = os.getenv(channel.get("owner_id_env", "TELEGRAM_OWNER_ID"), "").strip()
    owner_id = int(raw_owner) if raw_owner.isdigit() else None

    router = ModelRouter(settings)
    tools = ToolRegistry(settings, Policy(settings))
    await tools.setup()
    voice = VoiceManager(settings)
    stt = GroqSTT() if channel.get("stt") == "groq" and os.getenv("GROQ_API_KEY") else voice.stt
    store = ConversationStore(settings.root)

    application = ApplicationBuilder().token(token).build()
    pending: dict[int, asyncio.Future[bool]] = {}
    sessions: dict[int, Agent] = {}

    def agent_for(chat_id: int) -> Agent:
        if chat_id not in sessions:
            agent = Agent(settings, router, tools)
            name = f"telegram-{chat_id}"
            if store.exists(name):
                agent.replace_history(store.load(name))
            sessions[chat_id] = agent
        return sessions[chat_id]

    async def allowed(update: Update) -> bool:
        message = update.effective_message
        chat = update.effective_chat
        if message is None or chat is None:
            return False
        if owner_id is not None and chat.id != owner_id:
            await message.reply_text("Lo siento, solo hablo con mi dueño.")
            return False
        return True

    async def start(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        if await allowed(update) and update.effective_message:
            await update.effective_message.reply_text(
                "Soy Murph. Escríbeme o mándame una nota de voz; "
                "si voy a hacer algo con tu PC, te pediré permiso aquí."
            )

    async def approve_factory(chat_id: int):
        async def approver(request: ApprovalRequest) -> bool:
            future = asyncio.get_running_loop().create_future()
            pending[chat_id] = future
            keyboard = InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton("Sí", callback_data="ap:yes"),
                        InlineKeyboardButton("No", callback_data="ap:no"),
                    ]
                ]
            )
            arguments = ", ".join(f"{k}={v}" for k, v in request.arguments.items())
            await application.bot.send_message(
                chat_id=chat_id,
                text=f"⚠ {request.reason}\n{arguments[:300]}",
                reply_markup=keyboard,
            )
            try:
                return await asyncio.wait_for(future, timeout=120)
            except TimeoutError:
                return False
            finally:
                pending.pop(chat_id, None)

        return approver

    async def on_callback(update: Update, _context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None:
            return
        await query.answer()
        chat_id = query.message.chat_id if query.message else 0
        future = pending.get(chat_id)
        approved = query.data == "ap:yes"
        if future is not None and not future.done():
            future.set_result(approved)
        await query.edit_message_text("Aprobado." if approved else "Rechazado.")

    async def respond(chat_id: int, text: str) -> None:
        agent = agent_for(chat_id)
        await application.bot.send_chat_action(chat_id=chat_id, action="typing")
        streamer = TelegramStreamer(application, chat_id)
        error: str | None = None
        try:
            response = await agent.chat(
                text,
                approver=await approve_factory(chat_id),
                on_delta=streamer,
            )
        except (RouterError, ValueError) as exc:
            error = str(exc)
            response = ""
        finally:
            await streamer.close()

        if error:
            await application.bot.send_message(chat_id=chat_id, text=f"Error: {error[:300]}")
        elif not streamer.buffer:
            await application.bot.send_message(chat_id=chat_id, text=response or "(sin respuesta)")

        store.save(f"telegram-{chat_id}", agent.messages[1:])

    async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await allowed(update) or update.effective_chat is None:
            return
        text = update.effective_message.text if update.effective_message else ""
        if text:
            await respond(update.effective_chat.id, text)

    async def handle_voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await allowed(update) or update.effective_message is None:
            return
        voice_note = update.effective_message.voice
        if voice_note is None:
            return
        path = Path("data/voice/telegram_note.ogg")
        path.parent.mkdir(parents=True, exist_ok=True)
        file = await context.bot.get_file(voice_note.file_id)
        await file.download_to_drive(str(path))
        text = await stt.transcribe(path)
        if not text:
            await update.effective_message.reply_text("No te entendí, ¿repites?")
            return
        await update.effective_message.reply_text(f"Tú: {text}")
        if update.effective_chat:
            await respond(update.effective_chat.id, text)

    application.add_handler(CommandHandler(["start", "help"], start))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.VOICE, handle_voice))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    print("Telegram conectado. Ctrl+C para detener.")
    try:
        await application.run_polling(allowed_updates=Update.ALL_TYPES)
    finally:
        await tools.close()
