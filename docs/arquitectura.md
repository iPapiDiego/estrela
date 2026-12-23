# Arquitectura

## Capas

```mermaid
flowchart TB
    subgraph scripts["Cómo se abre"]
        toggle["Linux: scripts/toggle.sh"] -->|lanza| app
        toggle -->|"KDE: coloca / minimiza"| kwin[(KWin)]
        toggle -->|"resto de Linux: D-Bus"| app
        mac["macOS: Estrela.app (icono, atajo, LaunchAgent)"] -->|lanza| app
    end
    subgraph pkg["src/claude_panel"]
        app[app.py] --> window[ui/window.py]
        window --> views[ui/views]
        window --> comps[ui/components]
        views --> comps
        window --> bridge[core/bridge.py]
        window --> codex_bridge[core/codex_bridge.py]
        window --> system[system/]
        comps --> core[core/*]
        comps --> theme[theme/]
        bridge --> core
        codex_bridge --> core
    end
    bridge <-->|stdin/stdout| cli[claude CLI]
    cli <--> api[(API de Anthropic o del proveedor)]
    codex_bridge <-->|"JSON-RPC (stdin/stdout)"| codex["codex app-server"]
    codex <--> openai[(API de OpenAI)]
```

Hay **dos motores**, cada uno con su puente: `core/bridge.py` (Claude Agent SDK y CLI de Claude: Claude, DeepSeek, Kimi, GLM y
MiniMax) y `core/codex_bridge.py` (CLI de Codex: GPT; ver [Motor Codex](#motor-codex-gpt)). La parte de GPT vive en
`core/codex_client.py` (el protocolo), `core/codex_config.py` (su configuración) y `system/codex_cli.py` (encontrar el programa).
Lo que se decide igual en los dos está en `core/permissions.py`.

| Capa | Puede importar | No puede importar |
|---|---|---|
| `config.py` | stdlib; `core/version` y `system/login_item` (sin Qt) | Qt, el resto del paquete |
| `core/` | `config`, `system/` sin widgets, QtCore/QtGui, SDK | QtWidgets, `ui/` |
| `theme/` | `config`, `core/providers` (solo datos: el acento y el icono de cada proveedor), QtGui/QtSvg | `ui/`, el resto de `core/` |
| `system/` | QtCore/QtGui, stdlib | `ui/` |
| `ui/components/` | `core`, `theme`, `config` | SDK directo, `ui/window` |
| `ui/views/` | lo anterior + `components` | SDK directo |
| `ui/window.py` | todo | — |

## Hilos

Qt corre en el hilo principal. El SDK es asyncio. `ClaudeBridge` arranca un bucle
asyncio en un hilo *daemon* y le envía corrutinas con `run_coroutine_threadsafe`.
Las respuestas vuelven a la UI por **señales Qt**, que se encolan solas entre hilos.
`CodexBridge` funciona igual, con su propio hilo y su propio bucle; lo que sigue sobre chats que se dejan y «Detener» está
contado con `ClaudeBridge` y en GPT cambia como dice [Motor Codex](#motor-codex-gpt).

Las herramientas propias (`core/tools_server.py`) son un servidor MCP **dentro de la app**: sus funciones se
ejecutan en ese mismo hilo de asyncio, no en el de Qt. Por eso no tocan widgets, usan `QImage` (reentrante) y
nunca `QPixmap`, lanzan `screencapture`, `spectacle`, `grim` y `osascript` como subprocesos de asyncio con tiempo
límite, y en Linux leen con un candado la ventana activa que escribe el hilo de Qt (KDE y GNOME por D-Bus; Hyprland
por sus sockets).

Un mensaje enviado puede tardar en salir (el contexto del modo acompañar, hasta 1,5 s; conectar, más). Si
entretanto se cambia de conversación (`new_session` o `resume`), `ClaudeBridge._turn` lo **descarta** sin emitir
nada: `_conversation` cuenta esos cambios y se compara antes y después de conectar. Reconectar la misma
conversación (esfuerzo, Bypass) no lo descarta.

«Detener» sigue el mismo patrón: `stop()` suma a `_stops`, `send()` guarda el valor y `_turn` lo compara en los mismos
dos puntos (tras el contexto y tras conectar). A diferencia del cambio de chat, aquí la ventana sigue en el mismo chat
y espera el final del turno, así que el mensaje descartado emite `finished("")`. Un mensaje que sale después (la cola
espera a que acabe el turno) lleva el valor nuevo y no se ve afectado.

Con el turno ya en marcha, Detener pide `interrupt()` y no abandona el flujo: `ClaudeBridge._read_turn` lee y descarta lo que
queda hasta el `ResultMessage` y emite `finished("")` una sola vez (si se dejara en el flujo, el turno siguiente empezaría con
ello). La espera tiene límite, `STOP_DRAIN_S` (10 s; de inmediato si `interrupt()` falla): al vencer desconecta la CLI, deja
`_client = None` (el siguiente turno reconecta) y termina el turno.

Conectar, reconectar y suspender (`_connect_alone`, `_reconnect`, `_suspend`) van de uno en uno
(`ClaudeBridge._connections`); un cliente que termina de conectar para un chat o un proveedor que ya se dejó se desconecta.

**Capturas sin el panel.** `tools_server._picture` rodea la captura con `PanelCover.hide(region)` y `show()` (el bridge
es el `PanelCover`) cuando `capture.panel_may_cover` lo pide: Linux siempre (el panel puede salir en la captura) y macOS
con `scope=screen`; `screencapture -l` toma una ventana sola. `hide` emite `capture_privacy(True, region)` (en cola hacia la
GUI) y espera con tiempo máximo a `panel_hidden`; `show` se llama siempre, aunque la captura falle. La GUI es
`ui/capture_cover.py`.

```mermaid
sequenceDiagram
    participant U as Usuario
    participant W as MainWindow (hilo Qt)
    participant B as ClaudeBridge (hilo asyncio)
    participant C as claude CLI
    U->>W: escribe y Enter
    W->>B: send(text, images)
    B->>C: query()
    C-->>B: StreamEvent text_delta
    B-->>W: text_delta(str)
    W->>W: ChatView.append_delta
    C->>B: hook PreToolUse (comandos)
    B-->>C: "ask"
    C-->>B: can_use_tool(Bash)
    B-->>W: permission_requested(id, título, detalle)
    W->>U: PermissionCard
    U->>W: Permitir / Denegar
    W->>B: answer_permission(id, ok)
    B->>C: PermissionResultAllow / Deny
    C-->>B: ResultMessage
    B-->>W: context_usage, finished("")
```

## Memoria: reposo y carga diferida

- **Carga diferida:** el SDK de Claude cuesta ~75 MB y ~0,5 s al importarse. `ui/` no lo
  importa al arrancar: `MainWindow._ensure_bridge()` lo carga 150 ms después de mostrar la
  ventana por primera vez, y `core/history.py` lo importa dentro de sus funciones. Con `--hidden`
  en macOS (arranque al iniciar sesión) no se lanza ningún `claude` hasta que abres la ventana; en Linux la ventana arranca
  minimizada (para que Meta+C y la bandeja la encuentren) y el reposo de 5 min cierra el `claude`.
- **Reposo:** tras `IDLE_SUSPEND_MS` (5 min) sin enviar ni activar la ventana,
  `ClaudeBridge.suspend()` cierra el proceso `claude` (~150 MB) y guarda el `session_id`.
  Al activarse la ventana, `wake()` reconecta en segundo plano con `resume`. Si se envía
  algo antes, `send()` reconecta solo. El estado muestra «en reposo».
- **Reposo de la memoria:** `MainWindow._memory_idle` (10 min, de un solo disparo; se reinicia al enviar, al terminar una
  respuesta y al activar la ventana) repasa el chat abierto con el `review_memory` del puente activo, si la memoria está encendida
  y no hay una respuesta en curso (si lo está, espera otros 10 min). Al **cerrar** la app el chat solo queda pendiente en
  `memoria.json` (no se llama al modelo mientras se apaga); el siguiente arranque repasa los pendientes a los 5 s.
- La parte de Python (Qt + SDK, ~130 MB) sigue viva mientras la app existe. Con icono en la bandeja o en la barra de
  menús, la ✕ solo oculta (macOS y GNOME, Hyprland u otros) o minimiza (KDE); solo «Salir» lo libera todo (ver «Barra de menús»). Sin icono, la ✕
  cierra la app.

## Memoria automática del usuario

No confundir con «Memoria: reposo y carga diferida» (la RAM de la app): esto es lo que el panel **aprende del usuario**.

- `core/memory.py` (`MemoryStore`, sin SDK) guarda los datos en `memoria.json`: cada uno con `key`, categoría, texto (120
  caracteres), contador y fechas. Las categorías del **perfil** son identidad, trabajo, programas, rutina y estilo; las de las
  **notas**, personas, proyectos y preferencias. Un dato entra al perfil al verse en 2 repasos distintos, si el usuario pidió recordarlo
  («recuérdame…») o si lo corrigió en Ajustes › «Memoria automática» (`MemoryStore.edit` lo fija); hasta entonces está «en observación». El perfil se recorta a 300 palabras. Caduca a los 60
  días sin verse (salvo los fijados) y hay como máximo 200. No guarda secretos, correos ni teléfonos (`looks_secret`).
- `core/memory_review.py` es el único módulo de memoria que habla con el SDK (el de los chats de GPT es
  `core/codex_review.py`, ver [Memoria con GPT](#memoria-con-gpt); lo que comparten, el prompt, los límites, los filtros y el
  parseo, está en `core/memory_prompt.py`, sin SDK ni Qt): una consulta al modelo pequeño del proveedor
  del chat (`Provider.small_model`; con Claude, Haiku) (`tools=[]`,
  `max_turns=1`, sin guardar sesión, en `~/.cache/claude-panel/memory-review`) que lee **solo los mensajes del usuario** aún
  no leídos del chat y devuelve un JSON. Si falla (red, SDK, JSON inválido) el chat queda sin leer y **pendiente** para el
  siguiente arranque. Hay como máximo `MAX_PENDING` (50) pendientes: se quedan los más nuevos.
- **Un solo almacén manda en todos los repasos**, sean del puente o del motor que sean (también uno ya retirado):
  - `MemoryStore.enabled` es el interruptor. Lo pone la ventana al arrancar y al cambiarlo (no se guarda en
    `memoria.json`: es la preferencia `memory_enabled`). El repaso lo mira al empezar o al obtener su turno, justo antes de
    mandar nada al modelo y al guardar. Lo que no se repasa queda sin leer y, si estaba pendiente, sigue pendiente.
  - `claim` / `release`: un chat no se repasa dos veces a la vez; el segundo intento no hace nada. Así un dato visto en un
    solo repaso no sube al perfil.
  - `apply_review` comprueba el interruptor y «Borrar todo» y guarda en un solo paso bajo el candado. Lo que encuentra un
    repaso que estaba en curso al borrar se descarta (el chat queda leído y no vuelve a pendientes); uno que esperaba turno
    en `CodexBridge` ya no se hace.
- **Defensas** (el perfil va al prompt de sistema de todos los chats): el repaso no lee el resumen de una compactación ni los
  mensajes de más de `MAX_MESSAGE_CHARS` (1500, un texto pegado); un dato solo se fija (`explicit`) si algún mensaje pidió
  recordarlo («recuerda que…»); y `MemoryStore.apply` descarta lo que parece una orden o nombra herramientas, permisos o
  comandos (`core/memory.py:looks_like_instruction`).
- `ClaudeBridge` añade el perfil al prompt del sistema como datos, no órdenes, y expone `consultar_memoria` (ver
  «Herramientas propias»); `CodexBridge` hace lo mismo con sus instrucciones y una herramienta dinámica. Los dos emiten `memory_learned(texto)` y la ventana muestra la nota «Aprendí: …» (o «Aprendí del chat
  anterior: …»), esperando a que termine la respuesta en curso.
- `MainWindow` repasa el chat anterior en «Nuevo chat», al abrir otro chat, al cambiar de cuenta o de proveedor, a los 10 min de reposo
  y los pendientes al arrancar. Con la memoria apagada (Ajustes › «Memoria automática», preferencia `memory_enabled`, por
  defecto encendida) no se repasa ni se inyecta nada.

## Proveedores

Claude (suscripción o API key), GPT (API key), DeepSeek, Kimi, GLM y MiniMax. El panel no tiene un bucle de agente propio:
`Provider.engine` dice qué programa lleva el chat. Con `claude` (todos menos GPT) hablan el protocolo de Anthropic y usan **el mismo
SDK y la misma CLI**, cambiando solo el entorno; GPT es `codex` y va aparte ([Motor Codex](#motor-codex-gpt)). Lo que sigue en esta
sección, salvo que diga otra cosa, es del motor `claude`. Un proveedor es un `Provider` de
`core/providers.py` (sin Qt ni SDK): `base_url`, `auth` (`subscription` | `api_key`), modelos y esfuerzos que muestra el
compositor, modelo por defecto y modelo pequeño (el del repaso de memoria), ventana de compactación, modelos que ven imágenes,
`web_search`, `auto_mode` y `engine`. Los datos de Kimi, GLM y MiniMax están sin probar con una key real.

```mermaid
flowchart LR
    win[ui/window.py] -->|provider| bridge[core/bridge.py]
    bridge -->|"provider_env → options.env (sin key)"| cli[claude CLI]
    bridge -->|"cli_settings → options.settings"| cli
    cli -->|"apiKeyHelper"| helper[keyhelper.py]
    helper -->|get_key| sec[(llavero del sistema)]
    cli -->|"ANTHROPIC_BASE_URL + key en la cabecera"| api[(API del proveedor)]
    flow[ui/provider_flow.py] -->|"check_key (hilo)"| api
    flow -->|"set_key / get_key / delete_key (hilos)"| sec
```

- **Entorno** (`provider_env`): para un tercero, `ANTHROPIC_BASE_URL`, `ANTHROPIC_MODEL`,
  `ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}_MODEL` (Haiku = el modelo pequeño), `CLAUDE_CODE_SUBAGENT_MODEL` y
  `CLAUDE_CODE_AUTO_COMPACT_WINDOW` (y, si el proveedor lo pide, `CLAUDE_CODE_MAX_OUTPUT_TOKENS`: MiniMax siempre razona y el
  razonamiento gasta de la respuesta, así que lleva 64 000; la CLI usa 32 000 por defecto con un modelo que no conoce; comprobado
  con la CLI 2.1.341 contra un servidor local: la variable llega a `max_tokens` de la petición). Claude con API key solo lleva `ANTHROPIC_BASE_URL` y deja que la CLI resuelva `opus`,
  `sonnet`… **Ningún proveedor lleva la key en el entorno**: `ANTHROPIC_AUTH_TOKEN` y `ANTHROPIC_API_KEY` van siempre vacías.
  En macOS, `provider_env` pone además `CLAUDE_CODE_SHELL=/bin/bash` (la gramática de `readonly.py` es la de bash), y va
  también en el `env` inline de `helper_settings`: un `.claude/settings.json` de la sesión no puede devolver el zsh.
- **La key llega por `apiKeyHelper`, no por el entorno.** El `Bash` de Claude hereda el entorno de la CLI: con la key en
  `ANTHROPIC_AUTH_TOKEN`, `printenv` la mostraba, iba al modelo y quedaba en la transcripción (comprobado con la CLI y un
  servidor local). Ahora `helper_settings(provider, model)` da
  `{"env": provider_env(...), "apiKeyHelper": "<python> -P -E -m claude_panel.keyhelper <id>"}` (sin helper con la suscripción)
  (`ClaudeAgentOptions.settings`, que el SDK pasa como `--settings <json>`; en la app empaquetada el comando es
  `<app> --key-helper <id>`, ramal de `__main__.py` antes de importar Qt). Ese `env` repetido gana al `env` de un
  `.claude/settings.json` de la sesión, que Claude puede escribir: comprobado con la CLI y dos servidores locales, la petición va al
  `env` inline y usa el helper inline, no el del proyecto. La CLI ejecuta el comando con `/bin/sh`, y lo que
  imprime sale como `X-Api-Key` **y** como `Authorization: Bearer`. `keyhelper.py` lee la key del llavero, la escribe en stdout
  (nada más: ni log, ni salto de línea) y falla con código 1 sin key; el comando lleva solo el id del proveedor. `-P` y `-E` evitan que
  la carpeta de la sesión (donde Claude puede escribir) entre en `sys.path` y que se siga el `PYTHONPATH` del shell, y alguien plante un `keyring.py`. Evidencia con la
  CLI 2.1.341 y un servidor local que anota las cabeceras (`tests/test_keyhelper.py`, lenta, y el mismo guion con `ClaudeBridge`):
  la petición lleva `x-api-key` y `Authorization: Bearer` con la key; `printenv` dentro del `Bash` muestra
  `ANTHROPIC_AUTH_TOKEN=` y `ANTHROPIC_API_KEY=` vacías; con Claude por suscripción el helper no corre (0 ejecuciones) y la
  petición lleva el token OAuth. El helper se ejecutó **una vez** para varias peticiones (la CLI lo guarda 5 min por defecto):
  no hace falta `CLAUDE_CODE_API_KEY_HELPER_TTL_MS`. Si el helper falla o imprime vacío, la CLI manda un `Bearer` vacío (la
  petición da 401) y **no** el login de Claude. Sin comprobar (necesita una key real): Claude por API key contra
  `api.anthropic.com`, que recibe las dos cabeceras a la vez.
  **Límite conocido:** el comando del helper viaja en `--settings` y se ve en `/proc/<pid>/cmdline`; un `Bash` de la sesión puede
  ejecutarlo y obtener la key si el llavero se lo permite (el `printenv` ya no la ve). Cerrar eso del todo pide un proxy local que
  inyecte la cabecera, fuera de esta fase.
- **En `options.env` y en el `env` del `settings` inline.** El SDK arma el entorno de la CLI como `{**os.environ, **options.env}`:
  `options.env` gana al shell; el `env` del `settings` inline gana al `env` de un `.claude/settings.json` de la sesión (que Claude
  puede escribir) y por eso `provider_env` se repite ahí. Lo que la app pasa de verdad es `cli_settings`: ese
  `helper_settings` más lo que deja fuera a Claude Code (ver [Estrela separada de Claude Code](#estrela-separada-de-claude-code)). Nada de esto va a `os.environ` (ahí solo `CLAUDE_CONFIG_DIR`, la carpeta de Estrela). Y la CLI instalada trata una variable **vacía** como
  ausente (comprobado con `ANTHROPIC_API_KEY`,
  `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `ANTHROPIC_MODEL`, `ANTHROPIC_DEFAULT_*_MODEL` y `CLAUDE_CODE_USE_BEDROCK`; la
  prueba lenta `test_the_installed_cli_reads_empty_credentials_as_none` lo repite). Por eso `provider_env` devuelve **todas**
  las variables de `MANAGED_VARS`: las que el proveedor no usa, a `""`. Con Claude por suscripción quedan todas vacías aunque el
  shell exporte `ANTHROPIC_API_KEY` o `ANTHROPIC_BASE_URL`: nada del shell redirige las peticiones, ni cambia la credencial
  ni el modelo. `CLAUDE_CODE_SUBAGENT_MODEL` y `CLAUDE_CODE_AUTO_COMPACT_WINDOW` van vacías con el mismo criterio, pero no se
  pudieron observar de fuera.
- **Sin key no arranca.** Antes de crear el cliente, `ClaudeBridge._require_key` (en un hilo: el llavero puede bloquear) pide la
  key al llavero; si no está o no se puede leer, `ProviderError` y el aviso en el chat: sin credencial la CLI usaría el login de
  Claude y lo mandaría al servidor del tercero. El proceso de la app **no la persiste**: la leen un instante el puente al
  comprobarla, el repaso al comprobar la del chat, el hilo que pide la lista de modelos y el flujo al probarla o guardarla; nunca va a un archivo, a `os.environ` ni a una
  opción de la CLI.
- **Cambiar de proveedor** (`ClaudeBridge.set_provider`; entre motores cambia el puente, ver [Motor Codex](#motor-codex-gpt)): se detiene la CLI del anterior (se libera su RAM), `session_id = None`
  (chat nuevo; su historial es de otro proveedor) y se conecta la nueva con el entorno nuevo. Nunca `claude auth logout` ni se
  borra una key. Si el modo era Auto y el proveedor no lo admite, pasa a Preguntar. El modelo de un tercero va en el entorno
  (los subagentes también): cambiarlo reconecta y sigue el mismo chat, no usa `set_model`.
- **Keys** (`system/secrets.py`, `keyring`, servicio `claude-panel`, una entrada por proveedor): KWallet o Secret Service en
  Linux, Llavero en macOS. Sin backend lanza `SecretsError` y **no guarda nada** (no hay respaldo en un archivo). Nunca en
  `prefs.json`, en un log, en `os.environ` ni en un mensaje de error: `providers.scrub` quita de lo que el puente muestra todo lo
  que tenga forma de key (`sk-…`, lo que sigue a `Bearer` o `x-api-key`). Cualquier fallo del backend (no solo `KeyringError`)
  es un `SecretsError` con un mensaje fijo y sin la causa original. Todas las llamadas al llavero de la UI van en hilos
  (`ProviderFlow`), de una en una: si el llavero está bloqueado y el usuario cambia de proveedor varias veces, se consulta el
  último al terminar la consulta en curso, no se deja un hilo por cambio esperando el mismo cerrojo.
- **Probar una key** (`core/key_check.py`): `POST {base_url}/v1/messages` con `max_tokens: 1`, 15 s, con la misma cabecera que usará
  la CLI (Bearer para los terceros, `x-api-key` para Anthropic) y sin seguir redirecciones. En macOS verifica el HTTPS con el
  `cacert.pem` de `certifi` (va dentro del `.app`): el Python empaquetado usa OpenSSL y no lee el Llavero de macOS, así que sin
  ese bundle toda key daría «Sin conexión». Traduce 401/403, 402 (o texto de
  saldo), 429 (antes que el texto de saldo: «quota» en un 429 es el límite, no una cuenta vacía), 400/404 con «model» y la falta de
  conexión a un mensaje en español sin la key. Lleva `User-Agent: claude-panel/<versión>`. La ventana lo corre en un hilo
  (`ui/provider_flow.py`). `explain_error` aplica los mismos mensajes a los errores del chat (el tipo que da la CLI en
  `AssistantMessage.error` o el texto «API Error: 401 …»), siempre después de `scrub`.
- **Capacidades** (`providers.capabilities(provider, model)` → `images`, `screen`, `web_search`, `auto_mode`): la ventana apaga lo
  que el modelo no puede. Sin imágenes (DeepSeek V4 Pro, todos los GLM): «Subir imagen» y «Capturar zona» del «+» (con el motivo
  en el tooltip), pegar y arrastrar (se rechazan con una nota), el ojo del encabezado, y una imagen ya adjunta avisa antes de
  enviar y no se pierde; `look_at_screen` responde «Este modelo no ve imágenes: no he capturado nada» sin capturar ni pedir el
  permiso del sistema (su permiso en `_ask_permission` no cambia). Cambiar de modelo lo recalcula al instante. El modo Auto
  sigue oculto donde `auto_mode` es False y el puente lo rechaza en `set_permission_mode`.
- **Aviso al usar un proveedor** (`ui/components/limitations_dialog.py`): al guardar una key válida y antes de activar, el
  diálogo lista lo que ese proveedor no admite (`providers.limitations`: imágenes, ver la pantalla, búsqueda web, Auto, límites de
  uso de la suscripción) y avisa de que los mensajes, las capturas y las notas de memoria van a ese proveedor. «Usar <proveedor>» o
  «Cancelar» (por defecto: Enter no activa); al cancelar, la key queda guardada y el proveedor sin activar.
- **Ajustes › Proveedor** (`ui/components/provider_section.py`): la lista con el grupo activo marcado y un selector Suscripción / API key
  para Claude y OpenAI. La selección muestra los controles del modo elegido. Los modos por API tienen un campo de key con
  eco oculto y el botón «Guardar y probar». Si la prueba va bien, la key entra al llavero. Tras aceptar el aviso, el proveedor
  se activa con una nota «Proveedor: X · chat nuevo»; si falla, se muestra el mensaje y no se
  guarda nada. «Borrar key» saca la key del llavero; si era la del proveedor activo, vuelve a Claude por suscripción. «Cuenta de
  Claude» solo se ve con la suscripción y el bloqueo de envío pasa a «sin credencial del proveedor activo».
- **Kimi, GLM y MiniMax** (datos de las docs oficiales, 2026-12-10; **por probar con key real**: Kimi, GLM y MiniMax solo están
  probados contra servidores locales): Kimi (`api.moonshot.ai/anthropic`) ve imágenes con sus tres modelos y no tiene búsqueda web;
  GLM (`api.z.ai/api/anthropic`) se trata como sin imágenes (no confirmado), no apaga el razonamiento (tooltip del esfuerzo:
  «GLM siempre razona: el esfuerzo no lo apaga») y su aviso de límites dice que la key del GLM Coding Plan puede no valer en apps de
  terceros (`Provider.terms_note`); MiniMax (`api.minimax.io/anthropic`) ve imágenes, no tiene búsqueda web (solo por MCP) y su
  ayuda de key avisa de que la del Coding Plan es otra distinta de la de la API (`Provider.key_note`). La búsqueda web solo existe en
  Claude y DeepSeek. `key_check` prueba cada key con el modelo pequeño del proveedor y en su URL. Si `capabilities(...).web_search`
  es False, `ClaudeBridge._options` pone `WebSearch` en `disallowed_tools` (nunca en `allowed_tools`); el resto de permisos no cambia.
- **Uso fuera de la suscripción** (`UsageStrip`): «5 h» y «Semana» son los límites del plan de Claude y solo se muestran y se
  reciben (`MainWindow._on_rate_limits`) con la suscripción (`UsageStrip.set_subscription`). Llegan con las respuestas: hasta la
  primera quedan vacías. No se lee `~/.cache/claude-uso.json`, que escribe la statusline del Claude Code de la terminal y puede
  ser de otra cuenta. Con `claude-api` y el resto se
  ocultan y no se llama a nada de claude.ai. En su lugar: los tokens del chat («Tokens 12,3 k ↑ · 1,4 k ↓», sin dinero; la suma de
  `ResultMessage.usage`: entrada nueva + caché leída + caché escrita, y salida; `core/usage.Tokens`, señal `ClaudeBridge.token_usage`)
  y el contexto. Las señales de uso llevan la generación del chat (`usage_generation`): la ventana descarta las que llegan tarde de
  un chat o un proveedor que ya se dejó, aunque vengan del hilo de asyncio; el error de un `_turn` de un chat que ya no es el actual
  tampoco llega a la UI. Los contadores vuelven a cero en un chat nuevo, al retomar otro y al cambiar de proveedor. Contexto: con Claude
  (suscripción o API) sigue siendo `get_context_usage`; con un tercero **funciona** (CLI 2.1.341 contra un servidor local: devuelve
  `totalTokens`, `maxTokens` = la ventana de compactación y `percentage`), pero manda unas veinte peticiones `count_tokens` al
  proveedor cada vez, así que se calcula con lo que envió la última petición (`message_start` del agente principal) y
  `Provider.compact_window` (`core/usage.calculated_context`), con el 100 % como tope y sin dividir si no hay ventana. La barra de
  contexto conserva los colores de `level_color`; las barras de 5 h/Semana (solo con la suscripción) y las flechas de los tokens
  llevan el acento de Estrela (`UsageBar(levels=False)` en las de los límites y `TokensLabel`).
- **Tema de Estrela** (`theme/palette.py`): el acento es el violeta de Estrela, `palette.ACCENT` (`#8B5CF6`), **el mismo con todos los
  proveedores** (Diego lo decidió el 2026-12-11: antes cada `Provider.accent` pintaba la app de su color; ese campo, `set_provider_theme`,
  `palette.accent()` y los `refresh_theme()` de los widgets ya no existen). Es una constante: se puede importar. Los rellenos de botón
  (`#send`, `#allow`) usan `accent_fill()`: el acento, o algo más oscuro si ni el blanco ni `#1d0f09` llegan a 4.5:1 sobre él; lo que va
  encima es `on_accent()`. `accent_hover()` y `accent_off()` se derivan del mismo color. Los iconos y marcas usan `ACCENT` tal cual (≥ 3:1
  sobre `BG` y `FIELD`, lo comprueba `tests/test_theme.py`). `ORB_MAGENTA`, `ORB_CYAN`, `ORB_BLUE`, `ORB_VIOLET` y `ORB_ICE` son los colores
  del orbe y los mismos de `assets/estrela-icon.svg`. `style.install` pone la hoja de estilos una vez al arrancar.
- **El orbe de Estrela** (`theme/orb.py`, QtGui, sin QtWidgets): `paint_orb(painter, rect, phase, simplified=False)` dibuja un fotograma con
  `QPainter` y gradientes radiales (la referencia animada era CSS, y QtSvg no anima): halo violeta que brilla, tres nubes (magenta, cian,
  azul) que giran a distintas velocidades y un núcleo blanco y violeta que «respira», **sin la placa oscura**. `phase` va de 0 a 1 (un bucle,
  `LOOP_S` = 24 s) y `REST_PHASE` (0) es la imagen quieta del icono; el último fotograma enlaza con el primero. `simplified=True` es la
  versión de 18 a 24 px (un disco de color que llena el 90 % del cuadro, sin halo, con un brillo blanco difuso en el centro): la usa el `Orb` de hasta 32 px y la bandeja. `render(size, phase,
  simplified)` da un `QPixmap` y `tray_rest(size)` el único fotograma, quieto, de la bandeja. Para moverse, el orbe no dibuja gradientes en
  cada fotograma: `orb_layers(side, ratio, simplified, detail)` dibuja **una vez** por tamaño y ratio las capas (halo, tres nubes, núcleo) y
  `paint_layers` solo las compone con rotaciones, una escala y una opacidad. `ui/components/orb.py:Orb(size, animated, period_s,
  rest_period_s, detail)` es el widget: `set_active(bool)` lo mueve o lo deja quieto y **no tiene timer**: se suscribe al reloj común
  (abajo) solo si se mueve y es visible (`showEvent`/`hideEvent`): con la ventana oculta, o la página detrás de otra, no hay timers. Está en la cabecera (`Header.set_working`, 20 px: «Estrela · listo»), en la bienvenida (170 px, unos 125 visibles, girando despacio
  mientras se ve: 36 s por vuelta y capas a `detail` 0,35, ver «Rendimiento»), en el indicador de actividad (reemplaza la estrella de caracteres; `show_activity` lo mueve y `stop` lo para) y en la
  bandeja. La ventana lo conecta al estado que ya existía: `MainWindow.set_busy(True/False)` acelera o calma el orbe de la cabecera (la
  bandeja no cambia: es un solo fotograma, siempre quieto), y `MainWindow._apply_motion` reparte «movimiento en reposo sí/no» (ajuste
  `animate_idle` y `macos.reduce_motion()`, que se relee al mostrar la ventana) a la cabecera y el chat (bienvenida y firma).
  **Reloj común** (`ui/components/animation_clock.py`): **toda** animación propia de `ui/` va por un solo `QTimer` preciso, **con tope por
  suscriptor** (`max_hz`): 60 por defecto (orbes trabajando, escritura de la respuesta, brillo del texto de actividad), 30 el `Orb` en
  reposo (el tope existe porque cada fotograma entregado cuesta también en WindowServer; Diego lo aprobó el 2026-12-11 y
  sustituye a su regla anterior de «los Hz del monitor, sin tope») (`Orb.max_hz`: solo `idle_motion`, sin `set_active`) y hasta 120 el scroll suave y `fade_in` (`Tween(max_hz=BRIEF_HZ)`), que duran
  un instante; también 120 el estirado de la ventana en macOS (`ui/components/edge_stretch.py:EdgeStretch`), mientras dura el arrastre. El ritmo de un suscriptor es la frecuencia del monitor de la ventana (`QScreen.refreshRate()`; se reajusta en `screenChanged`
  y `refreshRateChanged`) dividida por el menor entero que no pase de su tope (`animation_hz`: 120→60, 240→60, 144→48, 165→55; en reposo
  60→30 y 120→30), con una excepción: un monitor de hasta 75 Hz (1,25 veces el tope) va a sus Hz, porque 75 / 2 = 37,5 se vería peor; nunca
  menos de `MIN_HZ` (30). El reloj corre al ritmo **más alto que pida alguien en ese momento** y los de ritmo menor se saltan los ticks que
  no les tocan (cada uno tiene su próxima hora debida; así caen en los mismos ticks y hay un solo flush por tick); al acabar un scroll, el
  reloj baja solo. Un `QTimer` solo conoce ms enteros (60 Hz serían 17 ms = 58,8 Hz): en cada tick el siguiente se calcula desde una hora
  límite que avanza un periodo exacto, así que el intervalo alterna (16 y 17 ms) y la cadencia media es la pedida (±1 %, probado con
  tiempo simulado); si la máquina se queda parada más de un periodo, vuelve a empezar desde ahora en lugar de recuperar los ticks de golpe.
  No se crea ningún objeto por tick. Solo corre mientras algo animado es visible. Lo animado implementa `advance(now)` y toma su estado del
  **tiempo** (`time.monotonic()`), no del número de ticks: la velocidad es la misma a cualquier frecuencia y no hay deriva. Los orbes
  devuelven cuántos píxeles van atrasados y el reloj repinta, todos a la vez y solo su rectángulo, cuando se vería distinto; la escritura
  de la respuesta (`ClaudeReply`, un paso por cada 30 ms que debe el tiempo; el Markdown se parte en unidades con `core/streaming.py`: las ya asentadas se renderizan una vez y solo la abierta en cada paso, sin marcas sueltas y con el código en línea y los enlaces ya cerrados, y el cursor «▍» no ocupa ancho, para que lo escrito no se mueva ni la altura baje; las respuestas no se deslizan al entrar, solo aparecen), el brillo del texto de actividad (se redibuja cada medio
  carácter), la entrada de los mensajes (`animations.fade_in`) y el scroll suave (`SmoothScroll`) usan `Tween` o se suscriben igual. Con
  la ventana oculta, no hay timers. Nada de `ui/` anima con su propio `QTimer`, `QPropertyAnimation` ni
  `QVariantAnimation`: lo vigila `tests/test_animation_clock.py`. `CLAUDE_PANEL_FORCE_HZ` simula los Hz del monitor para medir (los topes se aplican encima).
  **Vuelo al cerrar, solo en macOS** (`ui/components/fly_away.py:FlyAway`): `MainWindow._put_away` (✕, `Cmd+W`, clic en el icono, atajo)
  no oculta en el acto. Toma **una** foto de la ventana (`grab`) y un hijo que la cubre entera la pinta encogiéndose y desvaneciéndose hacia
  un punto del borde de la propia ventana (`anchor_point`: el centro de `QSystemTrayIcon.geometry()` recortado al borde que lo mira; sin
  ese rectángulo, arriba a la derecha), en 180 ms con `Tween(max_hz=BRIEF_HZ)` y curva que acelera; al llegar oculta y **después** quita la
  foto. La ventana no se mueve ni cambia de tamaño y no se usa `setWindowOpacity` ni un `QGraphicsEffect`. La cubierta es
  `WA_OpaquePaintEvent` y escribe el fondo transparente con `CompositionMode_Source`; además la tarjeta queda con las actualizaciones
  apagadas, así que los orbes no se repintan debajo. Mientras dura no llegan clics ni teclas a la tarjeta. La sombra nativa se apaga
  mientras dura (`macos.set_window_shadow`): AppKit la calcula con lo opaco de la ventana y la guarda. **Sin animación, al instante:** con
  «Reducir movimiento», al capturar (`start_capture`, `CaptureCover`), al salir, sin icono en la barra, con la ventana oculta o minimizada
  y si la foto falla. Pedir la ventana otra vez durante el vuelo lo cancela y la deja entera. Medido en macOS (Retina, ventana de 444×624
  a 120 Hz): foto de unos 5 ms y 2 a 3,5 ms por fotograma; en una de 600×900, unos 3 ms de mediana con picos de 6.
  **En Linux no hay vuelo: en KDE la ventana se minimiza al instante y KDE anima; en el resto se oculta con `hide()`.** En Wayland, Qt pide minimizar y lo olvida enseguida
  (`qwaylandxdgshell.cpp`: `set_minimized()` y `handleWindowStatesChanged(states & ~Qt::WindowMinimized)`), así que `isMinimized()` es
  `False` tras `showMinimized()`, la app no se entera cuando KWin minimiza o restaura (Meta+C) y no puede restaurarse sola. Por eso
  `_hide_now` apunta `_hidden_by_us` (lo quitan `show_window` y la activación de la ventana) y, con esa marca, `toggle_window` nunca la da
  por «delante»; y `show_window` pide **siempre** a KWin que la traiga (`kwin_watch.show_script`; si ya está delante no cambia nada),
  también al volver de una captura de zona. Lo vigila `tests/test_linux_close.py`.
  **Pausa por inactividad** (`ui/components/idle_pause.py:IdlePause`, hija de `MainWindow`; la preferencia es `animation_pause_min`, leída con
  `core/prefs.animation_pause_min`: 1, 5, 15, 60 o 0 = Nunca, 5 por defecto y con un valor que no sea válido). Tras ese tiempo sin
  interacción y sin turno en curso, `MainWindow._pause_orbs(True)` pide a los orbes en reposo (cabecera, bienvenida y firma;
  `Header.set_paused`, `ChatView.set_paused`, `Orb.set_paused`) que frenen: la velocidad baja de 1 a 0 en `RAMP_S` = 0,6 s (la fase es
  `(tiempo − tiempo perdido) / periodo`, con el tiempo perdido integrado exactamente, así que no hay salto a `REST_PHASE` ni al parar ni al
  reanudar) y el orbe sale del reloj: con todos quietos el reloj se queda sin timer (0 fps). Reanudan al instante, acelerando desde esa
  fase, con una interacción, algo del agente (`text_delta`, `activity`, `tool_used`, `permission_requested`, `finished`, `warning`), un turno
  nuevo (`set_busy(True)`) o al mostrar la ventana. Un orbe que trabaja no se pausa nunca (`set_active(True)` pide velocidad 1) y el
  `composer.busy` (también esperando un permiso) para el temporizador: la cuenta empieza al terminar el turno. Es **un solo `QTimer` de
  disparo único** creado con la ventana, que el ratón no reinicia: cada interacción solo guarda la hora (`IdlePause.note`) y, al vencer,
  el temporizador se rearma por lo que falte. Con la ventana oculta no hay timer ni filtro. Si el reposo no se mueve (`animate_idle`
  apagado, «Reducir movimiento» o «Nunca») no hay ninguno de los dos y la pausa no cambia nada. **Qué cuenta como uso:** un filtro de
  eventos en Python sobre `QApplication` (`USE_EVENTS`: clics, rueda, teclas, arrastre, táctil, lápiz, activar ventana o app; el ratón solo si
  llega a un sitio **nuevo**, así un ratón quieto o los movimientos que Qt inventa bajo él no cuentan; `Enter` solo en la ventana). Coste
  medido: +0,25 µs por evento (+0,5 µs un movimiento del ratón) y unos 350–700 eventos por segundo mientras algo se anima: menos del
  0,02 % de un núcleo; sin animación, casi ningún evento. Si cambia qué cuenta como uso, se corre `tests/test_idle_pause.py`.
  **Rendimiento (medido en macOS con la app real, 120 Hz):** cada cambio del icono de la barra de menús cuesta ~6 ms de CPU de la app, sea
  cual sea el tamaño de la imagen (AppKit redibuja el elemento), así que es un solo fotograma quieto. En la ventana, lo que cuesta no es
  dibujar el orbe (0,3 ms con capas pre-renderizadas) sino **cada vaciado (`flush`) de la ventana**, de ~1,5 a 2 ms de CPU sea cual sea el
  tamaño de lo que cambió, así que lo que se ajusta es cuántas veces se repinta: solo cuando el cambio se vería (`VISIBLE_PX`; un orbe grande
  se compone en un búfer menor y un movimiento menor que un píxel de ese búfer no se pinta). La sombra del `QGraphicsDropShadowEffect` sobre la
  tarjeta re-renderizaba y desenfocaba toda la ventana en cada repintado de un orbe, y una imagen del tamaño de la ventana costaba ~20 ms en
  cada tamaño nuevo al estirarla. Ahora (`ui/components/card_shadow.py:paint`, desde `MainWindow.paintEvent`) se dibuja **una vez por ratio**
  una imagen pequeña, las cuatro esquinas y un tramo de cada borde, y la ventana de cualquier tamaño se compone en 9 trozos: esquinas tal
  cual, bordes estirados en su eje y el centro relleno con `palette.BG`; lo que se repinta dentro del cuerpo de la tarjeta (un orbe) es un
  solo relleno. Es idéntica píxel a píxel al dibujo entero (`tests/test_card_shadow.py`). Con un ratio fraccionario hay una imagen por cada
  forma de caer el tamaño en los píxeles (1,25: hasta 16), y una ventana más baja o estrecha que dos esquinas se dibuja entera. Medido
  (offscreen, ratio 2): de ~20 ms a ~0,2 ms por tamaño nuevo.
- **Iconos por proveedor** (`theme/icons.provider_icon`): los **logos originales** de DeepSeek, Kimi, GLM (Z.ai) y MiniMax, SVG de
  `assets/providers/<id>.svg` (lobe-icons, licencia MIT). Los dos modos de OpenAI comparten su Blossom blanco oficial
  (`assets/providers/openai.svg`). Los logos identifican al proveedor. Su origen está en `assets/providers/README.md`. Se cargan desde `config.ROOT`, así que valen en la app empaquetada (el spec ya
  copia `assets/`). Conservan sus colores: solo lo que sigue el color del texto (`currentColor`, la Z de GLM) toma `palette.TEXT`;
  nunca se tiñen con el acento. Se dibujan con `QSvgRenderer` con tantos píxeles como la pantalla (`devicePixelRatio`, mínimo 2). Sin el
  archivo, OpenAI usa una marca neutra y los demás usan el logo de Claude (`config.CLAUDE_LOGO`, `assets/claude-chat.svg`).
  Las dos formas de usar Claude comparten ese logo.
  **Solo se ven en Ajustes › Proveedor y en cada chat del historial** (un chat de proveedor desconocido lleva una marca neutra): la
  cabecera, la bienvenida, el indicador de actividad y la bandeja llevan el orbe de Estrela. El icono de la ventana y el de las
  notificaciones es `config.APP_ICON` (`assets/estrela-icon.svg`).
- **Lo apagado se ve apagado:** el ojo sin imágenes cambia de forma (`eye-off`, tachado) y de color (`palette.DISABLED`) y lleva el
  cursor normal; «Subir imagen» y «Capturar zona» llevan el icono y el texto en gris `DISABLED` (`QMenu::item:disabled`).
- **Textos:** donde «Claude» era el asistente (quien actúa, mira, responde o pide permiso) la app dice **Estrela**, con cualquier
  proveedor: las tarjetas de permiso (`core/tools.permission_title(name, who)`, cuyo `who` es `APP_NAME` por defecto y
  `ClaudeBridge.assistant_name()`), el aviso y la nota de Bypass, las notificaciones («Estrela necesita tu permiso» / «terminó»),
  los textos de «Ver y actuar» y de los conectores en Ajustes, el placeholder, el tooltip del ojo y la bienvenida (con un modelo
  sin imágenes no ofrece capturas ni el ojo). Se quedan con su nombre lo que es del **proveedor** o de la cuenta: el radio y el
  desplegable de Ajustes › Proveedor, «Cuenta de Claude», la suscripción, Claude Code, `claude auth`, los modelos, los límites «5 h» y
  «Semana», los textos de keys y del aviso de límites de cada proveedor, y el repaso de la memoria («<proveedor> lee solo lo que tú
  escribiste»: ahí importa a quién van los datos). El prompt de sistema y los identificadores no cambian.
- **Preferencias:** `provider`, `provider_model:<id>` y `provider_effort:<id>` (Claude también guarda `model`/`effort`, que ya
  existían). **Historial:** `core/chat_providers.py` anota el proveedor de cada chat (`chat_providers.json`), solo la primera vez,
  y la lista lo muestra. Un chat sin anotación es de Claude **solo si se usó antes del día que el archivo anota como `since`**
  (la app solo tenía Claude); si es posterior, el proveedor es desconocido: la lista dice «proveedor desconocido» y al retomarlo la
  app sigue con el proveedor activo y lo avisa con una nota (lo más sencillo; el último chat no se reabre solo). Un chat solo se
  retoma con su proveedor (Claude por suscripción y por API key comparten chats).
- **Repaso de memoria** (`core/memory_review.py`; los chats de GPT, `core/codex_review.py`): con el modelo pequeño del proveedor **del chat**, esfuerzo bajo (salvo con Claude,
  que sigue con `haiku` sin esfuerzo), su entorno y su helper de key. Un repaso pendiente de un chat de otro proveedor se envía a
  ese proveedor si su key sigue en el llavero; si no está, se descarta (nunca va al proveedor activo), y con el llavero bloqueado
  queda pendiente. Un chat pendiente sin anotación de proveedor se descarta.

### Lista de modelos al día

Las listas de `core/providers.py` son el respaldo de fábrica. Lo que de verdad se ofrece lo arma `core/model_catalog.py` (sin Qt
ni SDK): convierte lo que dice cada uno en `ModelInfo(id, label, images, efforts)` y `merge` devuelve una **copia** del
`Provider` de fábrica (`dataclasses.replace`; el original no se toca).

| Quién | De dónde | Cómo se combina |
|---|---|---|
| Claude (suscripción y API key) | `ClaudeSDKClient.get_server_info()["models"]`: llega con la conexión que ya existe, sin petición ni proceso | Sustituye a la de fábrica |
| GPT (los dos) | `model/list` del app-server, en una tarea aparte (puede tardar 5 s): ningún turno la espera | Sustituye a la de fábrica |
| DeepSeek, Kimi, MiniMax | `GET` al listado de cada uno (`LIST_URLS`), en un hilo | Solo **añade**: los ids que usa la app pueden no salir en el listado |
| GLM | No hay listado documentado | La de fábrica |

- **Claude:** solo los alias (ni `default` ni ids `claude-…`). La etiqueta sale de `resolvedModel` («claude-opus-5-6» → «Opus 5.6»)
  porque `displayName` cambia de una sesión a otra. A un tercero **no** se le pregunta: su CLI repite los modelos del entorno.
- **Datos externos:** el id (hasta 80 caracteres de `[A-Za-z0-9._:-]`) llega al entorno y a los ajustes de la CLI, así que se
  descarta todo lo demás; etiquetas de 40 como máximo, sin `<` `>` ni caracteres de control; 40 modelos como máximo. Una lista
  vacía o rara devuelve la de fábrica.
- **Qué no sale de fuera:** `small_model`, `probe_model`, `compact_window` y el modelo por defecto (este solo cambia si la lista
  ya no lo tiene: pasa a ser el primero).
- **Imágenes:** lo que diga el proveedor; si calla, lo de fábrica; un modelo nuevo y sin dato no las ve. Los alias de Claude, todos.
- **Esfuerzos:** `Provider.model_efforts` guarda los de cada modelo y `efforts_for(model)` los cruza con los del proveedor (nunca
  entra `ultra` ni `persistent`). Sin dato o sin coincidencias, los del proveedor. El compositor recuerda el que eligió el usuario
  y muestra el más cercano al de por defecto si el modelo no lo admite. Con Claude, cambiar a un modelo que pide otro esfuerzo
  reconecta (el esfuerzo solo va al arrancar).
- **HTTP y la key:** la lee del llavero el hilo que pide la lista (`refresh`), la manda solo a la URL fija de su proveedor
  (Bearer; MiniMax, `X-Api-Key`), sin seguir redirecciones y con el TLS de `key_check.opener()`. `fetch` no lanza ni anota
  errores, así que ninguno puede repetirla. Respuesta de 1 MB como máximo. Se pide al conectar, si la guardada tiene más de 24 h y no
  se pidió ya en las últimas 24 h de esta ejecución (un fallo también cuenta). Sin timers. El hilo es *daemon*: cerrar la app no
  espera a un proveedor que no contesta.
- **Caché:** `~/.cache/claude-panel/models.json`, escritura atómica, sin keys. Se relee solo si el archivo cambió. La ventana y
  los puentes la cargan (`load`) **antes** de leer las preferencias: un modelo que solo está ahí no se pierde al arrancar.
- **En marcha:** el puente emite `models_changed(id, infos)`; la ventana descarta la de un proveedor que ya se dejó, combina y
  llama a `Composer.refresh_models`, que espera a que no haya lista abierta ni respuesta en curso. Al aplicarse, `update_provider`
  pone al día al puente sin reiniciar nada. Si el modelo elegido ya no está, se usa el de por defecto, con una nota, **sin escribir
  la preferencia**.

## Motor Codex (GPT)

GPT usa el CLI de Codex (`codex app-server`), que **instala el usuario**. La fase de API se comprobó con **Codex 0.177.4**
en macOS contra una API local. El flujo de cuenta usa los esquemas v2 de esa versión y tiene cobertura prevista con el
servidor falso. Queda pendiente validarlo con una cuenta real y en Linux (Fedora, KDE).

«GPT (ChatGPT)» (`gpt`) y «GPT (API key)» (`gpt-api`) son proveedores distintos del mismo motor. El cambio entre ellos
reinicia el cliente con su configuración y abre un chat nuevo.

```mermaid
flowchart LR
    win[ui/window.py] -->|"Provider.engine == codex"| bridge[core/codex_bridge.py]
    bridge -->|"config.toml en CODEX_HOME, entorno sin keys"| codex["codex app-server"]
    bridge <-->|"core/codex_client.py (JSON-RPC)"| codex
    codex -->|"auth.command"| helper[keyhelper.py]
    helper -->|get_key| sec[(llavero del sistema)]
    codex -->|"keyring OAuth"| sec
    codex --> api[(OpenAI)]
```

- **Encontrar Codex** (`system/codex_cli.py`): el del `PATH` o, si no, el de las carpetas habituales (Homebrew, `~/.local/bin`,
  `~/.npm-global/bin`, nvm). Con una versión menor que `MIN_VERSION` (0.177.4), o que no la dice, no se activa el proveedor ni
  arranca el chat, y el mensaje dice cómo instalarlo o actualizarlo. `codex --version` corre en un hilo y con un `CODEX_HOME`
  temporal (si no, escribe en `~/.codex`).
- **Elegir y retirar el puente** (`MainWindow._ensure_bridge`): importa `CodexBridge` o `ClaudeBridge` según el motor del proveedor,
  así que con Claude no se carga nada de Codex. `CodexBridge` tiene las mismas señales y métodos públicos (los que no aplican no
  hacen nada). Se crea suspendido. La ventana conecta las señales antes de llamar a `wake()` para que le llegue incluso un
  error inmediato, como que falte Codex. Al cambiar de motor, `_retire_bridge` desconecta sus señales y llama a `retire()`.
  El proceso se detiene en segundo plano y la ventana conserva el puente hasta que `stopped` es verdadero.
  Como `disconnect()` deja en cola las señales que ya se emitieron,
  cada manejador comprueba que la señal venga del puente actual (las de uso miran quién las manda; `memory_learned` sigue
  conectada para no perder lo aprendido del chat que se deja).
- **`CODEX_HOME` propio** (`config.CODEX_HOME`, `~/.local/state/claude-panel/codex`, permisos 0700): nunca `~/.codex`. En cada
  conexión el puente reescribe `config.toml` y borra `rules/` (una regla deja correr un comando sin preguntar).
- **`config.toml` endurecido** (`core/codex_config.py:config_toml`). Con lo de fábrica Codex hace cosas sin preguntar:

  | Ajuste | Por qué |
  |---|---|
  | `[projects."<sesión>"] trust_level = "untrusted"` (con los dos nombres si hay un enlace) | Sin la entrada, Codex la anota como `trusted` por su cuenta, y un proyecto de confianza carga sus reglas de `.codex/`. |
  | `features.unified_exec_tty = false` | Tras aprobar un shell interactivo, lo que se le escribe después corre sin preguntar. |
  | `features.view_image = false` | Lee cualquier imagen del disco sin preguntar. |
  | `agents.enabled = false`, `multi_agent`, `multi_agent_v2` | Sin subagentes. |
  | `apps`, `plugins`, `hooks`, `image_generation`, `tool_suggest`, `goals`, `sleep_tool`, `skill_mcp_dependency_install` apagados | Funciones que el panel no muestra ni puede aprobar. |
  | `features.shell_snapshot = false` | Escribe en `CODEX_HOME` lo que exporta el shell del usuario, keys incluidas. |
  | `shell_environment_policy.ignore_default_excludes = false` | De fábrica, el shell del agente recibe las variables con `KEY`, `TOKEN` o `SECRET`. |
  | `cli_auth_credentials_store = "ephemeral"` (API key) o `"keyring"` (suscripción) | De fábrica, la credencial queda en claro en `auth.json`. |
  | `web_search = "live"` | Decisión de Diego: la búsqueda la hace OpenAI en sus servidores y **no pasa por la tarjeta**. |
  | `default_tools_approval_mode = "prompt"` en cada servidor MCP | De fábrica, las herramientas que se dicen de solo lectura corren solas. Hoy no hay servidores. |

- **Preguntar siempre.** `thread/start` y `thread/resume` mandan `approvalPolicy: "untrusted"`, `approvalsReviewer: "user"` y
  `sandbox: "danger-full-access"` (la tarjeta es la barrera, como con Claude), **también en Bypass**: es el puente quien contesta
  cada petición según el modo, y así puede seguir denegando las rutas protegidas. Si la respuesta no dice `untrusted` y `user`, el
  puente cierra Codex y no sigue. Codex no admite ya `untrusted` en `config.toml` y lo trata como una política interna: al subir de
  versión hay que repetir las pruebas.
- **Cómo contesta el puente** (`CodexBridge._on_request`), en este orden:
  1. Lo que no sea del turno en curso (otro chat, otro Codex, tras «Detener») se deniega.
  2. **Rutas protegidas**, solo en los parches: `SESSION/.claude/` (salvo `skills/`), `SESSION/.mcp.json`, `CODEX_HOME`, el
     `CLAUDE_CONFIG_DIR` de Estrela y cualquier `.codex`. Se deniegan en todos los modos, con aviso en el chat, y se vuelven a mirar después de la tarjeta. Un parche que no dice
     qué archivos cambia se deniega. Los comandos de shell no pasan por aquí: decide la tarjeta (en Bypass, nadie).
  3. **Modo:** en Bypass, `accept`.
  4. Las reglas comunes de `core/permissions.py:decide` (las mismas que usa `ClaudeBridge`).
  5. Si hay que preguntar: en Plan se deniega, en Aceptar ediciones los parches pasan y el resto muestra la tarjeta.

  Nunca responde `acceptForSession` ni `acceptWithExecpolicyAmendment`. Escribir en un comando abierto, pedir permisos de red o de
  disco, las preguntas al usuario, las herramientas dinámicas que no sean `consultar_memoria` ([Memoria con GPT](#memoria-con-gpt))
  y cualquier petición desconocida se deniegan y se avisa. No hay modo
  Auto. La tarjeta de un comando enseña el guion (sin el `bash -lc` que lo envuelve) y la carpeta si no es la de la sesión.
- **La shell es la de la cuenta.** Codex no deja elegirla: en macOS es zsh, y `core/readonly.py` lee como bash, así que solo se
  aprueba solo lo de solo lectura si Codex usa `bash` o `sh`. **Con GPT en macOS hasta un `ls` muestra tarjeta.**
- **La key** (GPT por API): un proveedor propio de Codex con `auth.command` = el keyhelper (`providers.helper_argv`, con
  `timeout_ms` de 60 s por si el llavero está bloqueado). La credencial no se guarda (`ephemeral`) y el entorno de Codex
  (`codex_config.codex_env`) no lleva `OPENAI_API_KEY`, `CODEX_API_KEY`, `OPENAI_BASE_URL`, las variables del motor `claude` ni
  ninguna terminada en `_KEY`, `_TOKEN` o `_SECRET`. Sin key en el llavero el puente no arranca. Codex ejecuta el helper con un
  entorno mínimo: en Linux `keyhelper.py` rellena `DBUS_SESSION_BUS_ADDRESS` para llegar al llavero (sin probar en Fedora). El mismo
  límite que con Claude: un comando aprobado podría ejecutar el helper. La key se prueba con `GET /v1/models`, que no gasta saldo.
- **Cuenta de ChatGPT.** `system/codex_auth.py` usa el cliente de `CodexBridge`. `account/read` pide una actualización del
  token y solo habilita el chat si devuelve una cuenta de tipo `chatgpt`. El botón de inicio pide
  `account/login/start` con `type: chatgpt`. La ventana abre la URL HTTPS de OpenAI en el navegador predeterminado si ese
  `loginId` sigue activo. El éxito de `account/login/completed` se confirma con una nueva lectura de cuenta. Cancelar usa
  `account/login/cancel` y cerrar sesión usa `account/logout`, mediante el botón explícito de Ajustes. Codex guarda el
  ingreso en `keyring` bajo el `CODEX_HOME` de Estrela. La app detiene ese arranque si allí existe un `auth.json`.
- **Vigencia.** El puente comprueba cliente y generación antes de aceptar eventos de cuenta. La ventana vuelve a
  comprobar puente y generación antes de mostrar estados o abrir el navegador. Cada intento coteja su `loginId`.
  Un cambio de proveedor o el cierre del puente cancelan el ingreso pendiente y detienen el proceso. La caducidad o
  un cambio de usuario o espacio descartan el hilo y revocan sus permisos pendientes. El borrador se conserva y se
  puede volver a enviar tras el ingreso. Los fallos de cuenta y del navegador usan textos fijos.
  La ventana muestra los mensajes del usuario una vez por lote al comenzar el turno y conserva el texto y los adjuntos
  hasta que termina. Cada bloque de respuesta de Codex puede señalizar su propio inicio.
- **Chats.** El id de Codex es el `session_id`. GPT por API retoma el último con `thread/resume` al abrir la app.
  GPT con ChatGPT valida al titular en memoria cuando se reanuda tras una suspensión y conserva el hilo si coincide.
  Al abrir Estrela empieza un chat nuevo con ChatGPT, porque el titular del hilo anterior no se guarda en disco.
  Los mensajes anteriores aún no se muestran y los chats de GPT todavía no aparecen en el historial.
- **Detener** pide `turn/interrupt`; si falla o el turno no acaba en `STOP_DRAIN_S` (10 s), cierra Codex y el siguiente turno
  retoma el hilo.
- **Uso por API.** Los tokens llegan por `thread/tokenUsage/updated`: los del chat son la diferencia entre totales y el
  contexto es la entrada de la última petición sobre `modelContextWindow`.
- **Uso de ChatGPT.** `account/rateLimits/read` consulta el bucket `codex` cuando se confirma la cuenta.
  `account/rateLimits/updated` lo actualiza sin sondeo. `core/usage.py` reconoce 300 y 10 080 minutos, muestra el
  `usedPercent` directamente y usa `resetsAt` para el texto de cada ventana. Una ventana ausente queda sin datos.
  El chat funciona aunque falle la lectura de límites. Las barras se limpian al cambiar de cuenta, proveedor o cliente.
- **Instrucciones:** van como `developerInstructions`: quién es (GPT, de OpenAI), las de la app, el perfil de la memoria, las
  carpetas de nube, que en esta versión no hay herramientas del panel y que `consultar_memoria` se use solo si está entre sus
  herramientas (un chat empezado antes no la tiene).
- **Lo que falta:** el ojo y mirar la pantalla, las demás herramientas del panel (`mcp__panel__*`), las skills, los conectores
  MCP y el historial. Adjuntar, pegar y capturar está disponible en todos los modelos ofrecidos.

### Memoria con GPT

El mismo almacén y las mismas defensas que con Claude ([Memoria automática](#memoria-automática-del-usuario)).

**El repaso** (`core/codex_review.py`, sin SDK ni Qt; `memory_review.review` le pasa los chats del motor `codex`):

- Usa un `codex app-server` **propio y de corta vida**: el de la ventana se reinicia en cada chat nuevo y se suspende a los
  5 min, antes del repaso de los 10. Corre **uno a la vez en toda la app**, cierra su proceso siempre (fallo, tiempo agotado de
  120 s contando la espera de su turno, cancelación, `close`, `retire` y al salir, con `stop_reviews`) y en reposo no deja procesos ni timers.
  Al salir, `stop_reviews` solo espera lo que le sobre del plazo de cierre del puente (`CONNECT_WAIT_S` +
  `CLOSE_TIMEOUT_S`, 8 s): cerrar no tarda más por los repasos. Sin tiempo, los cancela igual sin esperar.
- El proveedor, la dirección, la credencial y `web_search="disabled"` van por `-c` (`codex_config.cli_overrides`), que gana a
  `config.toml`: el chat abierto puede reescribirlo para el otro GPT mientras tanto. El repaso **no escribe** `config.toml`.
  La key no va en argv ni en el entorno: `-c` solo nombra el keyhelper.
- **Titular (ChatGPT):** antes de leer o mandar nada, `account/read` tiene que dar la misma cuenta que tenía el chat (la que
  `CodexBridge.review_memory` toma en el momento de la llamada); si no se puede confirmar, se descarta. Va con
  `refreshToken: false`: el Codex del chat puede estar renovando el token y dos procesos a la vez pueden invalidar la sesión.
  **Riesgo que queda:** si el token ha caducado justo entonces, el propio Codex del repaso puede renovarlo al hacer su petición;
  desde la app no se puede impedir.
- Lee el chat con `thread/turns/list` en páginas de 5 turnos (con capturas, una página es una línea de varios MB). Solo cuentan
  las partes de tipo `text` de cada `userMessage`; el resumen de una compactación no sale en los items. Un chat que Codex ya no
  tiene («thread not loaded») se quita de pendientes.
- Pregunta en un hilo **aislado y efímero** (`isolatedDynamicTools`, `environments: []`, instrucciones propias, sandbox
  `read-only`): el modelo no recibe ninguna herramienta, ni el MCP, ni `AGENTS.md`, ni skills, y el hilo no se guarda. Si Codex
  no contesta `untrusted` y `user`, no se manda el turno. Cualquier petición del servidor se rechaza **sin tarjeta**, y una
  petición o un item que no sea `userMessage`, `reasoning` o `agentMessage` aborta el repaso sin aplicar nada.
- El aislamiento solo está comprobado en **Codex 0.179.0** (`REVIEW_MIN_VERSION`): con uno anterior no se repasa, y
  Ajustes › «Memoria automática» lo dice siempre que el proveedor es GPT. La versión se pregunta una vez por archivo
  (`codex_cli.cached_version`, por ruta y fecha; la comparte con el chat), no una por cada pendiente.
- **Si falla**, el chat queda sin leer. Con API key queda además pendiente para el siguiente arranque; uno de ChatGPT no, porque
  el titular no se guarda en disco (lo intenta el siguiente repaso del mismo chat). Al cerrar la app, el chat de `gpt-api`
  abierto queda pendiente y se repasa al arrancar, sea cual sea el proveedor activo.
- **Coste:** un proceso de ~100 a 140 MB durante unos segundos (medido en macOS contra una API falsa).

**`consultar_memoria`** es una herramienta dinámica (`dynamicTools`) que se declara en `thread/start`, solo con un Codex
**0.179.0** o más nuevo (con uno anterior el chat arranca sin ella, como antes de tenerla); `thread/resume` la
conserva y no admite añadirla a un hilo que no la tenía. Codex **no pide aprobación** para ellas: todo el permiso está en
`CodexBridge._consult_memory`, que pasa la llamada por `core/permissions.py:decide` como `mcp__panel__consultar_memoria` (sin
tarjeta con `auto_read_only`; en Plan sin ese ajuste se deniega) y vuelve a comprobar que el turno sigue vigente antes de
contestar. Nombre, descripción, esquema y respuestas son los de Claude (`core/tools.py`).

## Permisos

Lo que sigue es del motor `claude`; el de GPT está en [Motor Codex](#motor-codex-gpt). Las reglas que comparten los dos (solo lectura,
ojo, acciones, `crear_skill`) están en `core/permissions.py:decide`, sin SDK ni Qt.

El usuario elige el modo con el candado del compositor (`config.PERMISSION_MODES`):

| Modo | Qué pasa |
|---|---|
| Preguntar (`default`) | Todo lo no trivial muestra la tarjeta de permiso. Modo con el que arranca la app si no hay otro guardado. |
| Plan (`plan`) | Solo lee. Al terminar llama a `ExitPlanMode`; la tarjeta muestra el plan. Al aprobarlo, `_ask_permission` devuelve `setMode` al modo anterior y emite `mode_changed`. |
| Aceptar ediciones (`acceptEdits`) | Edita archivos sin preguntar; los comandos sí preguntan. |
| Auto (`auto`) | Un clasificador del CLI aprueba lo seguro y pregunta lo riesgoso. |
| Bypass (`bypassPermissions`) | Nada pregunta (el CLI ni llama a `can_use_tool`), salvo `crear_skill`; lo denegado en los ajustes de la sesión sigue denegado. El CLI solo lo acepta al arrancar: entrar reconecta con `resume`. Pide aceptar la advertencia y solo se recuerda si se marcó «Recordarlo al abrir la app». |

**Bypass recordado.** `BypassDialog` (`ui/components/bypass_dialog.py`) sale cada vez que se elige Bypass en el candado:
«Activar» está deshabilitado hasta marcar «Entiendo los riesgos y los acepto», y «Cancelar» no cambia nada. Con
«Recordarlo al abrir la app», `MainWindow.change_mode` guarda `permission_mode` y `bypass_accepted` (la fecha ISO); sin
ella borra `bypass_accepted` (también el de una vez anterior) y las preferencias conservan el modo guardado. Al arrancar, `core/prefs.py:startup_mode` devuelve
Bypass solo si están las dos cosas (si no, `default`): el bridge se crea ya en `bypassPermissions`, sin reconectar,
y el chat lo avisa con una nota la primera vez que se muestra.

Comandos de solo lectura: `_ask_permission` aprueba sin tarjeta los `Bash` que
`core/readonly.py:is_read_only` considera informativos (free, df, ps, journalctl, dnf list…).
Se apaga en Ajustes > Permisos. Decide en dos pasos y, ante cualquier duda, pregunta.

**1. La forma del comando.** Solo se juzgan comandos simples. Lo que no encaje en esta gramática pregunta,
sin intentar entenderlo:

- Fuera de comillas: letras y dígitos ASCII, espacio y `_ . / : = , @ % + - ~ * ?`. Nada más: ni
  tabuladores, ni saltos de línea, ni espacios duros.
- `'…'`: cualquier cosa sin salto de línea. `"…"`: sin `$`, comilla invertida, `\`, `!` ni salto de línea.
- Separadores: `|`, `;`, `&&`, `||`. Redirecciones, escritas así: `2>/dev/null`, `>/dev/null`, `2>&1`.
- `~` solo como `~` o `~/…`. `[` y `]` solo como las palabras de `[ … ]`.
- No hay variables, `$(…)`, bucles, condicionales, paréntesis, llaves, comentarios, `<`, `&` suelto ni
  asignaciones (salvo `LANG=`, `LC_*=`, `TZ=` y similares delante de un comando).

**2. Cada programa.** Los de `SAFE` solo leen; los demás tienen un validador que acepta formas conocidas
(`find` sin `-delete`, `systemctl status`, `sed` sin `-i`…).

- `git` pregunta siempre, en todas sus formas: la configuración de un repositorio ajeno puede ejecutar
  programas incluso con `git status` (`core.fsmonitor`) o con `git diff`, `show` y `log -p` (`textconv`).

- Un glob (`*`, `?`) pregunta en los programas que dependen de sus argumentos (un archivo llamado
  `-delete` sería una opción). En `ls`, `du` o `cat` pasa.
- `timeout` y `xargs` se juzgan por el comando que envuelven.
- `ping`, `dig` y `host` solo pasan hacia direcciones locales, resolvers públicos conocidos y una lista
  corta de nombres (`_KNOWN_HOSTS`, que incluye `_gateway`): un nombre inventado podría sacar datos por DNS.
- `test -v` pregunta: bash 5 ejecuta el `$(…)` de un subíndice, aunque esté entre comillas simples.
- `cd /ruta` solo se tiene en cuenta si es el primer comando y va antes de `&&` o `;`, para el script de
  RAM de la skill de diagnóstico.

### Fuzzer del clasificador

`scripts/fuzz-readonly.py` genera comandos al azar y ejecuta en el bash del sistema los que el
clasificador aprueba. Reporta dos cosas:

- `HOLE`: el comando creó, borró o cambió un archivo (falla un validador o la gramática).
- `MISREAD`: bash ejecutó algo distinto de lo que leyó el clasificador (falla la gramática, aunque esa vez
  no haya hecho daño). Para verlo, cambia cada programa por uno que solo anota sus argumentos.

Trabaja en una carpeta temporal, con un `PATH` de unos pocos programas inofensivos y sin salir de ella. No
corre como root. Solo usa la biblioteca estándar y no forma parte de `pytest`. En Fedora (bash 5), desde la
raíz del repo:

```bash
python3 scripts/fuzz-readonly.py                       # 50 000 comandos, unos minutos
python3 scripts/fuzz-readonly.py -n 500000 --seed 7    # más largo y con otros comandos
```

Termina con `0 holes, 0 misreads` (código de salida 0). Cada línea que liste es un fallo: añádelo como caso
a `tests/test_readonly.py` y haz que pregunte. Que no encuentre nada no demuestra que no haya fallos: solo
prueba lo que sabe generar (`WORDS`, `EDGES`), así que amplía esas listas al tocar el clasificador.

### En macOS

- **Shell:** la gramática está pensada y probada para bash, así que `ClaudeBridge._options` fija
  `CLAUDE_CODE_SHELL=/bin/bash` (el CLI usaría el zsh del usuario). Es el bash 3.2 del sistema y no lee
  `.zshrc` ni `.zprofile`: el `PATH` es el que herede la app.
- **Solo lectura:** con `config.PLATFORM == "macos"` se suman `sw_vers`, `vm_stat`, `system_profiler`,
  `mdfind`, `ioreg`, `md5`, `shasum` y, solo en sus formas de consulta, `defaults read`, `pmset -g`,
  `diskutil list|info`, `launchctl list|print`, `networksetup -get*|-list*`, `scutil --get`, `sysctl`
  sin `=`, `brew list|info|…`, `log show --last`, `softwareupdate -l`, `tmutil`, `sips -g`,
  `plutil -p` y otros (`_MACOS_CHECKS`). `top` exige `-l N` y `date` sigue las reglas de BSD (un
  argumento sin `+` cambia la hora salvo con `-j`). `osascript`, `open`, `killall` y `trash` preguntan
  siempre. En Linux estos programas no se aceptan.

Los demás cambios usan `client.set_permission_mode()` en vivo. Root siempre va por
`pkexec` (en macOS, `osascript … with administrator privileges`): aunque esté en Bypass, el sistema
pide la contraseña en su ventana.

### Ajustes de la sesión: denegados en todos los modos

La CLI carga `SESSION_DIR/.claude/` (ajustes con hooks, agentes, comandos) y `SESSION_DIR/.mcp.json` (servidores MCP), que
ejecutan comandos propios sin pasar por `_ask_permission`. Por eso hay un segundo hook `PreToolUse`,
`ClaudeBridge._protect_session` (matcher `Write|Edit|MultiEdit|NotebookEdit`), que **deniega** en todos los modos cualquier
escritura ahí, salvo en `.claude/skills/`. Deniega en vez de preguntar porque en Bypass la CLI no consulta `can_use_tool` y
en Auto y «Aceptar ediciones» aprueba las ediciones sola. La decisión es `core/workspace.py:is_protected_session_path`: sigue
enlaces, ignora mayúsculas, cuenta las rutas relativas desde la sesión y desde el `cwd` de la CLI, trata como protegido un
archivo de `skills/` con enlaces duros y deniega una ruta ilegible (un NUL). El hook no ve lo que escriba un comando de
`Bash`: ahí decide la tarjeta de permiso (en Auto decide el clasificador de la CLI y en Bypass no pregunta nadie).

Tampoco se puede escribir en el `CLAUDE_CONFIG_DIR` de Estrela (`config.CLAUDE_HOME`, entero): sus ajustes ejecutan comandos y
ahí están los chats y, en Linux, el inicio de sesión. Por eso el archivo de plan del modo Plan, que la CLI escribe con `Write`
y por defecto dentro de esa carpeta, va a `SESSION/plans/` (`plansDirectory` en `cli_settings`).

Leer es otra cosa: la carpeta personal es una carpeta de trabajo, así que la CLI lee sin tarjeta los archivos de `~/.claude` y
los de la carpeta de Estrela, incluidas las credenciales que haya en archivo (`.credentials.json`; comprobado con la CLI 2.1.357
y archivos falsos).

### Herramientas propias (`mcp__panel__*`)

`_options` registra el servidor `panel` (`mcp_servers`) con sus herramientas. No están en `allowed_tools`: el CLI
llama a `can_use_tool` también para las herramientas MCP, así que deciden en `_ask_permission`.

| Herramienta | Qué entrega | En `_ask_permission` |
|---|---|---|
| `mcp__panel__active_context` | Una línea: app, título y carpeta o URL | Pasa sin tarjeta como solo lectura (`auto_read_only`); con ese ajuste apagado, pregunta |
| `mcp__panel__look_at_screen` | Captura de la ventana activa o la pantalla (JPEG, 1568 px de lado como máximo) | Pasa sin tarjeta **solo** en modo acompañar (`companion`); si no, tarjeta «Estrela quiere ver tu escritorio» |
| `mcp__panel__consultar_memoria` | Lo que el panel recuerda del usuario (`core/memory.py`), opcionalmente de un `tema`; con la memoria apagada responde «memoria apagada». La única que también tiene GPT ([Memoria con GPT](#memoria-con-gpt)) | Pasa sin tarjeta como solo lectura (`auto_read_only`); con ese ajuste apagado, pregunta |
| `mcp__panel__crear_skill` | Escribe un `SKILL.md` propio del usuario en `~/.config/claude-panel/skills/` (nunca scripts) | **Siempre** una tarjeta, también en Auto y Bypass: el handler la pide con `ClaudeBridge.confirm` y `_ask_permission` la deja pasar para no duplicarla |
| `mcp__panel__type_text`, `press_keys`, `whatsapp_send` | Actúan en otras apps (`system/desktop_actions.py`); `whatsapp_send` devuelve además una captura de la ventana | **Siempre** una tarjeta con la frase de la acción («Enviar a Jimmy por WhatsApp: «…»»); ni el modo acompañar ni `auto_read_only` las aprueban. Pasan solas solo en Auto y Bypass |

En Auto y Bypass pasa como con cualquier herramienta: en Bypass nada pregunta y en Auto decide el clasificador del CLI.
Las tres de actuar son la excepción: `_ask_permission` las deja pasar en Auto y Bypass por sí mismo. Sin el permiso de
Accesibilidad (macOS) o sin `ydotool` activado (Linux) devuelven `is_error` con las instrucciones; macOS pide
Accesibilidad una vez por ejecución.

```mermaid
sequenceDiagram
    participant C as claude CLI
    participant B as ClaudeBridge (hilo asyncio)
    participant T as tools_server (mismo hilo)
    participant S as system/
    C->>B: can_use_tool(mcp__panel__look_at_screen)
    alt modo acompañar apagado
        B->>B: permission_requested y espera el clic
    end
    B-->>C: PermissionResultAllow / Deny
    C->>T: look_at_screen(scope)
    T->>S: screen_access, frontmost_window, capture.grab
    T-->>C: imagen y texto con la ventana
```

- **Modo acompañar:** el ojo de la cabecera (preferencia `companion`; solo un `true` lo enciende) pone
  `bridge.companion`. Además de aprobar la captura, `_turn` antepone a cada mensaje
  `[Contexto del escritorio, solo datos: …]` y emite `context_attached` para mostrarlo en el chat. No lo añade a
  los comandos `/…` y, si no puede obtenerlo, el mensaje sale igual.
- **Son datos, no instrucciones:** los títulos y direcciones los elige cualquiera. Los corchetes se cambian por
  paréntesis para que no puedan cerrar la marca, los resultados van rotulados como datos y el prompt del sistema lo dice.
  `history.py` quita la marca al listar y reabrir chats.
- **Tamaño:** el CLI devuelve la captura en una sola línea de JSON, así que `max_buffer_size` es de 32 MB (con el
  1 MB por defecto del SDK la sesión se rompe).
- **Permiso de macOS:** sin «Grabación de pantalla», `look_at_screen` devuelve un error con las instrucciones (y pide
  el permiso una vez por arranque) y `active_context` avisa de que no hay títulos.

### Quién pregunta

`ClaudeAgentOptions(can_use_tool=...)` no basta: Claude Code solo llama a `_ask_permission` cuando él mismo
iba a preguntar. Ejecuta por su cuenta lo que considera de solo lectura (`ls`, `cat`, `echo`, `find` y formas
de `git`) y, en «Aceptar ediciones», también cosas como `touch` dentro de las carpetas de trabajo. Por eso
`_options` registra un hook `PreToolUse` para `Bash` y `Monitor` (`ClaudeBridge._send_to_app`) que responde
`ask`: **todos los comandos** llegan a `_ask_permission`, donde decide `core/readonly.py`. En Auto y Bypass
el hook no hace nada. Las herramientas de lectura de archivos (`Read`, `Grep`, `Glob`) siguen sin preguntar
dentro de las carpetas de trabajo (la carpeta personal): lo decide el CLI.

Las herramientas propias de lectura y de crear skills siguen la misma regla: `consultar_memoria` cuenta como solo lectura
(`auto_read_only`) y `crear_skill` pregunta siempre, aunque el modo sea Auto o Bypass (en Bypass la CLI no llama a
`can_use_tool`, por eso su tarjeta la pide el propio handler). Ninguna está en `allowed_tools`.

`_ask_permission` crea un `Future`, emite `permission_requested` y
**espera**. Solo `answer_permission` lo resuelve. `_restart()` (nuevo chat, cambio de
esfuerzo o retomar una conversación) deniega lo que quedara pendiente.

## Servicios del sistema

La interfaz de `system/` es la misma; cada módulo elige según `config.PLATFORM` y, en Linux, según el escritorio
([Linux: distros y escritorios](#linux-distros-y-escritorios)). Solo Linux: `window_dbus.py`. Solo macOS:
`macos.py` (Objective-C con `ctypes`) y `single_instance.py`. Las acciones en otras apps (`desktop_actions.py`) van con un
`osascript` por acción en macOS y con `ydotool`, `wl-copy` y el backend del escritorio en Linux.

| Servicio | Linux | macOS |
|---|---|---|
| Captura de zona | KDE: `spectacle -b -n -r`; Hyprland: `slurp` y `grim -g`; GNOME y otros: portal | `screencapture -i -x` (necesita permiso de «Grabación de pantalla») |
| Ventana activa (`active_window.py`) | KDE: script residente de KWin `claude-panel-watch`; GNOME: la extensión (las dos avisan por D-Bus, `SetActiveWindow`); Hyprland: sus sockets; otros: no se sabe | `CGWindowListCopyWindowInfo` con `ctypes`; carpeta o URL con `osascript` |
| Captura sin preguntar (`capture.grab`) | KDE: `spectacle -b -n -f` y recorte de la ventana; Hyprland: `grim` con el rectángulo; GNOME y otros: portal y recorte (la ventana de Estrela se aparta antes: `ui/capture_cover.py`) | `screencapture -l` (la ventana) o `-m` (la pantalla principal) |
| Notificación | `notify-send` con «Abrir» | La del icono de la barra de menús (clic: abre la ventana); si macOS no la presenta o no hay `.app`, `osascript` (los textos van como argumentos, `on run argv`) |
| Iniciar sesión | La terminal del escritorio y luego las demás conocidas (`system/terminal.py`), con `CLAUDE_CONFIG_DIR` de Estrela; la app espera a que se cierre (con `kgx`, vigila la sesión) | Terminal.app con un `.command` en una carpeta temporal privada, que exporta `CLAUDE_CONFIG_DIR` (Terminal no hereda el entorno de la app); la app consulta `claude auth status` cada 3 s (máximo 5 min) |
| Abrir / ocultar | KDE: bandeja (minimiza; vuelve con `kwin_watch.show_script`) y `toggle.sh` (Meta+C: pid + KWin, sin pasar por la app). Resto: `hide()` / `show()` y el backend; `toggle.sh` lo pide por D-Bus | Icono de la barra de menús; una segunda ejecución alterna la primera |
| Posición de la ventana | KDE: D-Bus + KWin; GNOME: la extensión; Hyprland: sus sockets; otros en X11: la app; en Wayland sin backend, no se coloca | La app la coloca y la guarda (`window_size.place`) |
| Carpetas lentas | `/proc/self/mounts` | `mount`, `~/Library/CloudStorage/*` y `~/Library/Mobile Documents` |

El login de macOS termina cuando aparece la sesión (o cambia la cuenta, en «Cambiar de cuenta»), cuando
acaba el comando de Terminal (deja un archivo `done`) o a los 5 minutos.

### Barra de menús, instancia única y cierre

- **Icono** (`ui/components/tray.py`): el orbe de Estrela **a color** (la versión simplificada de 22 px; nunca una plantilla) en macOS y en Linux, y **siempre quieto**: un solo fotograma (`theme/orb.tray_rest`), también mientras la IA trabaja (cada cambio del icono cuesta ~6 ms de CPU a AppKit; sin timer). Clic: muestra
  la ventana, la trae al frente o, si ya está delante, la oculta. Clic derecho o Control + clic: el menú
  (abajo). Qt puede avisar del clic sin decir qué botón fue (macOS 27), así que se le pregunta al sistema
  (`system/macos.secondary_click`). No se usa `setContextMenu`: macOS lo abriría en cada clic. En macOS 27 el
  propio clic quita el teclado a la app unos milisegundos **antes** de avisar: por eso `toggle_window` cuenta como
  «delante» una ventana que lo perdió hace menos de `CLICK_TAKES_FOCUS_S` (si no, el clic nunca la ocultaba).
- **Menú nativo:** qué opciones hay y qué hace cada una lo dice `Tray` (un `QMenu` que Qt nunca muestra, con
  una señal por opción); `system/macos.popup_menu` lo pinta como `NSMenu` con `ctypes` y devuelve la elegida
  (un objeto de una clase creada en el momento recibe `picked:`, como en `on_reopen`). Orden: Abrir, Nuevo
  chat · Ajustes…, Buscar actualizaciones…, Abrir al iniciar sesión · Acerca de, Ayuda ▸ · Salir. «Buscar actualizaciones…» solo
  existe en la app empaquetada (gris si está mal colocada); «Abrir al iniciar sesión» está siempre. Tres cosas que no se deben cambiar
  sin probar con clics reales (ver [decisiones](decisiones.md)):
  - se abre **mientras** se atiende el clic, con `popUpContextMenu:withEvent:forView:` y una copia del evento
    colocada bajo el icono (así «pulsar, arrastrar y soltar» elige la opción correcta);
  - la copia se coloca donde está el puntero menos dónde se pulsó dentro del icono;
  - al cerrarse el menú se le devuelve al botón del icono el «soltar» que el menú se quedó. Sin eso el botón
    sigue esperándolo y la app **no puede ni salir**.
- **Devolver el foco:** al ocultar la ventana (icono, atajo, ✕ o `Cmd+W`) se oculta también la app
  (`macos.hide_app`, el «Ocultar» de macOS), que devuelve el teclado a la que estaba delante. La
  captura no lo hace: la ventana vuelve sola.
- **Cerrar:** la ✕ y `Cmd+W` solo ocultan. «Salir» y `Cmd+Q` cierran de verdad: `MainWindow.shutdown`
  (en `aboutToQuit`, porque una ventana oculta no recibe `closeEvent`) guarda la posición pendiente y
  apaga el CLI. Si no hay barra de menús disponible, la app se comporta como una normal.
- **Instancia única** (`system/single_instance.py`, solo macOS): un `QLocalServer` por usuario. La segunda
  ejecución manda «toggle» y sale antes de crear la `QApplication`, para no robar el foco a la primera.
- **Sin icono en el Dock:** política de activación de accesorio puesta con `ctypes` sobre el runtime de
  Objective-C (`system/macos.py`), sin dependencias nuevas.
- **Notificaciones:** macOS solo da centro de notificaciones a un proceso de un `.app`
  (`macos.can_post_notifications`) y, sin permiso de la persona, descarta el aviso sin dar error. Por eso
  se envía con `QSystemTrayIcon.showMessage` y a los 2 s se pregunta si se presentó
  (`macos.notification_presented`); si no, sale por `osascript`. No llames a `UNUserNotificationCenter`:
  Qt usa la API antigua y macOS no deja mezclarlas (rechaza los envíos y lo recuerda para ese identificador).
- **Captura:** la ventana se oculta (sin Dock no hay dónde minimizarla) y vuelve a su sitio.

### Instalación (`scripts/install/macos.sh`)

- Crea `venv` con un Python de `uv` (sin paquetes del sistema; PySide6 es dependencia solo en macOS) y
  `scripts/install/mac_setup.py` escribe las notas, los skills, el `.app` y el LaunchAgent.
- `~/Applications/Estrela.app` (`io.github.claudepanel`, `LSUIElement`): `Contents/MacOS/claude-panel`
  es un guion que ejecuta `Contents/MacOS/python`, una **copia** del Python de `uv` firmada en local, con
  `__PYVENV_LAUNCHER__` para que use el `venv` (Python quita la variable antes de lanzar nada). Con un
  guion que llamase al Python del `venv`, o con un enlace, macOS no lo reconocería como la app: sin
  identificador no hay notificaciones, y los permisos saldrían a nombre de Python.
- **PATH:** `config.mac_path` añade al final `~/.local/bin`, `/opt/homebrew/bin` y `/usr/local/bin`
  (una app abierta desde Finder o launchd solo trae las carpetas del sistema). Al final, para que un
  comando aprobado por su nombre siga siendo el del sistema.
- **Arranque:** LaunchAgent `io.github.claudepanel` con `--hidden` (solo el icono; si ya está abierta no
  hace nada), activado en una instalación nueva salvo con `--no-autostart`; registro en `~/Library/Logs/claude-panel.log`.
- **Abrirla otra vez** no crea otro proceso: macOS avisa al delegado de la app, que es el de Qt, así que
  `macos.on_reopen` sustituye su respuesta. Como activa la app antes de avisar, `MainWindow.reopen` solo
  oculta una ventana que ya tenía el foco de antes.

## Linux: distros y escritorios

**Familias:** Fedora, Debian/Ubuntu, Arch, openSUSE y derivadas con systemd (`system/distro.py`, `family` por `ID` e
`ID_LIKE`). **Escritorios:** KDE Plasma 6, GNOME 45 a 51, Hyprland y «otro».

> Nada de esto se ha probado en un Linux real: las pruebas usan dobles (Hyprland con sockets falsos, la extensión con
> `node`, el instalador con un `HOME` temporal y programas falsos). Lo que hay que mirar está en el [ROADMAP](../ROADMAP.md).

### Detección: un solo sitio

`system/desktop.py:detect(env)` es la única función de la app que mira `XDG_CURRENT_DESKTOP`: `kde`, `gnome`, `hyprland` u
`other`. Mira, en orden, los nombres de `XDG_CURRENT_DESKTOP`, `KDE_FULL_SESSION=true` (un KDE sin esa variable) y
`HYPRLAND_INSTANCE_SIGNATURE`. Plasma 5 (`KDE_SESSION_VERSION=5`) cuenta como «otro»: lo de KDE usa cosas de Plasma 6.
`dispatch.sh` y `toggle.sh` llevan la misma tabla en bash.

### Un backend por escritorio

`system/window_backend.py` define lo que la app le pide al escritorio sobre ventanas; la base es la de «otro».
`backend()` importa solo el módulo del escritorio detectado; macOS no importa ninguno. Trae widgets, así que `core/` no
puede importarlo al cargar (`desktop_actions` y `tools_server` lo importan dentro de la función). `missing` es lo que se
muestra en Ajustes › Ver y actuar (`SettingsView.show_desktop_limits`).

| | KDE (`backend_kde.py`) | GNOME (`backend_gnome.py`) | Hyprland (`backend_hyprland.py`) | Otro (base) |
|---|---|---|---|---|
| Ocultar | minimiza | `hide()` | `hide()` | `hide()` |
| Mostrar | script de KWin | `show()` y `ShowOwn` | `show()`, flotar, fijar y enfocar | `show()`; en X11, encima |
| Colocar | `toggle.sh` y KWin | `PlaceOwn` | petición al compositor | en X11 `move`; en Wayland, no |
| App de delante | script de KWin | la extensión | eventos del socket | no se sabe |
| Traer otra app | script de KWin | `Activate` | `focuswindow` | no |
| Taparse en una captura | opacidad | `CoverOwn` | las dos opacidades | se oculta |

KDE no cambia: mismos scripts, hilos y plazos; `backend_kde.py` solo los envuelve. Fuera de KDE, ocultar es `hide()` (no se
minimiza) y mostrar es `show()`, así que `--hidden` no muestra la ventana. Con bandeja, la ✕ oculta; sin ella, cierra la app.
Cerrarla desde el escritorio (Alt+F4, `killactive`) sale de la app, porque el chat ya está apagado. En Wayland sin nadie que la
suba (otro, o GNOME sin extensión), pedir una ventana visible sin foco la oculta y la vuelve a mostrar para que entre delante.

### GNOME: la extensión

`gnome-extension/estrela@claudepanel.github.io/` (sin interfaz; versiones declaradas 45 a 51). El instalador la copia a
`~/.local/share/gnome-shell/extensions/`, la activa y crea el atajo. **Hay que cerrar sesión una vez**: el Shell solo carga la
lista al arrancar.

- D-Bus: nombre `org.gnome.Shell`, ruta `/io/github/claudepanel/Shell`, interfaz `io.github.claudepanel.Shell`.
  Métodos: `Version() → u`, `ShowOwn()`, `HideOwn()`, `CoverOwn(b)`, `PlaceOwn(b, i, i)`, `Activate(s) → b`. Hacia la app:
  `SetActiveWindow(s)`, `SetPanelGeometry(s)` y `SavePosition(s)` de `io.github.claudepanel.Window`, con el mismo JSON que KWin.
- **Límites:** solo atiende al dueño del nombre `io.github.claudepanel` y solo vigila mientras ese nombre tiene dueño. No
  expone captura, teclado ni ejecución de nada. El control del nombre no autentica el programa: con Estrela cerrada, cualquier
  proceso del usuario podría tomarlo.
- Al bloquear la pantalla GNOME desactiva las extensiones; al volver, la ventana abierta vuelve a quedar encima sin moverse.
- Sin la extensión activa, GNOME se comporta como «otro» y Ajustes lo dice.

### Hyprland

`$XDG_RUNTIME_DIR/hypr/$HYPRLAND_INSTANCE_SIGNATURE/.socket.sock` (peticiones, cada una con plazo) y `.socket2.sock`
(eventos, sin sondeos). La sintaxis sale de `j/status` (`configProvider`); si no responde, de `j/version`: 0.57 o más es Lua.
**A Hyprland solo llegan direcciones `^0x[0-9a-f]+$`, enteros y plantillas fijas**: un `dispatch` puede ejecutar Lua, así que
nunca van títulos, clases ni nombres. El `pin` de la sintaxis antigua conmuta, por eso se lee antes `pinned`. Si no se
puede tapar con las dos opacidades (`opacity` y `opacity_inactive`), la ventana se oculta.

El instalador (`scripts/linux_desktop.py`) escribe `estrela.lua` o `estrela.conf` (regla de ventana flotante, atajo y
una línea de arranque `toggle.sh autostart`) y añade una línea que lo carga (`pcall(require, "estrela")` o `source =`),
con copia `.bak-estrela`. Si no puede saber qué configuración lee Hyprland, no toca nada y dice qué añadir.

### Atajos

GNOME e Hyprland: Super+C; si está ocupado (en Hyprland de fábrica cierra la ventana), Super+Shift+C si está libre; si no,
no se pisa nada y se explica. Una tecla que el usuario cambió se respeta al reinstalar. En «otro», el instalador da la orden
para que la creen en su escritorio.

### Capturas

KDE usa Spectacle como siempre. Hyprland: `slurp` y `grim -g`, con argumentos, nunca por el shell. GNOME y otros: el
portal `org.freedesktop.portal.Screenshot` (`system/portal.py`: `Registry.Register` y `Screenshot` por la misma conexión;
si el portal no conoce `Register`, se ignora). Se lee solo un `file://` local y **se borra**; si la respuesta no es 0, no
hay captura; una respuesta que llega cuando nadie la espera también se borra. Sin la geometría de la ventana activa no se
captura «la ventana»: nunca se sustituye por la pantalla entera.

### Iniciar sesión, escribir en otras apps y arranque

- **Login** (`system/terminal.py`): la terminal del escritorio y luego las demás conocidas. Las que entregan la orden a un
  proceso ya abierto reciben la carpeta de Estrela en la orden; `kgx` no espera a que termine, así que la app vigila la sesión
  como en macOS. Sin ninguna terminal, la app dice qué escribir.
- **Activar** (`desktop_actions.ACTIVATE_SCRIPT`, con `pkexec`): instala lo que falte con `dnf`, `apt-get`, `pacman` o
  `zypper`, de una lista fija. En una imagen atómica no instala: dice el `rpm-ostree install`. Con `ydotool` 0.1.x (sin
  `--socket-path`) o sin paquete, sale con un código propio y no deja el servicio; el resto de la app sigue.
- **`toggle.sh`:** la rama de KDE es la de siempre. Fuera de KDE pide `Command` por D-Bus con `busctl` (`toggle`,
  `new-chat`, `settings`, `quit`); si la app está viva y no responde en 5 s, sale 1 sin abrir otra. Comprobar y lanzar va
  bajo `flock` (`XDG_RUNTIME_DIR/claude-panel.lock`), para que dos arranques a la vez no abran dos; `autostart` no hace nada
  si la casilla está apagada.
- **CI:** el trabajo `distros` de `.github/workflows/ci.yml` instala y arranca sin pantalla en contenedores de Fedora, Debian,
  Ubuntu, Arch y Tumbleweed. No prueba ningún escritorio real.

## App empaquetada (.dmg)

La app de macOS también se reparte como `.dmg` sin firma de Apple (ni notarización; firmado con un certificado propio, ver más abajo): `scripts/build-dmg.sh` en local y
`.github/workflows/release.yml` en cada etiqueta `vX.Y.Z` (ver [publicar-version.md](publicar-version.md)). Solo
Apple silicon. Por qué PyInstaller y qué se descartó: [decisiones](decisiones.md).

- **Qué lleva:** `scripts/claude-panel.spec` (PyInstaller, modo carpeta) mete Python 3.12, PySide6, el SDK de
  Claude y `assets/` y `templates/`. Quita lo que la app no usa (WebEngine, 3D, multimedia, QML, PDF…, traducciones de Qt) y
  la copia del CLI que trae el SDK (`_bundled`, ~400 MB): el `claude` es el instalado aparte (`config.mac_path`). El
  `Info.plist` y el icono salen de `install/mac_setup.py` (`info_plist`, `make_icns`): mismo identificador
  `io.github.claudepanel` que el instalador. `build-dmg.sh` la firma con la identidad estable (`CLAUDE_PANEL_SIGN_IDENTITY` o «Claude Panel Self-Signed»; la crea `scripts/make-signing-cert.sh`) o, si no existe, ad hoc (`codesign --force --deep -s -`) y avisa; la prueba con `--self-test` y
  crea el `.dmg` (`hdiutil`, con el enlace a Aplicaciones) y su `.sha256`. El nombre visible es **Estrela** (`bundle.APP_NAME`); el `.dmg` lleva
  `Estrela.app` y, además, un enlace simbólico **oculto** `Claude Panel.app -> Estrela.app` (`make_dmg` de `build-dmg.sh` lo marca con `chflags -h hidden` en un volumen editable y luego convierte la imagen: `hdiutil create -srcfolder` pierde esa marca): las versiones
  instaladas antes del cambio de nombre buscan `Claude Panel.app` dentro del `.dmg` (`updater.stage`), y `ditto` sigue el enlace de la
  línea de órdenes. El nombre de los assets (`claude-panel-X.Y.Z-arm64.dmg`) no cambia por lo mismo.
- **Firma:** macOS recuerda los permisos (Grabación de pantalla, Accesibilidad) por el requisito designado de la firma.
  Con la firma ad hoc es el `cdhash` del build y cambia en cada versión; con el certificado autofirmado de
  `scripts/make-signing-cert.sh` es `identifier "io.github.claudepanel" and certificate leaf = H"…"` y no cambia. El
  certificado vive fuera del repo (`~/.config/claude-panel/signing/`); en el flujo de Release entra como los secretos
  `MACOS_SIGN_P12` y `MACOS_SIGN_PASSWORD`, en un llavero temporal que se borra al final (`if: always()`). Sin
  ellos todo sigue funcionando con firma ad hoc y un aviso. Pasos y comprobación: [publicar-version.md](publicar-version.md#firma-estable).
  `system/updater.py` no mira la firma (comprueba SHA-256, identificador y versión).
- **Rutas:** `config.FROZEN` (`sys.frozen`); empaquetada, `config.ROOT` es `Contents/Frameworks` (`sys._MEIPASS`) y
  ahí viven `assets/` y `templates/` (las skills, `SKILLS_DIR`). `config.APP_BUNDLE` es el `.app` (solo empaquetada, en macOS).
  Los datos del usuario no se mueven: siguen fuera de la app. El código no puede dar por hecho que `ROOT` es el repo ni que
  hay `.git`, y lo que solo existe en la app empaquetada (primer arranque, actualizaciones) cuelga de `if config.APP_BUNDLE`.
- **Versión:** una sola fuente, `pyproject.toml`. `core/version.py` la lee de ahí desde el repositorio y, empaquetada,
  del `Info.plist` (PyInstaller no lleva `importlib.metadata` de nuestro paquete). `config.VERSION`.
- **`--self-test`** (`selftest.py`): importa todos los módulos, abre los recursos (icono, plantilla, skills, TLS),
  construye la ventana sin mostrarla y sale con 0 (`self-test OK X.Y.Z`). No escribe en los datos del usuario. Se corre
  tras construir y en el flujo de publicación.
- **Primer arranque** (`system/first_run.py`, antes de crear la ventana): hace lo que el instalador. Crea `SESSION/CLAUDE.md`
  solo si falta (`system/session_notes.py`, el mismo código que el script) y, la primera vez, escribe el LaunchAgent
  (`system/login_item.py`) y guarda `start_at_login`. Con el interruptor activo reescribe el LaunchAgent en cada arranque
  (por si moviste la app). El estado de la casilla es el de `login_item.is_enabled()`, no el de la preferencia, que solo
  recuerda la intención (con `false` no se vuelve a activar). Las skills se enlazan en cada conexión (`link_skills`). Nunca pisa notas ni preferencias.
- **Abrir al iniciar sesión (las dos plataformas, `system/login_item.py`):** la casilla está en *Ajustes > Inicio*
  (`LoginSection`; en la app empaquetada, en *Ajustes > Aplicación*) y en el menú de la bandeja o de la barra de menús, y su
  estado se lee siempre del disco (`is_enabled()`). Un error al escribir se muestra y la casilla vuelve a como está. `config` importa `login_item`, así que
  `login_item` importa `config` solo dentro de las funciones. Por defecto
  **desactivado** en Linux (nadie crea la entrada salvo el usuario; `scripts/install/linux.sh` solo apunta una ya existente a la
  ruta nueva, sin activarla, y `uninstall/linux.sh` la borra); en la app empaquetada de macOS lo activa `first_run`. Linux:
  `~/.config/autostart/claude-panel.desktop` con `Exec=<repo>/scripts/toggle.sh hidden`, que arranca la app como el atajo (en
  KDE, con el script de KWin y el archivo de pid, para que luego Meta+C la encuentre) con `--hidden` y no hace nada si ya corre.
  `--hidden` deja la ventana minimizada en KDE y sin mostrar en el resto. Hyprland no procesa `autostart` sin `uwsm`: su
  archivo propio lanza `toggle.sh autostart`, que hace algo solo si la casilla está marcada. macOS desde el repo: el LaunchAgent abre la `~/Applications/Estrela.app` del instalador; sin una
  `.app` nuestra la casilla sale apagada y el tooltip dice por qué. Ahí `scripts/install.sh` lo **activa** en una instalación
  nueva (`--no-autostart` lo evita, y al actualizar se respeta lo elegido). **Por probar en un inicio de sesión real** (las pruebas cubren
  el archivo, `toggle.sh hidden` con una app falsa y la ventana, no el arranque de KDE).
- **Mal colocada** (`system/bundle.py: is_misplaced`): desde un volumen de solo lectura (el `.dmg` montado) o con
  *App Translocation* (macOS la ejecuta aislada) la ruta no será la misma la próxima vez. La app avisa «Mueve Estrela a
  Aplicaciones», no escribe el LaunchAgent y no ofrece actualizar.
- **Qt:** PyInstaller apunta Qt a sus plugins con `QT_PLUGIN_PATH` y `QML2_IMPORT_PATH`; `app.py` los quita de su entorno
  una vez que Qt los leyó, para que no los hereden los comandos de Claude.

### Actualizaciones (solo la app empaquetada)

`core/updates.py` (puro, sin Qt) decide; `system/updater.py` (`Updater`, `QNetworkAccessManager`) habla con la red y con
macOS; `ui/app_updates.py` (`UpdateFlow`) une al `Updater` con `ui/components/app_section.py` y el punto del icono de Ajustes.

1. **Buscar:** `GET https://api.github.com/repos/iPapiDiego/claude-panel/releases/latest`, una vez al día (se reintenta cada hora
   mientras no haya respuesta) y con «Buscar actualizaciones». Solo lleva `User-Agent: claude-panel/<versión>`, sin cookies ni datos de la
   persona. `newer_release` ignora borradores, prereleases, versiones iguales o más viejas y Releases sin el `.dmg` y su `.sha256`;
   un 404 es «no hay Releases». Una búsqueda automática que falla no avisa de nada. El repo se llama
   `iPapiDiego/estrela` desde el 2026-12-12: se sigue preguntando con el nombre viejo, porque GitHub redirige la API, pero las URLs de dentro
   del Release llevan el nuevo. Por eso `core/updates.py` acepta los dos nombres (desde la 1.5.1) y ningún otro.
2. **Descargar:** solo URLs de `github.com/iPapiDiego/claude-panel/releases/download/` o
   `github.com/iPapiDiego/estrela/releases/download/`, con el `.dmg` y su `.sha256` del mismo repo (nombre exacto
   `claude-panel-X.Y.Z-arm64.dmg`, que no cambia; la página del Release también puede ser de cualquiera de los dos); las
   redirecciones solo a `github.com`, `api.github.com` y `*.githubusercontent.com` por https.
   Primero el `.sha256`, luego el `.dmg` en `~/.cache/claude-panel/updates`. **Si el SHA-256 no coincide**, se borra
   y se avisa, sin instalar nada.
3. **Preparar** (en un hilo): `hdiutil attach -nobrowse -readonly`, `ditto` de la app (`Estrela.app` o, en un `.dmg` anterior al cambio de nombre, `Claude Panel.app`: `updater._app_in`) a una carpeta oculta **junto a la app actual**
   (mismo volumen, así cambiarlas es un renombrado), comprobar que su `CFBundleIdentifier` es el nuestro, que la versión es la anunciada
   y que `codesign --verify --deep --strict` pasa, y `hdiutil detach`.
4. **Cambiar** (`Updater.apply`): si Claude está respondiendo, espera a que termine. Un script `/bin/sh` temporal (0700), lanzado en su propia
   sesión para que launchd no lo mate con la app, espera a que la app termine, renombra la vieja a `.old`, pone la nueva y la abre con `open`
   (`reopen`: `show`; `hidden`, con `open -g … --args --hidden`; o `none`, sin abrirla).
   Si algo falla, devuelve la vieja y la abre del mismo modo. Antes de salir, la app cierra el CLI por el camino normal (`aboutToQuit` → `shutdown`).
5. **Sin permiso de escritura** en la carpeta de la app: abre la página del Release en el navegador.

**Automáticas** (pref `auto_update`, desactivada por defecto; casilla en Ajustes > Aplicación). Con ella, una versión
encontrada se descarga y prepara en silencio (pasos 2 y 3; solo si la carpeta se puede escribir; un fallo va al registro,
sin avisos, y se reintenta con la búsqueda del día siguiente). Ya preparada:

- **Al «Salir» o `Cmd+Q`** (`MainWindow.quit_app` → `UpdateFlow.install_on_quit`): cambia sin reabrir. Cerrar sesión o
  apagar la Mac no pasa por ahí, para no cortar el cambio a medias.
- **Oculta y sin nada pendiente** durante `IDLE_INSTALL_S` (3 min; se mira cada 30 s **solo mientras hay una actualización
  silenciosa esperando**: con nada preparado, ese temporizador está parado): ventana y «Acerca de» ocultas,
  Claude sin trabajar y sin borrador en la caja (se perdería). Cambia y reabre oculta.
- **A la vista:** no interrumpe; «Lista para instalar: versión X» y «Actualizar».

Al aplicar cualquier actualización se guarda `updated_from`; al arrancar, si la versión es mayor que esa, sale la
notificación «Estrela se actualizó a X.Y.Z» (si hubo vuelta atrás, no).

**Gatekeeper:** el `.dmg` que baja la app no lleva el atributo `com.apple.quarantine` (solo lo ponen los programas que lo piden con
`LSFileQuarantineEnabled`, y el `Info.plist` no lo tiene), así que la app nueva abre sin el aviso de la primera vez. Se comprobó en
una Mac. Para probar sin GitHub, `CLAUDE_PANEL_UPDATE_URL` solo se respeta si apunta a localhost
(ver [publicar-version.md](publicar-version.md)).

## Acerca de, ayuda y registros

- `core/about.py` (puro, sin Qt): nombre, autor, URLs (a partir de `updates.REPOSITORY`), `info(...)` con las versiones,
  `as_text` para copiar, `issue_url` (el *issue* relleno) y `release_notes_url`. El *issue* es público: solo lleva
  sistema y versiones; de `claude --version` solo se conserva el número del principio, así que nunca viaja una ruta.
- `system/host.system_name()` («macOS 27.2», «Fedora 43 · KDE Plasma») y `ClaudeAuth.version()` (`claude --version`
  con `QProcess`, sin bloquear).
- `ui/help_actions.Help` es lo que hacen el menú del icono y la sección «Acerca de» de Ajustes (las dos plataformas).
- **`config.LOG_FILE`:** macOS `~/Library/Logs/claude-panel.log` (la misma ruta del LaunchAgent,
  `login_item.log_path`); Linux `$XDG_RUNTIME_DIR/claude-panel.log`, donde escribe `scripts/toggle.sh`. La app
  empaquetada redirige ahí su salida al arrancar (`system/logs.redirect_output`) si no la lee una terminal; antes
  recorta el archivo a la mitad si pasa de 1 MB, sin renombrarlo (launchd puede tenerlo abierto).

## Instalar y desinstalar

```
scripts/install.sh, uninstall.sh     detectan el sistema (con dispatch.sh) y hacen exec de:
scripts/install/{linux,macos}.sh     + install/mac_setup.py
scripts/uninstall/{linux,macos}.sh
```

- **Despachador:** `uname -s`. En Linux reconoce la familia por `ID` o `ID_LIKE` de `/etc/os-release` (fedora, debian, arch,
  suse); NixOS, Alpine, Devuan, Artix y lo que no sea ninguna no toca nada (`--force` lo intenta). Dice el escritorio que
  detecta, con la misma tabla que `system/desktop.py`. Valida las opciones de cada sistema. Debe funcionar con el bash 3.2 de macOS: lo que necesita bash 4 está en `install/linux.sh`, que ese
  bash nunca lee. `CLAUDE_PANEL_OS_RELEASE` cambia la ruta de `os-release`, solo para las pruebas.
- **Instalar en Linux:** el instalador **nunca ejecuta `sudo` ni un gestor de paquetes**: imprime la orden exacta de la
  familia (`rpm-ostree install` en las atómicas) y se para. Requisitos: `uv` y Claude Code; en KDE, además `qdbus` de Qt 6,
  `spectacle` y `kwriteconfig6` (sin este último para antes de crear nada). `grim`, `slurp`, `ydotool` y `wl-clipboard` son
  opcionales. En Fedora con `python3-pyside6`, el `venv` usa el del sistema; en el resto, y en Fedora sin el paquete,
  PySide6 de PyPI con un Python 3.12 a 3.14 de `uv`, y dice qué librerías de Qt faltan. Fuera de KDE no toca KWin ni
  Plasma: instala el lanzador y llama a `scripts/linux_desktop.py` (GNOME o Hyprland).
- **Desinstalar en Linux:** cierra la app, borra el lanzador, sus dos iconos, el arranque automático, el atajo Meta+C, la
  regla de KWin (el grupo con `wmclass=claude-panel`, también de `General/Order` y `General/rules`; copia en
  `kwinrulesrc.bak-claude-uninstall`), lo de GNOME y Hyprland (`linux_desktop.py gnome-remove` / `hypr-remove`) y el
  `venv`. Decide por lo que hay en disco, no por el escritorio de la sesión. El icono de la barra de Plasma se quita a mano.
- **Regla de KWin al instalar (Linux):** KWin 6 solo lee las reglas que están en `General/rules` (y `count`); un grupo suelto
  en `kwinrulesrc` no existe para él. El instalador crea el grupo con `wmclass=claude-panel`. Plasma 6.8 guarda la lista en
  `General/Order`: al añadir un id une `rules` y `Order` (una regla que falte se borraría), escribe la lista en `rules`,
  en `Order` si ya existía, y en `count`. Si el grupo ya estaba pero KWin no lo leía (instalaciones
  anteriores), lo añade (`regla reparada`), con copia en `kwinrulesrc.bak-claude`, y pide `reconfigure` a KWin. Comprobarlo:
  `kreadconfig6 --file kwinrulesrc --group General --key rules` debe listar el id del grupo.
  La regla busca además el título exacto de la ventana (`bundle.APP_NAME`): todas las ventanas de la app comparten
  `wmclass` y en Wayland solo el título separa la principal de sus diálogos, así que ningún diálogo puede titularse igual.
  Las reglas nuestras de la 1.0.0 o anteriores (descripción «Ventanita Claude (chat)», título `Claude`) pasan al nombre
  nuevo al actualizar (`regla actualizada`); las del usuario y un título que haya cambiado a mano no se tocan.
- **GPU en Linux:** si `lspci` no encuentra ninguna, el resumen del sistema dice «desconocida» y el instalador sigue.
- Los dos desinstaladores conservan las notas, preferencias, skills, memoria, caché y las keys del llavero salvo con
  `--purge-data` (que borra también las keys, con el código de la app y antes de quitar el `venv`), y nunca tocan
  `~/.claude`. Los chats y el inicio de sesión de Estrela están en su carpeta de estado (`claude/`): se conservan y se purgan
  con ella (en macOS la sesión queda en el llavero). Lo nuevo que instale un sistema hay que quitarlo también en su desinstalador.

## Notas de la sesión

`templates/session-CLAUDE.<sistema>.md` se copia a `SESSION/CLAUDE.md` sustituyendo `{NAME}`, `{SYSTEM}` y
`{SESSION}` (ruta absoluta de la sesión; con ella el script de RAM pasa sin pedir permiso); la de Linux además `{HOW}`,
`{WHERE}`, `{POLKIT}` y `{SKILLS}`, según el escritorio y la distro. Las notas que ya existen no se tocan, pero el
prompt de sistema dice la distro y el escritorio reales en cada arranque (`config.system_prompt_append`). En Linux lo hace
`scripts/install/linux.sh`; en macOS, `scripts/install/mac_setup.py` (que llama `install/macos.sh`). Ninguno pisa una
nota existente.

Quién es la asistente va al principio de lo que se añade al prompt de sistema (`core/providers.py:identity_prompt`, lo
compone `ClaudeBridge._options`): se llama Estrela aunque el prompt de la CLI o una nota de sesión antigua le den otro
nombre (por eso esas notas no se migran), y si le preguntan qué hay detrás nombra al proveedor activo, sin negarlo y sin
nombrar el modelo, que puede cambiar a mitad del chat.

## Acceso, skills y conectores

- `permissions.additionalDirectories` de los ajustes en línea: la carpeta personal y las bibliotecas de Steam fuera de ella
  (`core/workspace.py:extra_dirs`, lee `libraryfolders.vdf`). Da acceso a sus archivos y nada más: `add_dirs` (`--add-dir`)
  cargaba además las skills, comandos y agentes del `.claude/` de cada carpeta, o sea los de Claude Code.
- Montajes de nube o red (Google Drive con rclone, sshfs, NFS, SMB) se detectan con
  `read_remote_mounts` (ver la tabla de arriba). El prompt le dice a Claude que los ignore
  salvo que el usuario los pida: no se bloquean, solo son lentos.
- Skills propias del usuario (`core/skills.py`): una carpeta con su `SKILL.md` por skill en `~/.config/claude-panel/skills/`
  (`config.USER_SKILLS_DIR`, igual en los dos sistemas), máximo 15 y sin scripts. Se agregan desde Ajustes (carpeta, con un
  aviso que sale por encima del panel) o las crea Claude con `crear_skill`. Ajustes lista **todas** las propias, también las de
  otro sistema (apuntan «Solo Linux: aquí no se usa» y no se enlazan). `link_skills` enlaza en la sesión las de este sistema que
  no estén apagadas (preferencia `skills_disabled`); con el mismo nombre gana la de serie. Se relinkea al cambiar algo.
- Skills: `setting_sources=["project"]` carga `SESSION/.claude/skills`, una carpeta que gestiona la app (marcada con `.claude-panel-managed`) con un enlace por skill: las de `templates/skills/common/` y las de `templates/skills/<config.PLATFORM>/` (`linux` o `macos`). En Linux, las de `core/workspace.py:SKILL_REQUIRES` (una tabla fija: `kde-plasma`, `gnome`, `hyprland` y los paquetes de cada familia) solo se enlazan con el escritorio o la distro que les toca (`link_skills(..., tags=)`), y Ajustes › Skills solo lista esas de fábrica (misma regla: `builtin_skill_folders` y `skill_tags`); sus nombres siguen reservados en todos. Si esa carpeta no tiene la marca, es del usuario y no se toca. No se usa `skills="all"`: el SDK metería `Skill` en `allowed_tools` y se aprobaría sin preguntar.
- MCP: la sesión ve los conectores de la cuenta de claude.ai con la que se entró en Estrela. Los de
  `claude mcp add --scope user` son de Claude Code y no se cargan (`setting_sources` sin `user`). Ajustes los lista con
  `get_mcp_status()`.

## Estrela separada de Claude Code

Regla (Diego, 2026-12-23): los chats, la memoria y las skills de Estrela no se comparten con Claude Code, en ninguna
dirección. Con GPT ya va aparte (`CODEX_HOME` propio). Con el motor `claude`, `core/providers.py:cli_settings` es el
`settings` en línea (`--settings`) de todas las CLI que arranca la app, la del chat y la del repaso de memoria, con todos
los proveedores:

| Ajuste | Qué deja fuera |
|---|---|
| `disableBundledSkills: true` | Las skills y workflows de fábrica de Claude Code (`code-review`, `loop`, `dataviz`, `claude-api`…). Las de `.claude/skills` de la sesión (las de Estrela y las del usuario) siguen. Existe desde la CLI 2.1.169; una anterior lo ignora. |
| `skillOverrides: {"plugin-authoring": "off"}` | La skill de fábrica que el ajuste anterior deja a la vista del modelo (comprobado con la CLI 2.1.357). |
| `autoMemoryEnabled: false` | La memoria automática de Claude Code (`projects/…/memory`): ni la lee ni la escribe. La memoria de Estrela (`core/memory.py`) no cambia. |
| `env.CLAUDE_CODE_DISABLE_AUTO_MEMORY: "1"` | Lo mismo, contra la variable a `0`. |
| `claudeMdExcludes` | `~/.claude/**` y los `CLAUDE.md`, `CLAUDE.local.md`, `AGENTS.md`, `.claude/CLAUDE.md`, `.claude/AGENTS.md` y `.claude/rules/**` de todas las carpetas por encima de la sesión (y, en el repaso, de la suya), donde están y como se enlazan. `AGENTS.md` porque, sin un `CLAUDE.md` que cargar, la CLI lee ese. Los de la sesión siguen. |
| `permissions.additionalDirectories` | (solo el chat) En vez de `add_dirs`: acceso a la carpeta personal sin cargar sus skills, comandos ni agentes. No añade ninguna regla de permiso. |
| `cleanupPeriodDays: 3650` | De fábrica la CLI borra los chats de más de 30 días. |
| `plansDirectory: "plans"` | El plan del modo Plan se escribe en la sesión y no dentro de la carpeta de Estrela, que está protegida. |

- Los ajustes en línea ganan a `.claude/settings.json` de la sesión y al shell del usuario; solo los de una organización
  (`managed-settings`) van por encima.
- **La memoria necesita las dos cosas:** `CLAUDE_CODE_DISABLE_AUTO_MEMORY=0`, exportada en el shell o puesta en el `env` del
  `settings.json` de la sesión, gana a `autoMemoryEnabled: false` (comprobado con la CLI 2.1.357). Solo el `env` en línea
  gana a las dos. Va ahí y no en `options.env`. El `Bash` de la sesión hereda la variable: un `claude` que se arranque
  desde él tampoco usa la memoria automática.
- En `claudeMdExcludes`, un paréntesis, corchete o llave de la ruta va como `?`: con la ruta tal cual la CLI los lee como
  patrón y carga el archivo, y la barra invertida no los escapa (comprobado con la CLI 2.1.357).
- **`.mcp.json` de carpetas de arriba:** la CLI arranca sin tarjeta los servidores del `.mcp.json` de cualquier carpeta por
  encima de la de trabajo (`~`, `~/.local`…). En cada conexión, `core/workspace.py:mcp_servers_above` lee esos archivos (sin
  ejecutar nada) y el chat pone sus nombres en `disabledMcpjsonServers`, menos los que defina el de la sesión; siguen el
  servidor `panel`, los conectores de claude.ai y el `.mcp.json` de la sesión. Medido con la CLI 2.1.357: no usa un archivo
  que no es JSON, de más de 2 MiB, sin permiso o que no es un archivo normal, así que no aportan nombres. Uno de más de 4 MiB,
  demasiado anidado o con un fallo de lectura no se puede saber qué trae: esa conexión va con `strict_mcp_config` (solo
  `panel`). El repaso de memoria siempre usa `strict_mcp_config`.
- Los comandos propios de la CLI (`/init`, `/doctor`…) se pueden seguir escribiendo, pero el modelo no los ve como skills.
- Comprobación real sin mandar nada a un modelo (`tests/test_isolation.py`, con `CLAUDE_PANEL_REAL_CLI=1`): con
  `CLAUDE_CONFIG_DIR` temporal, `get_server_info` no lista las de fábrica y `get_context_usage` enseña solo skills de la
  sesión y ninguna memoria `AutoMem`, aunque el `settings.json` de la sesión intente volver a encenderlo todo.

### Carpeta propia: chats e inicio de sesión

`app.main` llama a `core/claude_home.py:prepare()` antes de crear la ventana (y después de comprobar que no hay otra abierta);
importar el paquete no hace nada.

- Pone `CLAUDE_CONFIG_DIR` = `config.CLAUDE_HOME` (`~/.local/state/claude-panel/claude`, 0700) en el entorno del **proceso**,
  pisando la del shell: el SDK busca el historial (`list_sessions`, `get_session_messages`) mirando `os.environ`, no
  `options.env`. La heredan todas las CLI (chat, repaso, `claude auth`). Quita `CLAUDE_SECURESTORAGE_CONFIG_DIR`, que haría
  compartir el inicio de sesión, y `CLAUDE_CODE_OAUTH_TOKEN`, que haría entrar a Estrela con la cuenta del shell (el
  `.command` de macOS hace `unset` de las dos, y `provider_env` deja el token vacío).
- **Los comandos del agente no van en la carpeta de Estrela.** `prepare()` escribe `claude/bash-env.sh` y pone su ruta en
  `CLAUDE_ENV_FILE`: la CLI lo ejecuta antes de cada comando de `Bash` y `Monitor`, en el mismo shell (comprobado con bash y
  zsh). Devuelve `CLAUDE_CONFIG_DIR` y `CLAUDE_SECURESTORAGE_CONFIG_DIR` a lo que exportaba el shell del usuario, o las
  quita: un `claude` lanzado desde ahí es el de Claude Code. El permiso se sigue pidiendo sobre el comando original. El agente
  no puede escribir el guion (está en la carpeta protegida) y el `CLAUDE_ENV_FILE` del usuario no se encadena. Un
  `settings.json` de la sesión con `env.CLAUDE_ENV_FILE` (solo lo puede escribir el usuario) ganaría. El shell de GPT recibe
  lo mismo por `codex_config.codex_env`.
- Si no lo tiene, escribe en la carpeta un `settings.json` con `cleanupPeriodDays: 3650`. Las sesiones de la app no lo leen
  (`setting_sources` sin `user`; les llega en línea), pero un `claude` que corra con esta carpeta sin esos ajustes borraría
  los chats de más de 30 días (comprobado con la CLI 2.1.357 y chats falsos).
- El inicio de sesión es propio: en Linux, `.credentials.json` en la carpeta; en macOS, una entrada del llavero que depende de
  ella. Cerrar sesión o cambiar de cuenta en Estrela no toca Claude Code. `LoginCard` explica por qué lo pide hasta la primera
  vez que hay sesión (preferencia `own_login_done`). Límite: un ingreso de Anthropic Console sin API key lo guarda la CLI en
  `~/.config/anthropic`, compartido entre carpetas.
- **Copia de los chats** (`migrate_chats`): `<id>.jsonl` y `<id>/` de la carpeta de la sesión, desde el `CLAUDE_CONFIG_DIR` que
  traiga el shell o, si no hay (o es la propia, al reiniciarse desde sí misma), `~/.claude`. Cada uno a un temporal y
  renombrado; conserva las fechas; no sobrescribe, no copia `memory/`, no sigue enlaces y solo lee los originales. La marca
  `claude/.migrated` se deja solo si todo salió bien; si falla, la app abre igual, el chat lo dice, no olvida el último chat y
  lo reintenta en el siguiente arranque. Un proceso copia a la vez (`flock` en `claude/.migrating`, que el sistema suelta si
  muere): otro espera como mucho 5 s y lo deja para la próxima, sin borrar ni marcar. El temporal toma su nombre con un
  enlace duro (una carpeta, con `rename`), que no pisa nada que haya aparecido entretanto.
  Borrar la marca hace que vuelva a copiar lo que falte. Se hace una vez, antes de la ventana: con 200 MB de chats falsos en un
  Mac M5 (APFS), la copia tarda 80 ms (el arranque hasta crear la ventana pasa de 70 a 150 ms esa única vez; después, 0,1 ms).
  En Linux no se midió.

## Datos

| Qué | Dónde |
|---|---|
| Código | repo (`~/.local/share/claude-panel`) |
| Directorio de la sesión y su `CLAUDE.md` | `~/.local/state/claude-panel/session/` |
| Historial, ajustes e inicio de sesión del motor `claude` (`CLAUDE_CONFIG_DIR`, [carpeta propia](#carpeta-propia-chats-e-inicio-de-sesión)) | `~/.local/state/claude-panel/claude/`; los chats, en `projects/-home-<usuario>--local-state-claude-panel-session/` (macOS: `-Users-<usuario>-…`) |
| `CODEX_HOME` de GPT (`config.toml` e hilos de Codex) | `~/.local/state/claude-panel/codex/` (`config.CODEX_HOME`; nunca `~/.codex`) |
| Preferencias | `~/.config/claude-panel/prefs.json` (`skills_disabled`, `memory_enabled`, `provider`, `provider_model:<id>`…; nunca una key) |
| Keys de los proveedores | el llavero del sistema (servicio `claude-panel`, una entrada por proveedor); nunca un archivo |
| Último chat de la app (se reabre al arrancar) | `~/.local/state/claude-panel/last_session` (`config.LAST_SESSION_FILE`) |
| Con qué proveedor es cada chat | `~/.local/state/claude-panel/chat_providers.json` (`config.CHAT_PROVIDERS_FILE`) |
| Skills propias del usuario | `~/.config/claude-panel/skills/<nombre>/SKILL.md` (`config.USER_SKILLS_DIR`) |
| Lo que el instalador pone fuera del repo en GNOME y Hyprland | `~/.local/share/gnome-shell/extensions/estrela@claudepanel.github.io/`; `~/.config/hypr/estrela.lua` o `estrela.conf` y una línea en la configuración (copia `.bak-estrela`) |
| Lo que el panel aprende del usuario | `~/.config/claude-panel/memory/memoria.json` (`config.MEMORY_DIR`): datos, contadores, chats ya repasados y pendientes |
| Sesión del repaso de memoria (sin historial) | `~/.cache/claude-panel/memory-review/` |
| SVG para QSS | `~/.cache/claude-panel/` |
| Última lista de modelos de cada proveedor (sin keys) | `~/.cache/claude-panel/models.json` ([Lista de modelos al día](#lista-de-modelos-al-día)) |
| Log (`config.LOG_FILE`) | `$XDG_RUNTIME_DIR/claude-panel.log` (macOS: `~/Library/Logs/claude-panel.log`) |

## Ventana

- Sin marco (`FramelessWindowHint`) y fondo translúcido. La "tarjeta" lleva un margen
  de `SHADOW` px que sirve para la sombra y para redimensionar
  (`startSystemResize`; en macOS, a mano). La cabecera mueve la ventana (`startSystemMove`).
- Linux (KDE; el resto, en [Linux: distros y escritorios](#linux-distros-y-escritorios)): en Wayland una app no puede colocarse sola. `toggle.sh` carga un script KWin
  residente (`claude-panel-dock`) que, al aparecer la ventana, la pone donde la dejó el
  usuario (`window_pos` en preferencias) o, si no hay posición o ya no cae en ninguna
  pantalla, arriba a la derecha. Al terminar de moverla o estirarla, el script llama por
  D-Bus a `io.github.claudepanel` `/Window` `SavePosition("x,y")` (`system/window_dbus.py`)
  y la app la guarda. El ancho mínimo es el preset Compacto (420 px lógicos).
- Regla KWin (`~/.config/kwinrulesrc`, wmclass `claude-panel`): siempre encima y fuera de
  la barra de tareas y del paginador.
- macOS: la app se coloca sola. Se abre donde la dejaste (`window_pos`) si su cabecera aún cae en una
  pantalla; si no, arriba a la derecha, bajo la barra de menús, en la pantalla del puntero. Queda siempre
  encima (`WindowStaysOnTopHint`, como la regla KWin) y mantiene el borde derecho al cambiar de ancho.
  Se estira por el margen a mano (`window_size.drag_resize` + `setGeometry`), porque `startSystemResize`
  no hace nada en macOS; `macos.own_the_edges` quita las zonas de redimensionado propias del sistema (se
  quedaban con las esquinas) y evita que los clics atraviesen el margen transparente. **Un tamaño por fotograma:** el ratón solo deja su
  último punto (`ui/components/edge_stretch.py`), que el reloj común aplica en su siguiente tick; al soltar se aplica siempre, así que el
  tamaño final es el del ratón. El arrastre también termina si se pierde la suelta (un movimiento sin botón), si la ventana pierde el foco,
  se oculta, se minimiza o empieza el vuelo de cierre, y el reloj queda libre.
- **Mientras se estira, la app no elige el tamaño** (Linux y macOS): `_fit_size` (el chat que crece, el tope de alto de la pantalla) queda
  pendiente y `_hand_done` lo hace al soltar. En Linux estira KWin y la app no ve la suelta: cuenta como terminado con su aviso por D-Bus
  o, si no llega, tras `SAVE_DELAY_MS` sin tamaños nuevos. Antes, al estirar más allá del alto máximo, cada paso cambiaba dos veces de
  tamaño.

## Mientras Claude trabaja

- `ClaudeBridge.activity` avisa en cuanto empieza un bloque de razonamiento («Pensando») o una
  herramienta (`content_block_start`), antes de que llegue texto. La ventana lo muestra en
  `ActivityIndicator` junto con `tool_used` y las tarjetas de permiso.
- El compositor no se bloquea: se puede escribir, pegar y adjuntar. Lo que se envía mientras
  Claude responde queda en `MainWindow._queue` (se ve en `QueueBar`) y, al terminar el turno
  (o al detenerlo), se manda todo junto como un solo mensaje, como hace Claude Code.
- Con la caja vacía, el botón de enviar es ⏹ (detener). Modelo, esfuerzo y permisos sí se
  bloquean, porque cambiarlos reinicia o reconfigura la sesión.

