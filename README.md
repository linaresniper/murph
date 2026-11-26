# murph

Agente personal que vive en la terminal: cerebro multi-proveedor, herramientas nativas + MCP,
personalidad propia, conversación con streaming, voz gratuita y canal de Telegram.

## Arranque rápido

```bash
uv sync --extra dev --extra voice --extra telegram   # Python 3.12 (ver .python-version)
cp .env.example .env         # opcional: sin keys corre en modo demo
uv run murph                 # conversar en la terminal
uv run murph --telegram      # conversar desde el celular
```

Sin credenciales verás `[mock]`: el bucle, los permisos y las herramientas funcionan, pero las
respuestas son simuladas. Para que hable un modelo real, llena **una** de estas variables en `.env`:

| Proveedor | Variable | Comentario |
|---|---|---|
| Groq | `GROQ_API_KEY` | Rápido, tier gratuito generoso. Recomendado para `fast`. |
| Gemini | `GEMINI_API_KEY` | Google AI Studio, tier gratuito. |
| OpenRouter | `OPENROUTER_API_KEY` | Modelos terminados en `:free`. |
| Ollama | `OLLAMA_BASE_URL` | Local, sin internet. `curl -fsSL https://ollama.com/install.sh \| sh` y `ollama pull qwen2.5-coder:7b`. |

Los alias se eligen con `/model fast|smart|local` y se definen en `config/murph.yaml`. Si un
proveedor falla, el router prueba el siguiente de la lista automáticamente.

> Los catálogos de modelos cambian rápido. Si ves `model_not_found` o `404`, consulta los IDs
> vigentes y actualiza `models.providers.*.model`:
>
> ```bash
> # Groq
> curl -s https://api.groq.com/openai/v1/models -H "Authorization: Bearer $GROQ_API_KEY"
> # Gemini
> curl -s "https://generativelanguage.googleapis.com/v1beta/models?key=$GEMINI_API_KEY"
> # OpenRouter (modelos :free)
> curl -s https://openrouter.ai/api/v1/models
> ```

## Conversar en la terminal

Las respuestas llegan en **streaming**: se ven mientras el modelo las escribe. La charla se guarda
sola al salir y puedes retomarla después.

```
/help                  esta ayuda
/new                   charla nueva
/save [nombre]         guarda la charla actual
/history               lista las charlas guardadas
/resume [nombre]       retoma una charla (la última por defecto)
/delete <nombre>       borra una charla guardada
/model <alias>         fast | smart | local
/providers             proveedores disponibles
/tools                 herramientas cargadas
/clear                 borra el historial de esta sesión
/voice on|off          activa o desactiva la voz
/listen                escucha una frase, la entiende y responde en voz
/talk                  conversación por voz continua (di "salir" para cortar)
/speak <texto>         prueba el TTS
/transcribe <archivo>  prueba el STT
/exit                  salir (guarda la charla automáticamente)
```

## Permisos

- `auto`: lectura y listado de directorios, herramientas MCP marcadas como `auto`.
- `ask`: escribir archivos, ejecutar comandos y cualquier herramienta no clasificada. Se aprueba
  con `y` en la terminal.
- `deny`: comandos destructivos de la lista negra (`rm -rf`, `mkfs`, `dd if=`, ...).

Todo lo que hace el agente se muestra en pantalla. No hay ejecución silenciosa de herramientas
que pidan aprobación. En Telegram la aprobación llega como botones **Sí / No**.

## Voz (gratis)

```bash
uv sync --extra voice       # edge-tts + faster-whisper
uv run murph
> /voice on
> /speak Hola Rodri, listo para trabajar.
> /transcribe grabacion.ogg
```

- **TTS por defecto:** `edge-tts` (voz `es-ES-ElviraNeural`), sin API key.
- **STT por defecto:** `faster-whisper` local (`small`, `int8`). Alternativa: `groq` (gratis,
  requiere `GROQ_API_KEY`).
- **Kokoro-82M (Apache, español `lang_code: e`):** instalar con
  `uv sync --extra kokoro` y cambiar `voice.tts.backend` a `kokoro` en la config. En Linux
  necesita `espeak-ng` (`sudo apt install espeak-ng`).
- Para reproducir audio hace falta `ffplay`, `mpv`, `paplay` o `aplay`; si no hay ninguno, se
  guarda el archivo en `data/voice/`. En Linux con ALSA, `arecord` graba y `aplay` reproduce.
- El MP3 de edge-tts se convierte a WAV con `soundfile` para que `aplay` pueda sonar.

### Conversar hablando

```bash
uv sync --extra voice
uv run murph
> /l             # atajo de /listen: hablas, haces una pausa y Murph responde
> /t             # atajo de /talk: manos libres hasta que digas "salir"
> /p             # push-to-talk: presiona ESPACIO para hablar, sin escribir
```

La captura usa `arecord` en crudo y corta cuando detecta silencio tras tu voz (o a los 12 s).
No necesita PortAudio ni permisos de root. Para responder más rápido, el alias `fast` usa
`gpt-oss-20b` de Groq (~0.6–1 s hasta el primer token); `/model smart` cambia a qwen 27B.

## Telegram

1. Habla con BotFather en Telegram, crea el bot y copia el token.
2. Pega el token en `.env` como TELEGRAM_BOT_TOKEN.
3. Opcional: saca tu chat ID con userinfobot y ponlo en TELEGRAM_OWNER_ID para que nadie mas pueda hablar con Murph.
4. Arranca con `uv run murph --telegram`.

Funciones: mensajes de texto, notas de voz transcritas con Groq Whisper (o faster-whisper local),
respuestas editadas en vivo mientras se generan, y botones de aprobacion cuando Murph quiera
escribir archivos o ejecutar comandos. Cada chat tiene su propia charla guardada.

## Estructura

```
config/murph.yaml       proveedores, alias, permisos, voz
config/persona.md       personalidad de Murph
src/murph/
  config.py             carga de YAML + .env
  brain/router.py       LiteLLM + fallbacks + mock
  brain/persona.py      system prompt
  agent/loop.py         bucle razonar -> herramienta -> responder
  agent/tools.py        herramientas nativas + clientes MCP
  agent/permissions.py  auto / ask / deny
  memory/history.py     charlas guardadas en data/conversations/
  voice/                STT, TTS y captura de microfono
  channels/telegram.py  bot de Telegram con notas de voz
  cli/app.py            REPL con streaming, eventos y aprobaciones
```

## Pruebas

```bash
uv run --extra dev pytest -q
uv run ruff check src tests
```

## Roadmap

1. ✅ Núcleo + terminal + voz
2. ✅ Conversación fluida: streaming, charlas guardadas, voz y Telegram
3. Navegador con Playwright MCP y control de PC
4. Mem0 + recordatorios (scheduler)
5. Servidor 24/7 con Tailscale (cerebro en servidor, manos en la PC)
6. WhatsApp e integraciones varias
