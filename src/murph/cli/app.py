"""CLI de Murph: REPL con aprobaciones y eventos del agente."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from rich.console import Console
from rich.markdown import Markdown
from rich.markup import escape
from rich.prompt import Confirm
from rich.table import Table

from murph.agent.loop import Agent, Event
from murph.agent.permissions import ApprovalRequest, Policy
from murph.agent.tools import ToolRegistry
from murph.brain.router import ModelRouter, RouterError
from murph.config import Settings, load_dotenv
from murph.memory.history import ConversationStore
from murph.voice.manager import VoiceManager

console = Console()
HELP = r"""[bold]Comandos[/bold]
 /help              esta ayuda
 /new               empieza una charla nueva
 /save \[nombre]    guarda la charla actual
 /history           lista las charlas guardadas
 /resume \[nombre]  retoma una charla (la última por defecto)
 /delete <nombre>   borra una charla guardada
 /model <alias>     cambia de alias: fast | smart | local
 /providers         proveedores disponibles
 /tools             herramientas cargadas
 /clear             borra el historial de la conversación
 /voice on|off      activa o desactiva la voz
 /listen, /l        escucha una frase, la entiende y responde en voz
 /talk, /t          conversación por voz continua (di "salir" para cortar)
 /ptt, /p           push-to-talk: ESPACIO para hablar, sin escribir
 /speak <texto>     prueba el TTS
 /transcribe <archivo>  prueba el STT
 /exit              salir (guarda la charla automáticamente)
"""


async def approver(request: ApprovalRequest) -> bool:
    console.print(f"\n[bold yellow]⚠  {request.reason}[/]")
    preview = json.dumps(request.arguments, ensure_ascii=False)
    console.print(f"   [dim]{escape(preview[:400])}[/]")
    if not sys.stdin.isatty():
        console.print("   [yellow]Sin terminal interactiva: acción rechazada.[/]")
        return False
    try:
        return Confirm.ask("   ¿Permitir?", default=False)
    except (EOFError, KeyboardInterrupt):
        return False


async def render_event(event: Event) -> None:
    kind = event.kind
    data = event.data
    if kind == "thinking":
        console.print(f"[dim]  · paso {data['step']} ({data.get('model', '?')})[/]")
    elif kind == "tool_start":
        args = json.dumps(data["arguments"], ensure_ascii=False)
        console.print(f"[cyan]  ⚙ {data['name']}[/] [dim]{escape(args[:220])}[/]")
    elif kind == "tool_result":
        result = str(data["result"]).strip()
        console.print(f"[dim]    ↳ {escape(result[:500]) or '(vacío)'}[/]")
    elif kind == "error":
        console.print(f"[bold red]{escape(str(data.get('text', '')))}[/]")


def show_startup(
    settings: Settings,
    router: ModelRouter,
    tools: ToolRegistry,
    voice: VoiceManager,
    alias: str,
    conversation: str | None,
) -> None:
    console.print("\n[bold magenta]murph[/] [dim]· agente personal v0.1[/]\n")

    table = Table(show_header=False, box=None, pad_edge=False)
    table.add_column()
    table.add_column()
    providers = settings.providers
    available = [p.name for p in providers.values() if p.available and not p.is_mock]
    first = settings.resolve_alias(alias)[0]
    table.add_row("modelo", f"[green]{first.model}[/]  (alias: {alias})")
    table.add_row("proveedores", ", ".join(available) if available else "[yellow]mock (demo)[/]")
    table.add_row("herramientas", f"{len(tools.names())}: {', '.join(tools.names()[:6])}")
    table.add_row("voz", voice.describe())
    table.add_row("charla", conversation or "[dim]nueva[/]")
    console.print(table)
    if router.using_mock:
        console.print(
            "[yellow]Sin credenciales: respuestas simuladas. Copia .env.example a .env "
            "y agrega una key gratis (Groq/Gemini/OpenRouter).[/]"
        )
    for warning in tools.warnings:
        console.print(f"[yellow]aviso:[/] {escape(warning)}")
    console.print("[dim]Escribe /help para ver los comandos.[/]\n")


async def run(config: str) -> None:
    settings = Settings.load(config)
    router = ModelRouter(settings)
    tools = ToolRegistry(settings, Policy(settings))
    await tools.setup()
    voice = VoiceManager(settings)
    agent = Agent(settings, router, tools)
    store = ConversationStore(settings.root)
    current_name: str | None = None
    alias = str(settings.agent.get("alias", "fast"))

    async def send_message(text: str, speak: bool = False) -> None:
        def on_delta(chunk: str) -> None:
            print(chunk, end="", flush=True)

        try:
            response = await agent.chat(
                text,
                approver=approver,
                on_event=render_event,
                alias=alias,
                on_delta=on_delta,
            )
            if response:
                print()
            else:
                console.print(Markdown("_(sin respuesta)_"))
            if speak and voice.enabled and response:
                await voice.speak(response)
        except (RouterError, ValueError) as exc:
            console.print(f"[bold red]{escape(str(exc))}[/]")

    try:
        show_startup(settings, router, tools, voice, alias, current_name)
        while True:
            try:
                user_input = console.input("[bold cyan]murph › [/]").strip()
            except (EOFError, KeyboardInterrupt):
                console.print("\n[dim]Hasta luego.[/]")
                break

            if not user_input:
                continue

            if user_input.startswith("/"):
                command, _, argument = user_input.partition(" ")
                command = command.lower()
                argument = argument.strip()

                if command in ("/exit", "/quit"):
                    console.print("[dim]Hasta luego.[/]")
                    break
                if command == "/help":
                    console.print(HELP)
                elif command == "/clear":
                    agent.clear()
                    console.print("[dim]Historial borrado.[/]")
                elif command == "/new":
                    agent.clear()
                    current_name = None
                    console.print("[dim]Charla nueva.[/]")
                elif command == "/save":
                    name = argument or current_name or store.suggest_name()
                    path = store.save(name, agent.messages[1:])
                    current_name = name
                    console.print(f"[green]Guardada:[/] {escape(path.name)}")
                elif command == "/history":
                    items = store.list()
                    if not items:
                        console.print("[dim]No hay charlas guardadas.[/]")
                    for item in items:
                        marker = " ◀" if item["name"] == current_name else ""
                        console.print(
                            f"  [cyan]{escape(str(item['name']))}[/]{marker} "
                            f"[dim]{escape(str(item['saved_at']))} · {item['messages']} msgs[/]\n"
                            f"    {escape(str(item['preview']))}"
                        )
                elif command == "/resume":
                    name = argument or store.latest()
                    if not name:
                        console.print("[yellow]No hay charlas guardadas.[/]")
                    else:
                        try:
                            agent.replace_history(store.load(name))
                            current_name = name
                            console.print(f"[green]Retomada:[/] {escape(name)}")
                        except (FileNotFoundError, json.JSONDecodeError) as exc:
                            console.print(f"[red]{escape(str(exc))}[/]")
                elif command == "/delete":
                    if not argument:
                        console.print("[red]Uso: /delete <nombre>[/]")
                    elif store.delete(argument):
                        if current_name == argument:
                            current_name = None
                        console.print(f"[dim]Borrada: {escape(argument)}[/]")
                    else:
                        console.print(f"[red]No existe: {escape(argument)}[/]")
                elif command == "/model":
                    if argument not in settings.aliases:
                        console.print(f"[red]Alias desconocido. Opciones: {', '.join(settings.aliases)}[/]")
                    else:
                        alias = argument
                        console.print(f"[green]Alias: {alias}[/]")
                elif command == "/providers":
                    for provider in settings.resolve_alias(alias):
                        console.print(f"  [green]✓[/] {provider.name}: {provider.model}")
                elif command == "/tools":
                    for name in tools.names():
                        console.print(f"  · {name}")
                elif command == "/voice":
                    if argument in ("on", "off"):
                        voice.enabled = argument == "on"
                    console.print(f"[green]{voice.describe()}[/]")
                elif command in ("/listen", "/l"):
                    voice.enabled = True
                    console.print("[dim]Escuchando... habla y haz una pausa.[/]")
                    try:
                        text, _ = await voice.listen()
                        if not text:
                            console.print("[yellow]No entendí nada.[/]")
                        else:
                            console.print(f"[green]Tú:[/] {escape(text)}")
                            await send_message(text, speak=True)
                    except Exception as exc:
                        console.print(f"[red]{escape(str(exc))}[/]")
                elif command in ("/ptt", "/p"):
                    from murph.voice.ptt import wait_for_key

                    voice.enabled = True
                    console.print("[dim]Push-to-talk: ESPACIO para hablar, Ctrl+C para salir.[/]")
                    try:
                        while True:
                            await wait_for_key(" ")
                            console.print("[cyan]  ● escuchando...[/]")
                            try:
                                text, _ = await voice.listen()
                            except Exception as exc:
                                console.print(f"[red]{escape(str(exc))}[/]")
                                continue
                            if not text:
                                console.print("[yellow]No capté nada.[/]")
                            else:
                                console.print(f"[green]Tú:[/] {escape(text)}")
                                await send_message(text, speak=True)
                    except (KeyboardInterrupt, EOFError, RuntimeError) as exc:
                        detail = f" {escape(str(exc))}" if str(exc) else ""
                        console.print(f"[dim]Push-to-talk cerrado.{detail}[/]")
                elif command in ("/talk", "/t"):
                    voice.enabled = True
                    console.print("[dim]Modo voz. Di 'salir' para terminar.[/]")
                    while True:
                        try:
                            text, _ = await voice.listen()
                        except Exception as exc:
                            console.print(f"[red]{escape(str(exc))}[/]")
                            break
                        if not text:
                            console.print("[dim]No capté nada, sigo escuchando...[/]")
                            continue
                        console.print(f"[green]Tú:[/] {escape(text)}")
                        normalized = text.lower().strip(" .!?¿¡,")
                        if normalized in {"salir", "terminar", "pare", "stop", "basta", "adiós"}:
                            console.print("[dim]Modo voz cerrado.[/]")
                            break
                        await send_message(text, speak=True)
                elif command == "/speak":
                    try:
                        path = await voice.speak(argument or "Probando, uno, dos.")
                        console.print(f"[dim]Audio: {path}[/]")
                    except Exception as exc:
                        console.print(f"[red]{escape(str(exc))}[/]")
                elif command == "/transcribe":
                    try:
                        console.print(await voice.transcribe(argument))
                    except Exception as exc:
                        console.print(f"[red]{escape(str(exc))}[/]")
                else:
                    console.print(f"[red]Comando desconocido: {escape(command)}[/]")
                continue

            await send_message(user_input, speak=voice.enabled and voice.auto_speak)
    finally:
        if len(agent.messages) > 1:
            name = current_name or store.suggest_name()
            try:
                path = store.save(name, agent.messages[1:])
                console.print(f"[dim]Charla guardada: {escape(path.name)}[/]")
            except OSError as exc:
                console.print(f"[yellow]No pude guardar la charla: {escape(str(exc))}[/]")
        await tools.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Murph · agente personal")
    parser.add_argument("--config", default="config/murph.yaml", help="Ruta al YAML de configuración")
    parser.add_argument("--telegram", action="store_true", help="Arranca el canal de Telegram")
    args = parser.parse_args()
    load_dotenv()
    if args.telegram:
        from murph.channels.telegram import serve

        asyncio.run(serve(args.config))
    else:
        asyncio.run(run(args.config))
