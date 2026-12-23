# Estrela (claude-panel)

**Estrela** es el nombre visible de la app (Linux y macOS); los identificadores internos siguen siendo `claude-panel` (paquete `claude_panel`, `BUNDLE_ID`
`io.github.claudepanel`, `EXECUTABLE`, `config.APP_ID`, carpetas de datos, pid, log, llavero, `claude-panel.desktop`, `resourceClass` y
los assets del `.dmg`). El repo de GitHub es `iPapiDiego/estrela` (antes `iPapiDiego/claude-panel`, que redirige: no crees otro con ese nombre). «Claude Panel» solo queda como `LEGACY_APP_NAME` (`system/bundle.py`) para la transición, el nombre del certificado de firma
y las notas de versiones (las ya publicadas y las que cuentan el cambio de nombre). Si «Claude» nombra la IA o el proveedor, se queda.

Ventana de chat con Claude para Linux (Fedora, Debian/Ubuntu, Arch y openSUSE; KDE Plasma, GNOME, Hyprland u otro) y la
barra de menús de macOS.
Python 3.12+, PySide6 (Qt 6) y Claude Agent SDK. Documentación en `docs/`. Mejoras pendientes en `ROADMAP.md`.

> **ANTES DE CUALQUIER OTRA COSA: usa el grafo de código (codebase-memory-mcp).**
> Tu primera acción en cada sesión (y tras compactar) es `list_projects` + `index_status`.
> Para entender o buscar código: `search_graph`, `search_code`, `get_code_snippet`, no grep, sed ni cat.
> Antes de editar un símbolo: `trace_path(direction="both")`. Antes de commitear: `detect_changes()`.
> No es opcional: los hooks de `.claude/hooks/` lo recuerdan al iniciar y **bloquean `git commit`**
> hasta que llames a `detect_changes()`. Detalle en «Grafo de código», más abajo.

## Comandos

```bash
venv/bin/ruff check src tests scripts  # lint
venv/bin/ruff format src tests scripts # formato
venv/bin/pytest -q                     # pruebas rápidas (sin interfaz, offscreen)
venv/bin/pytest -q -m ""               # todas, también las lentas (instaladores, hooks, self-test); es lo que corre CI
                                       # las del Codex real (tests/test_codex_real.py) se saltan si no hay Codex 0.177.4 o más nuevo (las de memoria, 0.179.0)
venv/bin/pytest -q -m "" -n auto       # lo mismo repartido entre los núcleos (pytest-xdist), mucho más rápido
CLAUDE_PANEL_SLOW_TESTS=1 venv/bin/pytest -q -m ui -n auto   # las de interfaz como en una máquina lenta (el CI de macOS)
scripts/ci-local.sh                    # como CI aquí: venv temporal (Python 3.13 + PySide6 de PyPI), pytest -m "" -n auto con el DejaVu de tests/fonts y las de interfaz otra vez en modo lento; se corre antes de pedir un commit que toque la UI
scripts/build-dmg.sh                   # solo macOS (arm64): dist/claude-panel-X.Y.Z-arm64.dmg y .sha256
scripts/make-signing-cert.sh           # solo macOS, una vez: certificado de firma para que los permisos sobrevivan a las actualizaciones

# Linux
scripts/install.sh                     # instalar o actualizar (detecta el sistema)
scripts/toggle.sh                      # abrir / ocultar la app instalada
kill "$(cat "$XDG_RUNTIME_DIR/claude-panel.pid")"; scripts/toggle.sh   # reiniciar tras un cambio
cat "$XDG_RUNTIME_DIR/claude-panel.log"            # salida y errores de la app
```

Venv: `uv venv --system-site-packages venv`, luego `uv pip install -e . ruff pytest pytest-timeout pytest-xdist`.
En Fedora, PySide6 viene del sistema (`python3-pyside6`); en el resto, de PyPI dentro del venv
(`uv pip install pyside6`).

**Pruebas y tiempo:** ninguna prueba puede depender de lo rápida que sea la máquina. Si comprueba que un temporizador corto
**aún no** ha disparado, que controle ella cuándo corre (`timer.setInterval(60_000)` y `timer.start(0)`); para esperar, `wait_for`
o `settle` de `tests/conftest.py` (dan al menos `MIN_PASSES` pasadas de eventos aunque el plazo haya vencido).
`CLAUDE_PANEL_SLOW_TESTS=1` mete una pausa en cada pasada de eventos y enseña aquí lo que fallaría en el CI.

En macOS:

```bash
scripts/install.sh                     # crea el venv (PySide6 de pip) y el .app; repetirlo actualiza
uv pip install --python venv/bin/python ruff pytest pytest-timeout pytest-xdist
pkill -f 'Estrela.app/Contents/MacOS/python'; sleep 1; open ~/Applications/"Estrela.app"   # reiniciar
cat ~/Library/Logs/claude-panel.log    # solo si la abrió el arranque automático; si no, ciérrala
venv/bin/python -m claude_panel        # y lánzala desde la terminal para ver los errores
"build/dist/Estrela.app/Contents/MacOS/claude-panel" --self-test   # probar la app empaquetada (tras build-dmg.sh)
```

La app de macOS también se reparte como `.dmg` sin firma de Apple y se actualiza sola: sacar una versión
(`git tag vX.Y.Z`) está en `docs/publicar-version.md`; cómo funciona, en `docs/arquitectura.md` («App empaquetada»).

## Grafo de código (codebase-memory) — obligatorio

Este repo está indexado con **codebase-memory-mcp**. Úsalo primero para todo lo estructural;
grep y leer archivos enteros quedan como respaldo.

- **Al empezar** (o tras compactar): `list_projects` y elige el proyecto cuyo `root_path` es
  este repo; luego `index_status`. Si no está indexado o está desactualizado, reindexa.
- **Buscar:** `search_graph(name_pattern=...)` para clases, funciones y métodos;
  `search_code` para texto. Lee solo lo necesario con `get_code_snippet`, no el archivo entero.
- **Antes de modificar algo:** `trace_path(direction="both")` sobre lo que vas a tocar para ver
  quién lo llama y qué llama. Si cambias una firma, una señal o un método público, revisa todos
  los que llegan a él.
- **Arquitectura y calidad:** `get_architecture` para la vista general; código muerto con
  `search_graph(max_degree=0, exclude_entry_points=true)`.
- **Antes de commitear:** `detect_changes()` para ver qué símbolos afecta el diff y comprobar
  que las pruebas cubren esa zona.
- **Cobertura:** cuando tengas los archivos candidatos, llama una vez a `check_index_coverage`.
  Si reporta huecos (parcial, excluido, desactualizado), lee esas zonas con Read o Grep antes
  de fiarte del grafo. No afirmes "no se usa en ningún lado" solo con el grafo.
- **Reindexar siempre tras cambios:** los hooks de `.claude/settings.json` reindexan al iniciar la
  sesión, tras cada Edit/Write y tras cada Bash que cambie archivos (`.claude/hooks/reindex-if-changed.sh`).
  Si los hooks no están activos (p. ej. `disableAllHooks`), reindexa a mano tras cada cambio:
  `codebase-memory-mcp cli --quiet index_repository --repo-path "$PWD" </dev/null`
- **Commit bloqueado sin `detect_changes()`:** `.claude/hooks/guard-commit.sh` deniega `git commit`
  si no has llamado a `detect_changes()` después del último cambio en el árbol de trabajo.
- Si las herramientas MCP no están conectadas en la sesión, usa el mismo comando `cli` con
  la herramienta que necesites (`codebase-memory-mcp cli <tool> --help`).

## Arquitectura (resumen)

El detalle (cómo funciona cada pieza, por qué y las medidas) está en [`docs/arquitectura.md`](docs/arquitectura.md) y la lista de
módulos y widgets en [`docs/componentes.md`](docs/componentes.md): **lee la sección que toques antes de cambiarla.** Aquí
queda lo que no se puede romper.

- `src/claude_panel/core/`: lógica. **Nunca importa QtWidgets.** Con el SDK solo hablan `bridge.py` (la sesión),
  `tools_server.py` (el servidor MCP «panel», las herramientas `mcp__panel__*`), `history.py` (transcripciones) y
  `memory_review.py` (el repaso de memoria; `memory.py` guarda los datos sin SDK). Los chats de GPT no pasan por el SDK:
  los repasa `codex_review.py`, y lo común a los dos repasos está en `memory_prompt.py`.
- **Proveedores** (`core/providers.py`, sin Qt ni SDK): Claude (suscripción o API key), DeepSeek, Kimi, GLM y MiniMax, con el
  mismo SDK y la misma CLI; solo cambian el entorno de la CLI y el `apiKeyHelper` (`keyhelper.py`). Las keys, en «Reglas».
  Las listas de modelos de ahí son el respaldo: la que se ofrece la arma `core/model_catalog.py` (sin Qt ni SDK) con lo que
  dicen la CLI de Claude, `model/list` de Codex o el listado de DeepSeek, Kimi y MiniMax (caché en `~/.cache/claude-panel/models.json`,
  sin keys). Lo que llega de fuera se valida ahí; una lista mala o vacía no quita modelos, no cambia la elección ni escribe
  preferencias, y `small_model`, `probe_model` y `compact_window` no cambian solos.
  Con un proveedor que no sea la suscripción de Claude no se consulta nada de claude.ai ni se muestra dinero. Las señales de uso
  llevan la generación del chat: la ventana descarta las que llegan tarde.
- **Dos motores** (`Provider.engine`): `claude` (`ClaudeBridge`) y `codex` (GPT: `core/codex_bridge.py` sobre `codex app-server`,
  que instala el usuario; `codex_client.py`, `codex_config.py`, `system/codex_cli.py`), con las mismas señales y métodos públicos.
  Al cambiar de motor la ventana retira el puente anterior (`retire`) e ignora sus señales en cola. `gpt` usa la sesión
  de ChatGPT en `system/codex_auth.py`; `gpt-api` usa el keyhelper. Lo que falta en GPT está en `ROADMAP.md`.
- `src/claude_panel/ui/`: widgets. Habla con Claude solo por las señales de `ClaudeBridge` (con GPT, las mismas de `CodexBridge`). `components/` son piezas,
  `views/` pantallas y `window.py` solo conecta.
- `src/claude_panel/theme/`: colores, iconos, QSS y el orbe. **No escribas colores sueltos en los widgets.** El acento es el
  violeta de Estrela, constante y el mismo con todos los proveedores; el texto sobre un botón usa `on_accent()`. La cabecera
  y la bandeja llevan el orbe, nunca el logo de un proveedor. El icono de la barra o de la bandeja es un fotograma quieto.
- **Animaciones:** todas van por el reloj común (`ui/components/animation_clock.py`), con tope por suscriptor (`max_hz`,
  aprobado por Diego el 2026-12-11). **No pongas `QTimer`, `QPropertyAnimation` ni `QVariantAnimation` para animar**
  (`tests/test_animation_clock.py`). Con la ventana oculta, 0 timers; con el agente trabajando nunca hay pausa por
  inactividad (si cambias qué cuenta como uso, `tests/test_idle_pause.py`). Mientras el usuario estira la ventana, la app no
  la redimensiona sola. **No pongas un `QGraphicsEffect` sobre la tarjeta.**
- `src/claude_panel/system/`: la capa de plataforma (`config.PLATFORM`: `linux` o `macos`); `desktop_actions.py` ejecuta las
  acciones en otras apps. **En Wayland la app no sabe si está minimizada** (`tests/test_linux_close.py`). La casilla «Abrir
  al iniciar sesión» lee `login_item.is_enabled()`, nunca las preferencias, y solo la activa el usuario (o `first_run` en
  macOS empaquetada); `login_item` importa `config` solo dentro de las funciones.
- Empaquetada (`config.FROZEN`): nunca asumas que `config.ROOT` es el repo ni que hay `.git`; lo que solo existe empaquetado
  cuelga de `if config.APP_BUNDLE`. La versión sale solo de `pyproject.toml`.
- `scripts/`: instaladores (`dispatch.sh` en bash 3.2), `.dmg`, `toggle.sh` (solo Linux) y `linux_desktop.py` (GNOME y
  Hyprland). `gnome-extension/`: la extensión de GNOME.

## Reglas

- **Linux y macOS, siempre los dos:** todo cambio tiene que funcionar en Linux (las familias Fedora, Debian/Ubuntu, Arch y
  openSUSE, con KDE, GNOME, Hyprland y otros escritorios) y en macOS, y probarse en los dos sistemas con la app real. Las pruebas y el CI no bastan: simulan la plataforma y no ven ni el aspecto ni lo
  que hace KWin o AppKit. Si desde aquí no se puede probar en uno, dilo claramente, explica qué hay que mirar allí y no des el
  cambio por terminado hasta que esté probado.
- **Escritorios de Linux** (detalle en `docs/arquitectura.md`, «Linux: distros y escritorios»):
  - El escritorio se detecta en **un solo sitio**, `system/desktop.py`: nadie más de la app mira `XDG_CURRENT_DESKTOP`
    (`dispatch.sh` y `toggle.sh` llevan la misma tabla en bash).
  - **KDE no cambia:** mismos scripts, hilos y plazos.
  - **A Hyprland solo llegan direcciones validadas (`^0x[0-9a-f]+$`), enteros y plantillas fijas**, nunca títulos, clases
    ni nombres (un `dispatch` puede ejecutar Lua).
  - **La extensión de GNOME** solo atiende al dueño de `io.github.claudepanel` y no expone captura, teclado ni ejecución.
  - `core/` no importa `system/window_backend.py` al cargar (trae widgets): solo dentro de la función.
  - **El instalador nunca ejecuta `sudo` ni un gestor de paquetes:** imprime la orden.
- **El rendimiento es prioridad:** ningún cambio puede empeorar la RAM, la CPU ni la GPU, en reposo, trabajando u oculta.
  Antes de elegir una solución, piensa en su coste; si toca pintado, animación, maquetado, timers, hilos, procesos o algo que
  crezca con el chat, mide antes y después (también con un chat largo) y da los números. Si algo cuesta más, dilo antes de
  aplicarlo y decide Diego.
- **Permisos:** el modo lo elige el usuario en el botón del candado (`config.PERMISSION_MODES`).
  La app arranca en `default` (pregunta todo), salvo que haya un Bypass recordado: Bypass solo se
  recuerda si el usuario lo acepta en la advertencia (`ui/components/bypass_dialog.py`) con «Recordarlo
  al abrir la app», y solo se restaura si las preferencias tienen `permission_mode` y `bypass_accepted`
  (`core/prefs.py:startup_mode`). El resto de modos se recuerdan sin más.
  En `default`, toda herramienta pasa por `ClaudeBridge._ask_permission`: nunca respondas
  permisos solo ni metas herramientas en `allowed_tools`.
  El CLI aprueba solo algunos comandos sin llamar a `can_use_tool`: el hook `PreToolUse`
  `ClaudeBridge._send_to_app` manda **todos** los comandos (`Bash` y `Monitor`) a `_ask_permission`,
  salvo en Auto y Bypass. No lo quites. `git` pregunta siempre.
  Excepción: comandos de solo lectura (`core/readonly.py`, desactivable en Ajustes). Ante la
  duda, `is_read_only` debe devolver False: añade un caso a `tests/test_readonly.py`.
  Las herramientas propias (`mcp__panel__*`) también pasan por `_ask_permission`: `active_context`
  (solo texto) cuenta como solo lectura y sigue ese mismo ajuste; `consultar_memoria` (lo que el panel recuerda del
  usuario, `core/tools.py:MEMORY_TOOLS`) también: solo lectura, sin tarjeta con `auto_read_only`, y con memoria apagada
  responde «memoria apagada»; con GPT es una herramienta dinámica del hilo (la única del panel que tiene; solo con Codex `REVIEW_MIN_VERSION` o más nuevo), Codex no pide
  aprobación y el puente la pasa entera por `core/permissions.py:decide` (`CodexBridge._consult_memory`); cualquier otra
  herramienta dinámica se deniega; `look_at_screen` (captura) solo se
  aprueba sin tarjeta con el modo acompañar encendido (el ojo, `ClaudeBridge.companion`).
  Las **acciones** (`type_text`, `press_keys` y `whatsapp_send`, `core/tools.py:ACTION_TOOLS`, que actúan en otras apps con
  `system/desktop_actions.py`) siempre muestran su tarjeta en Preguntar, con la frase de lo que van a hacer (`describe_tool`).
  Pasan solas solo en Auto y Bypass (lo decide `_ask_permission`); ni el ojo ni `auto_read_only` las aprueban. No las metas
  en `allowed_tools` ni les busques otro camino que salte `_ask_permission`.
  `crear_skill` (`core/tools.py:SKILL_TOOLS`: escribe un `SKILL.md` propio del usuario, nunca scripts) **siempre pregunta**,
  también en Auto y Bypass. No está en `ACTION_TOOLS`: su handler pide la tarjeta con `ClaudeBridge.confirm` (en Bypass la
  CLI no llama a `can_use_tool`) y `_ask_permission` la deja pasar para no duplicarla. No la metas en `allowed_tools`
  ni en `ACTION_TOOLS`.
  **Ajustes de la sesión:** la CLI carga `SESSION_DIR/.claude/` (ajustes con hooks, agentes, comandos) y `SESSION_DIR/.mcp.json`
  (servidores MCP) y ejecutan comandos propios sin pasar por `_ask_permission`. El hook `PreToolUse`
  `ClaudeBridge._protect_session` (matcher `Write|Edit|MultiEdit|NotebookEdit`, segundo de `_options`) **deniega** en todos los modos
  cualquier escritura ahí (salvo `.claude/skills/`, donde un archivo con enlaces duros cuenta como protegido; una ruta ilegible, como un NUL, se deniega; sigue enlaces, ignora mayúsculas y cuenta las rutas relativas desde la sesión y
  desde el `cwd` de la CLI: `core/workspace.py:is_protected_session_path`). Igual con `config.CLAUDE_HOME` entera (ajustes, chats
  y login; por eso el plan del modo Plan va a `SESSION/plans/` con `plansDirectory`). Deniega y no pregunta porque en Bypass la CLI no
  consulta `can_use_tool` (lo dice el SDK) y en Auto y «Aceptar ediciones» aprueba las ediciones sola. No lo quites ni lo cambies por «ask».
  **GPT (motor Codex):** `thread/start` y `resume` mandan `approvalPolicy` «untrusted» **siempre, también en Bypass**, y el puente
  contesta cada petición (`CodexBridge._on_request`): parches a rutas protegidas denegados en todos los modos (las de la sesión
  y además `CODEX_HOME`, `config.CLAUDE_HOME` y cualquier `.codex`), después el modo y las reglas comunes de `core/permissions.py:decide`. Si Codex no
  queda en «untrusted», no arranca. **Nunca** `acceptForSession` ni `acceptWithExecpolicyAmendment`; lo que no conoce, se deniega.
  No ablandes `codex_config.config_toml` (cada ajuste tapa algo que Codex haría sin preguntar: `docs/arquitectura.md`, «Motor
  Codex»). `CODEX_HOME` es el de la app (`config.CODEX_HOME`), nunca `~/.codex`, sin `rules/`.
  **Excepción decidida por Diego (2026-12-14):** la búsqueda web de GPT corre en los servidores de OpenAI y no pasa por la tarjeta;
  y el sandbox de Codex es `danger-full-access` (la barrera es la tarjeta).
  **Las tarjetas muestran todo:** `describe_tool` (la tarjeta y `crear_skill`) enseña el texto completo de `type_text`, `press_keys`,
  `whatsapp_send` (con el teléfono normalizado) y de la skill, dentro de un `QScrollArea` con altura máxima; solo `summarize_tool` (la
  línea del chat) recorta. No vuelvas a recortar lo que el usuario aprueba.
  **Conexiones:** `_connect_alone`, `_reconnect` y `_suspend` corren de uno en uno (`ClaudeBridge._connections`); un cliente que
  termina de conectar para un chat o proveedor que ya se dejó se desconecta. **Detener** no abandona el flujo: `_turn` (`_read_turn`) lee y descarta
  lo que queda hasta el `ResultMessage` y emite `finished("")` una vez, también si Detener llegó mientras se enviaba el mensaje. Esa
  espera tiene límite (`STOP_DRAIN_S`, 10 s; de inmediato si `interrupt()` falla): al vencer desconecta la CLI, deja `_client = None` (el
  siguiente turno reconecta) y termina el turno.
  **Memoria:** todo repaso, del motor que sea, obedece al `MemoryStore` de la app: `enabled` (el interruptor, lo pone la
  ventana), `claim`/`release` (un chat no se repasa dos veces a la vez) y `apply_review` (comprueba y guarda bajo el candado:
  apagada o tras «Borrar todo» no guarda nada). No guardes lo de un repaso por otro camino. El repaso de GPT (`core/codex_review.py`) usa un Codex propio con un hilo aislado y sin herramientas
  (comprobado en 0.179.0: no bajes `REVIEW_MIN_VERSION` sin repetirlo), rechaza sin tarjeta cualquier petición y se aborta ante
  cualquier item que no sea charla; con ChatGPT confirma el titular antes de leer y **no renueva el token**; no escribe
  `config.toml`. El repaso (`core/memory_review.py` o `codex_review.py`) no lee lo que el usuario no escribió (el resumen de compactación ni los mensajes
  pegados de más de `MAX_MESSAGE_CHARS`); un hecho solo es `explicit` (fijado en el perfil) si el usuario pidió recordarlo
  («recuerda que…»), y `MemoryStore.apply` descarta lo que parece una orden o nombra herramientas, permisos o comandos
  (`core/memory.py:looks_like_instruction`). El perfil va en el prompt de sistema de todos los chats: no lo ablandes.
  `tests/test_bridge_permissions.py` (motor `claude`) y `tests/test_codex_permissions.py` (motor `codex`) protegen esto: los dos
  deben seguir pasando. `tests/test_docs.py` comprueba que esta sección
  nombra cada herramienta `mcp__panel__*` (las de ver y las de actuar) y que la arquitectura nombra cada módulo que usa el SDK:
  si añades una herramienta o un módulo con el SDK, actualiza este archivo.
- **Proveedores y keys:** un solo proveedor activo a la vez. Cambiar de proveedor (`ClaudeBridge.set_provider`) para la CLI del
  anterior y abre un chat **nuevo**; el historial de un chat solo se retoma con su proveedor. **Nunca** llama a `claude auth logout`
  (`system/claude_auth.py`) ni borra una key al cambiar. Las keys viven **solo en el llavero del sistema** (`system/secrets.py`):
  nunca en `prefs.json`, en un log, en `os.environ` ni en un mensaje de error; sin llavero no se guardan y se dice.
  **La key NUNCA va en el entorno de la CLI** (ni `ANTHROPIC_AUTH_TOKEN` ni `ANTHROPIC_API_KEY`): el `Bash` de Claude hereda ese
  entorno, `printenv` la mostraría, iría al modelo y quedaría en la transcripción. Llega por el `apiKeyHelper` de la CLI
  (`ClaudeAgentOptions.settings = {"apiKeyHelper": "<python> -P -E -m claude_panel.keyhelper <id>"}`; en la app empaquetada,
  `<app> --key-helper <id>`): un comando nuestro que lee la key del llavero y la imprime, con solo el id del proveedor como
  argumento. La CLI manda lo que imprime como `X-Api-Key` y como `Authorization: Bearer`, también con una URL base de un tercero, y
  el helper gana al login de Claude (comprobado con la CLI 2.1.341 contra un servidor local). El helper no hace logs, no importa Qt y
  se ejecuta con `-P -E` (la carpeta de la sesión, donde Claude puede escribir, no entra en `sys.path`, ni el `PYTHONPATH` del shell). El proceso de la app **no
  la persiste**: la leen un instante el puente al comprobar que está (`_require_key`), el repaso al comprobar la del chat
  (`_key_state`), el hilo que pide la lista de modelos (`model_catalog.refresh`: solo a la URL fija de su proveedor, sin
  redirecciones) y el flujo al probarla o guardarla (`ui/provider_flow.py`); el helper la lee al arrancar la CLI. Nunca va a un archivo,
  a `os.environ`, a una preferencia ni a una opción de la CLI. Todo acceso al llavero va **fuera del hilo de la UI** (un KWallet bloqueado no congela la app).
  `providers.scrub` quita de lo que muestra el puente cualquier cosa con forma de key. El SDK mezcla `{**os.environ, **options.env}`
  y la CLI lee una variable vacía como ausente, así que `provider_env` pone todas las variables del proveedor a `""` aunque el shell
  del usuario las exporte; con Claude por suscripción tampoco hay helper y la CLI sigue con el login. Un proveedor con key y sin key
  no arranca (`ClaudeBridge._require_key`, `ProviderError`): sin credencial la CLI usaría el login de Claude y lo mandaría a ese
  servidor. El repaso de memoria usa el proveedor **del chat** y su helper; si su key ya no está, se descarta. `_ask_permission` y el
  hook `_send_to_app` no distinguen proveedor: Preguntar, Bypass y `crear_skill` se comportan igual con todos los del motor `claude`
  (`tests/test_bridge_permissions.py` corre con cada uno de ellos; las de GPT, en `tests/test_codex_permissions.py`). Auto solo existe donde `Provider.auto_mode` es True (por ahora Claude;
  el puente lo rechaza en `set_permission_mode`). **GPT por API:** la key tampoco va en el entorno de Codex
  (`codex_config.codex_env` quita las de OpenAI y todo lo acabado en `_KEY`, `_TOKEN` o `_SECRET`; el shell del agente lo hereda):
  llega por `auth.command` = el mismo keyhelper, y Codex no la guarda (`ephemeral`). Nunca uses `account/login/start` con la key
  ni `OPENAI_API_KEY`. Un modelo sin imágenes (`capabilities(...).images`) apaga adjuntar, pegar,
  capturar y el ojo, y `look_at_screen` responde «Este modelo no ve imágenes» sin capturar (su permiso no cambia).
  **GPT con ChatGPT** usa `account/read` y el ingreso oficial de `codex app-server` con `cli_auth_credentials_store = "keyring"`.
  Solo un clic del usuario abre el ingreso o autoriza `account/logout`. La URL y los errores crudos de cuenta quedan fuera de
  los avisos y logs. Sin una sesión confirmada el puente bloquea el turno y la ventana conserva el borrador. Las señales de
  cuenta y límites llevan una generación de cliente. Los límites de Codex llegan por RPC en el mismo proceso. Los de Claude
  llegan con las respuestas: la app no lee la caché de la statusline (`~/.cache/claude-uso.json`), que puede ser de otra cuenta.
- **Root:** solo con la ventana de contraseña del sistema: `pkexec` en Linux y
  `osascript … with administrator privileges` en macOS. Nunca `sudo`, nunca guardar ni pedir
  contraseñas en la app. Lo que deja instalado como root (el servicio `claude-panel-ydotoold` del botón «Activar»
  en Linux) el desinstalador no lo quita: explica el comando con `pkexec`.
- **Estrela separada de Claude Code** (Diego, 2026-12-23): los chats, la memoria y las skills de Estrela **no se comparten
  con Claude Code en ninguna dirección**. Toda CLI del motor `claude` (el chat y el repaso) se arranca con
  `providers.cli_settings` como `settings`, nunca con `helper_settings` a secas: sin las skills de fábrica y sin la memoria
  automática, con `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` en el `env` en línea (el `0` del shell o del `settings.json` de la
  sesión gana al ajuste). `setting_sources` sigue sin `user`. `tests/test_isolation.py` lo protege.
  Chats, ajustes e inicio de sesión del motor `claude` viven en `config.CLAUDE_HOME` (`CLAUDE_CONFIG_DIR`):
  `core/claude_home.py:prepare()` la fija en `os.environ`, pisando la del shell, y copia los chats anteriores; la llama
  `app.main` antes de la ventana y de usar el SDK, nunca un import. Los originales de `~/.claude` no se borran, mueven ni
  cambian. Nunca `add_dirs` (carga el `.claude/` de la carpeta personal): el acceso va en `permissions.additionalDirectories`
  de `cli_settings`, sin reglas en `allow`. `claudeMdExcludes` deja fuera los `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`
  y rules de todas las carpetas por encima de la sesión y del repaso (un paréntesis o corchete de la ruta va como `?`). La app
  nunca abre ni muestra credenciales. `tests/test_own_folder.py` y `tests/test_chat_migration.py` lo protegen.
  **`.mcp.json`:** ninguno de fuera de la sesión se carga (la CLI los arrancaría sin tarjeta). El chat apaga sus servidores
  por nombre en cada conexión (`core/workspace.py:mcp_servers_above` → `disabledMcpjsonServers`), nunca con
  `strict_mcp_config` salvo que uno no se pueda leer (quitaría los conectores y el de la sesión); el repaso no carga ninguno.
  **`CLAUDE_ENV_FILE`:** los comandos del agente no heredan la carpeta de Estrela: `prepare()` escribe
  `CLAUDE_HOME/bash-env.sh` (devuelve lo que exportaba el shell del usuario o quita las variables) y lo pone en
  `os.environ`; la CLI lo ejecuta antes de cada comando, sin cambiar qué pide permiso. No se encadena el del usuario.
  `CLAUDE_CODE_OAUTH_TOKEN` del shell no llega a ninguna CLI. La copia de chats la hace un proceso a la vez (`flock`) y nunca
  pisa un archivo. `tests/test_final_fixes.py` y `tests/test_final_fixes_cli.py` lo protegen.
- **Skills del asistente:** en `templates/skills/{common,linux,macos}/<nombre>/SKILL.md`. La sesión
  enlaza una por una las comunes y las de `config.PLATFORM` (`core/workspace.py:link_skills`), así que
  `git pull` las actualiza. Con el mismo nombre, gana la de la plataforma.
- Identificadores en inglés. Textos que ve el usuario y documentación, en español.
- **La documentación se actualiza en el mismo cambio** que el código. `README.md`: lo que ve o hace el usuario;
  `docs/arquitectura.md`: cómo funciona (hilos, permisos, proveedores, datos, plataforma); `docs/componentes.md`: módulos,
  señales y widgets; `docs/agregar-funcion.md`: los pasos para programar; `docs/decisiones.md`: por qué se eligió algo;
  `docs/publicar-version.md`: sacar versiones; `ROADMAP.md`: lo hecho y lo pendiente; este archivo: reglas y comandos.
- Las señales de `ClaudeBridge` se emiten desde el hilo de asyncio: en la UI conéctalas
  normal (Qt las encola). No toques widgets desde corrutinas.
- Cosas que dependen del sistema van en `system/` o `scripts/`, no en `ui/`.
- Datos del usuario fuera del repo: sesión en `~/.local/state/claude-panel/session` (y el último
  chat de la app en `…/last_session`, y con qué proveedor es cada chat en `…/chat_providers.json`),
  los chats, ajustes y login del motor `claude` en
  `~/.local/state/claude-panel/claude`, preferencias en `~/.config/claude-panel/prefs.json` (`provider`, `provider_model:<id>`, `provider_effort:<id>`; nunca una key), las skills propias en `~/.config/claude-panel/skills/`, lo que el panel
  aprende del usuario en `~/.config/claude-panel/memory/memoria.json`, el `CODEX_HOME` de GPT en
  `~/.local/state/claude-panel/codex` y caché en `~/.cache/claude-panel`.
- La sesión vive fuera del repo a propósito: así el asistente no carga este CLAUDE.md.
- Git: **prohibido hacer commit o push salvo que el usuario lo pida explícitamente.** Deja los
  cambios sin commitear y avisa de qué quedó listo. Cuando lo pida: siempre en `main`, sin
  ramas, un commit por cambio lógico (Conventional Commits).
- Antes de dar un cambio por terminado (y antes de commitear, si lo pide): `ruff check`,
  `ruff format` y `pytest` (`pytest -m ""` antes de commitear o si tocaste `scripts/` o `.claude/hooks/`).
  Si el cambio toca la UI, antes de pedir el commit: `scripts/ci-local.sh` (es la corrida que ve la letra
  ancha del CI de Ubuntu).

## Verificar cambios de UI

Las pruebas de widgets cubren el comportamiento, no el aspecto. Reinicia la app y toma una captura
(Linux: `spectacle -b -n -f -o /tmp/x.png`; macOS: `screencapture -x /tmp/x.png`). También puedes instanciar `MainWindow` con
`QT_QPA_PLATFORM=offscreen` y guardar `window.grab()`.
