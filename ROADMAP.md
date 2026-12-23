# Roadmap de mejoras

Lista de mejoras planeadas para claude-panel, ordenadas por prioridad. Está pensada
para que un agente las aplique **una por una**.

## Cómo usar este archivo (agentes)

1. Lee antes `CLAUDE.md`, `docs/arquitectura.md` y `docs/agregar-funcion.md`.
2. Toma **la primera tarea sin marcar** de la fase actual, salvo que el usuario elija otra.
3. Cada tarea es un commit (o varios pequeños) con Conventional Commits, pero **solo cuando el usuario pida commitear**: nunca commit ni push por tu cuenta.
4. Antes de marcarla como hecha: `ruff check`, `ruff format`, `pytest` en verde, la app
   reiniciada y una captura de pantalla revisada.
5. Marca `[x]`, añade la fecha y documenta los componentes nuevos en `docs/componentes.md`.

## Reglas que ninguna tarea puede romper

- **Permisos:** las herramientas nuevas pasan por `can_use_tool`, igual que las de
  Claude Code. El modo de permisos lo elige el usuario (candado del compositor); la app
  arranca en `default`, salvo un Bypass que el usuario aceptó recordar en su advertencia.
  No metas herramientas propias en `allowed_tools`. `tests/test_bridge_permissions.py` debe seguir pasando.
- **Root con pkexec:** si algo necesita root, se ejecuta con `pkexec` y KDE pide la
  contraseña en su ventana. Nunca `sudo`, nunca guardar ni pedir contraseñas.
- **Capas:** `core/` no importa QtWidgets, `ui/` no habla con el SDK y los comandos del
  sistema van en `system/`.
- **Dos PCs:** laptop Intel (12 GB) y PC de juegos con GPU dedicada. Todo debe funcionar en
  ambas. Lo específico de una (GPU, modo juego) se detecta y se oculta si no aplica.
- Código en inglés. Interfaz y documentación en español.
- **Dos sistemas:** todo debe funcionar en Linux (Fedora, Debian/Ubuntu, Arch y openSUSE, con KDE, GNOME, Hyprland u otro
  escritorio) y en macOS. Lo de cada uno va en `system/`,
  `scripts/` y `templates/`, elegido por `config.PLATFORM`. En macOS, root con la ventana nativa
  (`osascript … with administrator privileges`), nunca `sudo`.

## Base técnica común: herramientas propias (MCP en proceso)

Las fases 1 y 2 usan herramientas propias, y la base **ya existe** (desde la 0.7.0 y la 0.8.0): no crees un segundo
servidor.

- `core/tools_server.py` define las herramientas `@tool` del servidor MCP «panel» (`mcp__panel__<nombre>`); las registra
  `ClaudeBridge._options`.
- `system/desktop_actions.py` tiene las funciones que ejecutan comandos en el sistema (testeables con los programas falsos
  de `tests/conftest.py`). Lo nuevo de R1 y R2 va ahí o en otro módulo de `system/`, con su rama de macOS.
- Los textos de la tarjeta y de las notas van en `core/tools.py` (`_VERBS`, `describe_tool`), los permisos en
  `ClaudeBridge._ask_permission` y cada herramienta se nombra en `CLAUDE.md` (`tests/test_docs.py` lo comprueba).

---

## Versión 1.8.0 · GPT (publicada el 2026-12-15)

### [ ] Fase 1: GPT por API key con Codex (publicada; falta probarla)
- Motor Codex (`codex app-server`, lo instala el usuario; versión mínima 0.177.4) junto al de Claude: `core/codex_bridge.py`,
  `codex_client.py`, `codex_config.py`, `permissions.py` (reglas comunes) y `system/codex_cli.py`.
- Proveedor «GPT (API key)» con `CODEX_HOME` propio, configuración endurecida, key solo en el llavero y todas las aprobaciones
  contestadas por el puente (rutas protegidas también en Bypass).
- Detalle en `docs/arquitectura.md` («Motor Codex») y `docs/decisiones.md`. Notas en `docs/notas-version/1.8.0.md` y versión subida en `pyproject.toml`;
  publicada con la etiqueta `v1.8.0`.

### [ ] Por probar
- Una cuenta real de OpenAI: turnos, catálogo de modelos tras la key, búsqueda web, imágenes y si una key restringida sin permiso
  para listar modelos sale como «no es válida».
- La app real en macOS (aspecto incluido) y `brew install --cask codex`.
- Controles del compositor en una fila con nombres largos y resaltado de sus listas. Verificado en macOS. Pendiente la revisión en la app real en Fedora con KDE Wayland.
- Linux (Fedora, KDE): Codex y su sandbox (`bwrap`), el llavero desde el keyhelper (KWallet, `DBUS_SESSION_BUS_ADDRESS`), que con
  bash lo de solo lectura pase sin tarjeta y que no queden procesos.

### [ ] Fase 2: suscripción de ChatGPT (implementada; pendiente de validar)
- `gpt` usa el ingreso de ChatGPT desde Ajustes, guardado por Codex en el llavero de Estrela. El panel muestra el plan y
  las ventanas de 5 h y semana del bucket de Codex cuando hay datos.
- Pasaron las pruebas automatizadas y el CI local. Se revisaron las capturas y se midió el consumo con una cuenta
  simulada en macOS. Los resultados están en [PLAN.md](PLAN.md).
- Falta probar en la app instalada en macOS y Fedora el acceso con una cuenta real, la persistencia en el llavero,
  los límites, el consumo y el cierre de sesión. En Fedora hay que comprobar la integración con KWallet.

### [ ] Fase 3: lo que GPT todavía no tiene
- Las herramientas del panel por MCP (stdio): el ojo, mirar la pantalla, actuar en otras apps y `crear_skill`; y las skills.
- El historial (`thread/list`), con los mensajes al retomar.
- [x] La memoria (2026-12-23, versión 1.9.0): el repaso de los chats de GPT con Codex y `consultar_memoria`. El repaso pide
  Codex 0.179.0. Falta probarla con una cuenta real (ChatGPT y API) y en Fedora, incluidos el llavero desde el proceso del
  repaso y que no queden procesos.

### [ ] Mejoras
- Solo lectura sin tarjeta también con zsh (macOS): hoy con GPT hasta un `ls` pregunta. `core/readonly.py` lee como bash.

---

## Lista de modelos al día (2026-12-23, versión 1.9.0)

- [x] El selector muestra los modelos que ofrece cada proveedor (`core/model_catalog.py`): CLI de Claude, `model/list` de Codex y
  el listado HTTP de DeepSeek, Kimi y MiniMax, con caché y la lista de fábrica de respaldo. Detalle en `docs/arquitectura.md`.
- [ ] Por probar (solo con cuentas y keys reales): la forma de las respuestas de DeepSeek, Kimi y MiniMax y que pedirlas no cueste
  saldo; los alias que da Claude por suscripción; el catálogo de GPT con una cuenta de ChatGPT; la app real en macOS y Fedora.
- [ ] GPT: volver a pedir la lista al iniciar sesión con ChatGPT (hoy llega en la siguiente conexión).
- [ ] GLM: no documenta un listado de modelos.

---

## Estrela separada de Claude Code (2026-12-23, versión 1.9.0)

- [x] Sin las skills de fábrica ni la memoria automática de Claude Code.
- [x] Carpeta propia (`core/claude_home.py`): chats, ajustes e inicio de sesión aparte; los chats anteriores se copian; sin el
  `CLAUDE.md`, las rules, las skills ni los agentes del usuario.
- [x] Sin los `.mcp.json` ni `AGENTS.md` de carpetas por encima de la sesión; los comandos del agente usan la carpeta de Claude
  Code; una sola copia de chats a la vez; el chat dice si la copia falló o si se retiró el modelo elegido.
- [ ] Por probar en la app real: que los conectores de claude.ai siguen con un `~/.mcp.json` presente, y en Fedora `flock`, el
  guion con zsh y la tarjeta de inicio de sesión con letra grande.
- [ ] Por probar en la app real, en macOS y en Fedora: iniciar sesión desde la tarjeta (Terminal y Konsole), un turno, retomar y
  compactar un chat copiado, los conectores, el modo Plan, el modo Auto y que no aparezca nada nuevo en `~/.claude`. En Fedora,
  además, los permisos de `.credentials.json`.
- [ ] El agente puede leer sin tarjeta los archivos de la carpeta personal, también las credenciales en archivo de `~/.claude` y de
  la carpeta de Estrela. Decidir si se deniega.

---

## Linux en las distros y escritorios populares (2026-12-23, versión 1.9.0)

### [x] Hecho en el código (probado solo con dobles en macOS)
- Instalador y desinstalador para las familias Fedora, Debian/Ubuntu, Arch y openSUSE; nunca usan `sudo`.
- KDE (sin cambios), GNOME 45 a 51 (extensión propia en `gnome-extension/`), Hyprland (sintaxis Lua y antigua) y «otro».
- Atajo con Super+Shift+C de respaldo, capturas (Spectacle, `slurp` y `grim`, portal), login según la terminal, «Activar» por
  gestor de paquetes, skills y notas según distro y escritorio, y trabajo de CI `distros`.

### [ ] **Pendiente de probar en Linux real** (nada de lo anterior se ha probado allí)
- [ ] Instalar y desinstalar en cada familia y en una Fedora atómica; las librerías de Qt que avisa que faltan y los
  nombres de paquete. Lanzar el trabajo de CI `distros` (aún no se ha corrido).
- [ ] KDE Plasma 6 (que nada haya cambiado) y Plasma 5 como «otro».
- [ ] GNOME: la extensión tras volver a entrar, el atajo (Super+C y Super+Shift+C), la ventana encima tras bloquear y
  desbloquear, traer una app al frente, captura por el portal (permiso y que no quede archivo), sin AppIndicator, y sin
  extensión pedir la ventana con ella detrás.
- [ ] Hyprland (Lua y antigua): la regla flotante, la línea `hl.on` de arranque, dos arranques a la vez con `uwsm`, los
  atajos, la captura con el panel sin foco (no debe salir) y Alt+F4 o `killactive` (la app sale del todo).
- [ ] Otros escritorios, en X11 (colocar y quedarse encima) y en Wayland.
- [ ] Iniciar sesión con cada terminal (que no lo dé por terminado al abrirla), `kgx` con una Consola abierta y sin ella,
  y `ptyxis`.
- [ ] «Activar» en cada distro, también con `ydotool` 0.1.x (`ydotoold --help` sin comprobar).
- [ ] Portal: detener con el diálogo abierto y aceptar después (no queda archivo en Imágenes).
- [ ] macOS con la app real: «Iniciar sesión» (se reorganizó el código, mismo comportamiento en pruebas).
- [ ] Medir CPU y RAM en reposo, trabajando y oculta en Linux.

### [ ] Por decidir o pulir
- Con `kgx`, la tarjeta de inicio de sesión dice que conecta al cerrar la terminal; en realidad conecta al ver la sesión.
- En «otro» escritorio, WhatsApp abre el navegador y no puede ver la ventana.

---

## Fase 0 · macOS (prioridad alta)

Un solo repo y una sola rama: lo de cada sistema va en `system/`, `scripts/` y `templates/`,
elegido por `config.PLATFORM`. Plan completo y decisiones: `docs/decisiones.md`.
Programa un agente (Sonnet) y revisa otro; cada tarea se marca `[x]` al aprobarse en revisión.

### [x] M1. Skills separadas por sistema (2026-12-07, revisada)
- `templates/skills/common/` (organizar-documentos), `linux/` (kde-plasma, fedora-paquetes,
  juegos, protondb, diagnostico) y `macos/` (macos-ajustes, homebrew, diagnostico).
- `link_skills` crea `SESSION/.claude/skills/` como carpeta gestionada con un enlace por skill
  (común + plataforma). Migra el enlace viejo; no toca una carpeta propia del usuario.
- Plantilla de sesión y `SYSTEM_PROMPT_APPEND` por sistema.
- **Criterios:** en Linux la sesión ve las mismas 6 skills que antes; pruebas de migración.

### [x] M2. Permisos en macOS (misma filosofía) (2026-12-07, revisada)
- Root con la ventana nativa de macOS (`osascript … with administrator privileges`); nunca `sudo`.
- Clasificador de solo lectura: comandos de macOS (`sw_vers`, `vm_stat`, `defaults read`,
  `brew list`…) y sus escrituras siempre preguntan; variantes BSD; bash forzado o reglas de zsh.
- **Criterios:** `tests/test_bridge_permissions.py` y todas las pruebas actuales siguen pasando.

### [x] M2b. Gramática estricta para la aprobación automática (2026-12-07, revisada)
- Solo se aprueban solos los comandos de forma simple (palabras, comillas simples, pipes, `;`, `&&`,
  `2>/dev/null`). Variables, `$(…)`, bucles, comentarios y caracteres raros preguntan siempre.
- **Por qué:** cada diferencia entre el lector hecho a mano y bash fue un hueco (tres rondas).

### [x] M3. Servicios del sistema en macOS (2026-12-07, revisada)
- Captura con `screencapture -i`, notificaciones desde la barra de menús, login en Terminal.app,
  montajes de nube (`~/Library/CloudStorage`) y Steam de Mac, fuente serif de respaldo.

### [x] M4. Ventana e icono en la barra de menús (2026-12-07, revisada)
- `QSystemTrayIcon`: clic abre u oculta; menú Abrir, Nuevo chat, Salir. La ventana se coloca y
  recuerda su posición sola. Instancia única con `QLocalSocket`. Linux no cambia.

### [x] M5. Instalación en macOS (2026-12-07, revisada)
- `scripts/install-mac.sh` (venv con PySide6 de pip, LaunchAgent al iniciar sesión, cómo poner un
  atajo con Atajos o Raycast) y sección en el README. Sustituido por M7: hoy es `scripts/install.sh`.

### [x] M6. CI, hooks y documentación (2026-12-07, revisada)
- CI también en `macos-latest`; hooks de `.claude/` portables (`stat` de BSD); docs actualizados.

### [x] M7. Un solo instalador que detecta el sistema (2026-12-07, revisada)
- `scripts/install.sh` y `scripts/uninstall.sh` sirven en Fedora y en macOS (despachador en bash 3.2); lo de
  cada sistema está en `scripts/install/` y `scripts/uninstall/`. Actualizar es `git pull && scripts/install.sh`.
- Desinstalador de Linux, que no existía.
- **Criterios:** en otro Linux no se toca nada; probado de verdad en macOS y en Fedora.

### [x] M8. App de macOS en un .dmg, con actualización de un clic (2026-12-07, revisada)
- `scripts/build-dmg.sh` (PyInstaller, firma ad hoc, solo arm64) y `.github/workflows/release.yml`: al subir una etiqueta
  `vX.Y.Z`, GitHub construye `claude-panel-X.Y.Z-arm64.dmg` y su `.sha256` y publica el Release (`docs/publicar-version.md`).
- La app empaquetada prepara sola sus notas y skills, ofrece «Abrir al iniciar sesión» en Ajustes, avisa si no está en
  Aplicaciones y se actualiza desde los Releases (aviso, «Actualizar», SHA-256, cambio con vuelta atrás).
- Arreglos de Linux del instalador: la regla de KWin 6 (`General/rules` y `count`) y `lspci` sin GPU.
- **Criterios:** probado en una Mac: construir, instalar el `.dmg`, actualizar de 0.4.0 a 0.4.1 con un servidor local, SHA-256
  malo rechazado, sin aviso de Gatekeeper al reabrir; no se publicó nada en GitHub. Falta ver el primer `Release` real.

### [x] M9a. «Salir» y el resto del menú del icono, en un menú nativo de macOS (2026-12-08, revisada)
- El `QMenu` de Qt no recibía «pulsar, arrastrar y soltar» y salía en la pantalla principal; ahora es un `NSMenu`
  (`system/macos.popup_menu`).
- **Criterios:** con la app empaquetada, clic derecho, Ctrl+clic y arrastrar cierran con «Salir», al frente o no; `Cmd+Q` sigue.

### [x] M9b. Menú completo (2026-12-08, revisada)
- Abrir, Nuevo chat · Ajustes…, Buscar actualizaciones…, Abrir al iniciar sesión · Acerca de, Ayuda ▸ · Salir.
- **Criterios:** las dos opciones de la app empaquetada no salen desde el repositorio; la marca de arranque va con la de Ajustes.

### [x] M9c. Acerca de y ayuda (Fedora y macOS) (2026-12-08, revisada)
- `core/about.py`, diálogo, sección en Ajustes, «Reportar un problema», «Notas de la versión», «Abrir registros»,
  `config.LOG_FILE`, `LICENSE` (MIT).
- **Criterios:** el *issue* no lleva datos personales; la app empaquetada siempre escribe su registro.

### [x] M9d. Actualizar automáticamente (app empaquetada) (2026-12-08, revisada)
- Casilla desactivada por defecto; descarga en silencio; instala al «Salir» o estando oculta y sin trabajo; avisa al
  arrancar la versión nueva.
- **Criterios:** probado con el servidor local; la vuelta atrás sigue funcionando.

### [x] M9e. Versión 0.6.0 (2026-12-08, revisada)
- Falta que el usuario pruebe el `.dmg` y la actualización desde 0.5.1.

---

## Fase V · Ver la pantalla (0.7.0) · hecha (2026-12-08)

Claude sabe qué app tienes delante y puede mirarla sin que pegues capturas. No hay grabación ni captura
continua: nada se captura sin un mensaje tuyo o una petición de Claude. En Fedora KDE (Wayland) y en macOS.

### [x] V1. Capa de plataforma: ventana activa y captura sin interacción (2026-12-08)
- `system/active_window.py`, `system/kwin_watch.py`, `SetActiveWindow` en `system/window_dbus.py` y
  `grab`/`crop_rect` en `system/capture.py`.
- **Criterios:** el panel nunca cuenta como la ventana de delante; si la ventana no se puede saber, no se captura la
  pantalla en su lugar. Falta probar en Fedora (KWin, D-Bus y Spectacle van simulados) y, en macOS, con el permiso de
  «Grabación de pantalla» concedido.

### [x] V2. Herramientas para Claude (2026-12-08)
- `core/tools_server.py` con `active_context` y `look_at_screen(scope)` (`mcp__panel__*`); permisos y
  `companion` en `core/bridge.py`; textos en `core/tools.py` y `config.system_prompt_append`.
- **Criterios:** `look_at_screen` muestra la tarjeta con el modo acompañar apagado; `allowed_tools == []` y el
  matcher `"Bash|Monitor"` no cambian. Comprobado en macOS con el CLI real (ventana y captura simuladas). Falta
  probar una captura de verdad con el permiso concedido, y Fedora.

### [x] V3. Modo acompañar en la interfaz (2026-12-08)
- Ojo en la cabecera (se recuerda en la preferencia `companion`), nota con el contexto enviado, sección «Ver la
  pantalla» en Ajustes (macOS) y `NSScreenCaptureUsageDescription` en el `Info.plist`.
- **Criterios:** con el ojo encendido cada mensaje lleva el contexto y se ve qué se envió. Aspecto comprobado en
  macOS (offscreen y app real desde el repositorio). Falta probarlo con el permiso de «Grabación de pantalla»
  concedido, el `.app` instalado y Fedora.

### [x] V4. Documentación y versión 0.7.0 (2026-12-08)
- `docs/`, `README.md` («Claude ve tu pantalla»), `CLAUDE.md`, la skill `macos-ajustes` y `pyproject.toml` en 0.7.0.
- De la revisión: «Abrir Ajustes» pide antes el permiso, y un mensaje que aún no salió se descarta al cambiar de
  conversación.
- En Fedora, la captura de «ventana activa» se recorta de la pantalla y el panel salía si la tapaba: resuelto en X2
  (se aparta durante la captura). Falta verlo en Fedora real.

### [x] V5. Permiso global recordado (Bypass) (2026-12-08; sale en la 0.8.0)
- Advertencia propia (`ui/components/bypass_dialog.py`) con casilla obligatoria y «Recordarlo al abrir la app»;
  `core/prefs.py:startup_mode` restaura Bypass solo con `bypass_accepted`, y el chat lo avisa al abrir.
- **Criterios:** probado con pruebas y capturas offscreen. Falta probarlo en la app instalada (macOS) y en Fedora.
- No se publicó una 0.7.1: V5 sale junto con la fase W, en la 0.8.0.

---

## Fase W · Agente en el escritorio (0.8.0)

Claude actúa en las apps, y los permisos de macOS dejan de perderse al actualizar. Incluye V5 (Bypass recordado,
arriba): preguntaba a cada paso. Todo sale junto en la 0.8.0.

### [x] X1. Acciones en las apps (macOS y Linux) (2026-12-09)
- `system/desktop_actions.py` (comandos puros por plataforma y las corrutinas que los ejecutan) y las herramientas
  `type_text`, `press_keys` y `whatsapp_send` del servidor «panel». macOS: un `osascript` por acción, con espera
  de 2 s como máximo comprobando que la app está al frente; Linux: `ydotool`, `wl-copy`/`wl-paste` y un script de
  KWin de un solo uso (`kwin_watch.run_once`). Una tarjeta por acción en «Preguntar»; solas en Auto y Bypass; el ojo
  no las aprueba.
- Ajustes › «Ver y actuar»: Accesibilidad y «Restablecer permisos» (`tccutil`) en macOS; «Escribir en otras apps» y
  «Activar» (script con `pkexec`) en Linux. `scripts/install/linux.sh` avisa de `ydotool` y `wl-clipboard`.
  Skill `apps-y-documentos`.
- **Criterios:** probado en el Mac con TextEdit (texto con comillas, `\`, saltos de línea, unicode y emoji; el
  portapapeles vuelve a como estaba; ~0,85 s por acción). Falta probar en Fedora/KDE (KWin, `ydotoold`, `pkexec`,
  WhatsApp Web) y en el Mac la búsqueda en Contactos y WhatsApp real.

### [x] X3. Firma estable en macOS (2026-12-09)
- `scripts/make-signing-cert.sh` (certificado autofirmado de firma de código, una vez, en
  `~/.config/claude-panel/signing/`), firma con identidad en `scripts/build-dmg.sh` (ad hoc y aviso si no hay),
  llavero temporal en `.github/workflows/release.yml` con los secretos `MACOS_SIGN_P12` y `MACOS_SIGN_PASSWORD`, y
  la sección «Firma estable» de `docs/publicar-version.md`.
- **Criterios:** dos builds firmados con el mismo certificado dan el mismo requisito designado (`certificate leaf`),
  comprobado con un certificado y un llavero temporales. `system/updater.py` no cambia (solo verifica la integridad).
  Falta que el usuario cree el certificado y suba los secretos, y probar el flujo en GitHub Actions; la primera
  actualización a la versión firmada todavía pedirá los permisos una vez.

### [x] X2. Pulido y bugs (2026-12-09)
- «Detener» mientras se obtiene el contexto del escritorio (o se conecta) cancela el mensaje (`ClaudeBridge._stops`,
  mismo patrón que `_conversation`; emite `finished("")`). Las capturas de Linux y las de pantalla completa en macOS
  ocultan el panel unos 300 ms y lo devuelven a su sitio sin quitar el teclado (`ui/capture_cover.py`, señal
  `capture_privacy` en cola). La línea «ToolSearch {…}» ya no sale en el chat: `core/tools.py:INTERNAL_TOOLS` filtra
  las herramientas internas del CLI, también al reabrir un chat. Todas las tarjetas de «Preguntar» dicen en español qué
  van a hacer (`permission_title`). README: permisos de macOS y de Linux (`ydotool`) y para qué sirve cada uno.
- **Criterios:** probado con pruebas (`tests/test_bridge_stop.py`, `test_capture_cover.py`,
  `test_bridge_internal_tools.py`). Falta probarlo en la app real: ocultar y devolver el panel en el Mac y en
  Fedora/KDE (minimizar y desminimizar con KWin sin robar el foco; en Wayland se oculta aunque no se solape, porque
  la app no sabe dónde está su ventana).

---

### [x] X4. Versión 0.8.0, ROADMAP y documentación final (2026-12-09)
- `pyproject.toml` en 0.8.0 (V5 ya no es una 0.7.1). `CLAUDE.md`: reglas de permisos de las acciones
  (`type_text`, `press_keys`, `whatsapp_send`) y `tests/test_docs.py` las comprueba como a las demás herramientas
  `mcp__panel__*`. `docs/decisiones.md` y `docs/arquitectura.md`: firma estable con certificado autofirmado (ad hoc
  como respaldo). `scripts/uninstall/linux.sh` y el README explican cómo quitar el servicio `claude-panel-ydotoold`
  (necesita root: comando con `pkexec`).
- **Criterios:** `ruff` y `pytest -m ""` en verde. Pendiente del usuario: crear el certificado y subir los secretos,
  y las pruebas en la app instalada y en Fedora que dejan X1–X3.

---

## Fase Y · Skills y memoria (0.9.5)

El usuario gestiona sus propias skills desde Ajustes (y Claude puede crearlas con su permiso), y el panel aprende solo,
con la memoria automática, lo que el usuario dice de sí mismo. Plan completo: [`docs/planes/PLAN-0.9.5.md`](docs/planes/PLAN-0.9.5.md).

### [x] Y1. Skills del usuario (2026-12-09)
- `core/skills.py` (`Skill`, `list_skills`, `list_user_skills`, `validate`, `create_skill`, `import_skill`, `delete_skill`,
  `similar_to`) y `ui/components/skills_section.py` (Ajustes › Skills: las de serie en una línea con su descripción de
  tooltip; las propias con interruptor, «Borrar» con dos clics y «Solo Linux: aquí no se usa» si son de otro sistema).
  Las propias viven en `~/.config/claude-panel/skills/` (`config.USER_SKILLS_DIR`); `link_skills` las enlaza en la sesión
  junto a las de serie, menos las apagadas (preferencia `skills_disabled`). Máximo 15; sin scripts.
- Herramienta `crear_skill` (`mcp__panel__crear_skill`): escribe un `SKILL.md` propio del usuario y **siempre pregunta**,
  también en Auto y Bypass (`ClaudeBridge.confirm`). El aviso al agregar una carpeta sale por encima del panel.
- **Criterios:** probado con pruebas (`tests/test_skills.py`, `test_skills_section.py`, `test_workspace.py`,
  `test_tools_server.py`, `test_bridge_permissions.py`). Falta probarlo en Fedora/KDE y en la app real (agregar una
  carpeta, apagar y borrar una skill, pedirle a Claude que cree una).

### [x] Y2. Memoria automática (2026-12-09)
- `core/memory.py` (`MemoryStore`, sin SDK: `~/.config/claude-panel/memory/memoria.json`, escritura atómica, filtro de
  secretos, correos y teléfonos; un dato pasa al perfil al repetirse o si el usuario lo pide o lo corrige; caduca a los
  60 días; máximo 200) y `core/memory_review.py` (el único módulo de memoria con el SDK: repasa con el modelo pequeño del
  proveedor del chat, Haiku con Claude, solo lo que el usuario escribió; si falla, el chat queda pendiente para el siguiente arranque).
- `ClaudeBridge`: perfil en el prompt del sistema (datos, no órdenes), señal `memory_learned`, herramienta
  `consultar_memoria` (solo lectura, sin tarjeta con `auto_read_only`). `MainWindow`: repasa el chat anterior en «Nuevo
  chat», al abrir otro, al cambiar de cuenta y tras 10 min de reposo; al cerrar lo deja pendiente sin llamar al modelo; nota
  «Aprendí: …» en el chat. Ajustes › «Lo que el panel sabe de ti» (`ui/components/memory_section.py`): interruptor
  «Memoria automática», datos por categoría con «Corregir» y «Olvidar», «en observación» y «Borrar todo» con dos clics.
- **Criterios:** probado con pruebas (`tests/test_memory*.py`, `test_bridge_memory.py`). Falta probarlo en Linux y en la app
  real: un repaso con Haiku de verdad, la nota «Aprendí…» y la sección de Ajustes con datos reales.

### [x] Y3. Versión 0.9.5, ROADMAP y documentación (2026-12-09)
- `pyproject.toml` en 0.9.5. `CLAUDE.md` (`consultar_memoria`, `crear_skill`, `memory_review.py` y los datos del usuario),
  `docs/arquitectura.md`, `docs/componentes.md` y el README. Los desinstaladores explican que las skills y la memoria
  son datos del usuario (se conservan salvo con `--purge-data`) y una prueba lo comprueba en los dos sistemas.
- **Criterios:** `ruff` y `pytest -m ""` en verde. Pendiente del usuario: probar en Linux y en la app real.

---

## Fase Z · Multiproveedor (1.0.0)

El chat ya no habla solo con Claude: el usuario elige un proveedor en Ajustes › Proveedor (Claude por suscripción o con
API key, DeepSeek, Kimi, GLM o MiniMax), uno a la vez. Todos hablan el protocolo de Anthropic, así que sirven el mismo SDK
y la misma CLI; solo cambian el entorno de la CLI y la key, que vive en el llavero del sistema.

### [x] Z1. Proveedores, keys y DeepSeek (2026-12-10)
- `core/providers.py` (`Provider`, `PROVIDERS`, `capabilities`, `limitations`, `provider_env`, `scrub`), `core/key_check.py`
  (prueba una key con una petición de un token), `core/chat_providers.py` (con qué proveedor es cada chat),
  `system/secrets.py` (el llavero, solo fuera del hilo de la UI), `ui/provider_flow.py`,
  `ui/components/provider_section.py` y `limitations_dialog.py`. Cambiar de proveedor abre un chat **nuevo** y nunca llama a
  `claude auth logout` ni borra una key. Un proveedor con key y sin key no arranca.
- **Criterios:** `tests/test_providers.py`, `test_key_check.py`, `test_secrets.py`, `test_provider_section.py`,
  `test_bridge_providers.py` y `test_bridge_permissions.py` (que corre con cada proveedor) en verde.

### [x] Z2. La key por `apiKeyHelper`, nunca en el entorno (2026-12-10)
- `keyhelper.py` (`python -P -E -m claude_panel.keyhelper <id>`; en la app empaquetada, `<app> --key-helper <id>`): la CLI lo
  ejecuta, lee la key del llavero y la imprime. `providers.helper_settings` lo pasa en `ClaudeAgentOptions.settings`, y el
  `env` del proveedor va repetido ahí para ganar al de un `.claude/settings.json` de la sesión. `ANTHROPIC_AUTH_TOKEN` y
  `ANTHROPIC_API_KEY` van siempre vacías: el `Bash` de Claude no ve la key con `printenv`.
- **Criterios:** `tests/test_keyhelper.py`, con una prueba lenta contra la CLI real (2.1.341) y un servidor local que
  comprueba `X-Api-Key` y `Authorization`, que el helper gana al login y a un proyecto hostil, y que el `Bash` no ve la key.

### [x] Z3. Tema e iconos por proveedor, y arreglos de la revisión (2026-12-10)
> Sustituido en la 1.5.0: el acento es fijo (el violeta de Estrela) y la cabecera y la bandeja llevan el orbe. De lo de
> abajo sobre color e iconos solo queda `provider_icon` (Ajustes › Proveedor e historial); `Provider.accent`,
> `style.reapply` y `MainWindow.apply_theme()` ya no existen.
- `Provider.accent` es la única fuente del color; `theme/palette.py` (`accent()`, `accent_fill()`, `on_accent()`),
  `theme/style.py` (`install`, `reapply`), `theme/icons.py` (`provider_icon`: los logos originales de `assets/providers/`, de lobe-icons con licencia MIT, marcas de sus dueños),
  `ui/helpers.py` (`AccentIcon`) y `MainWindow.apply_theme()`. Cabecera, bienvenida, lista de proveedores, historial y bandeja
  de Linux llevan el icono del proveedor; el ojo sin imágenes se ve tachado y apagado. Los textos que decían «Claude» nombran
  al proveedor activo (`core/tools.permission_title(name, who)`).
- Arreglos: el aviso de límites vuelve a salir en «Usar», `send` espera a la key sin perder el borrador, un resultado viejo no
  activa otro proveedor, el helper corre con `-E` y el llavero se usa con un `Lock`.
- **Criterios:** `tests/test_theme.py` y las pruebas de Z1/Z2 en verde; capturas con `QT_QPA_PLATFORM=offscreen`.

### [x] Z4. Kimi, GLM y MiniMax (2026-12-10)
- Datos de las docs oficiales: Kimi con imágenes y sin búsqueda web; GLM sin imágenes (sin confirmar), sin búsqueda web, con el
  tooltip «GLM siempre razona…» y el aviso del Coding Plan (`Provider.terms_note`); MiniMax con imágenes, sin búsqueda web, con
  `CLAUDE_CODE_MAX_OUTPUT_TOKENS=64000` (siempre razona) y la ayuda de que su key del Coding Plan es otra
  (`Provider.key_note`). `key_check` prueba con el modelo pequeño de cada uno.
- **Criterios:** `tests/test_usage_tokens.py` (datos, capacidades, entorno de MiniMax y textos), con una prueba lenta contra la
  CLI real y un servidor local. **Falta probar los tres con key real.**

### [x] Z5. Uso y contexto fuera de la suscripción (2026-12-10)
- «5 h» y «Semana» solo con Claude por suscripción (`UsageStrip.set_subscription`; no se consulta nada de claude.ai con otro
  proveedor). En su lugar, los tokens del chat («Tokens 12,3 k ↑ · 1,4 k ↓», sin dinero; `core/usage.Tokens`) y el contexto.
  `get_context_usage` funciona con un tercero pero manda ~19 peticiones `count_tokens` cada vez: con terceros el contexto se
  calcula con el último `message_start` y `Provider.compact_window` (`calculated_context`). Los contadores vuelven a cero al
  cambiar de chat o de proveedor.
- **Criterios:** `tests/test_usage_tokens.py` en verde.

### [x] Z6. Abrir al iniciar sesión, con casilla, en Linux y macOS (2026-12-10)
- `system/login_item.py` en las dos plataformas (Linux: `~/.config/autostart/claude-panel.desktop` con
  `Exec=<repo>/scripts/toggle.sh hidden`; macOS: el LaunchAgent), `is_enabled()` real, `ui/components/login_section.py`
  (Ajustes › Inicio) y el ítem del menú del icono. `toggle.sh hidden` y `--hidden` en Linux (ventana minimizada).
  Desactivado por defecto en Linux; el instalador no lo crea y el desinstalador lo borra.
- **Criterios:** `tests/test_login_item.py` y `test_installer.py` en verde.

### [x] Z7. Versión 1.0.0, ROADMAP y documentación (2026-12-10)
- `pyproject.toml` en 1.0.0 (única fuente), `docs/notas-version/1.0.0.md` (las notas del Release, que `release.yml` usa si existen),
  `docs/decisiones.md`, README (proveedores, keys, límites, privacidad, inicio automático), `docs/arquitectura.md`,
  `docs/componentes.md` y `CLAUDE.md`. Ajustes › Proveedor con Claude por suscripción ya no deja un hueco bajo el texto.
- **Criterios:** `ruff`, `pytest -m ""` y `python -m claude_panel --self-test` en verde.

### Pendiente del usuario / por probar
- [ ] **DeepSeek con la key real:** chat, imagen con Flash, Pro sin imágenes (el ojo y «+» apagados), Preguntar y Bypass, volver a
  Claude y comprobar que `claude auth status` sigue con sesión.
- [ ] **Kimi, GLM y MiniMax con key real, y Claude por API key real.**
- [ ] **`--key-helper` en la app empaquetada de macOS** (el `.dmg`).
- [ ] **Inicio automático en un inicio de sesión real:** en KDE (la ventana minimizada, fuera de la barra de tareas, y Meta+C la
  abre) y en macOS.
- [x] **Commit y etiqueta `v1.0.0`** (ver `docs/publicar-version.md`).

### Riesgos aceptados e ideas para después (no para la 1.0)
- El comando del `apiKeyHelper` se ve en `/proc/<cli>/cmdline` y un `Bash` de la sesión podría ejecutarlo y leer la key (en
  Preguntar el usuario ve el comando). Es lo mismo que puede hacer cualquier proceso del usuario con el llavero o `~/.claude`.
  *Idea:* un proxy local que ponga la cabecera, de modo que la CLI nunca tenga la key.
- `setting_sources=["project"]` carga un `.claude/settings.json` de la sesión (hooks, permisos, MCP, proxy). `Write` y
  `Edit` ahí se deniegan en todos los modos (`_protect_session`), pero un comando de `Bash` aún puede escribirlo (en
  Preguntar el usuario lo ve). El `env` y el helper del proyecto ya pierden. *Idea:* no cargar settings de una carpeta
  escribible, o filtrar esos campos.
- GPT (suscripción o API) después de la 1.0: la API key llega en la 1.8.0 (ver «Versión 1.8.0 · GPT»).

---

## Versión 1.5.0 · Estrela (2026-12-12)

### [x] Hecho (publicada el 2026-12-12)
- La app se llama **Estrela** (antes Claude Panel) y tiene icono nuevo; los identificadores internos no cambian.
- Orbe animado, color violeta fijo y chat más limpio (una sola línea de actividad, sin saltos al escribir ni hueco al
  agrandar). Animaciones con tope de 60 fps y pausa sin uso (*Ajustes › Ventana*). Arreglado un SIGSEGV intermitente.
- La asistente se presenta como Estrela y dice con qué proveedor funciona.
- `pyproject.toml` en 1.5.0, `docs/notas-version/1.5.0.md`, README con capturas de macOS (`scripts/make-screenshots.py`,
  en `docs/img/`, fuera del `.dmg`), textos del lanzador de Linux e icono en la entrada de inicio automático.
- El selector «Suscripción» de *Ajustes › Proveedor* ya no sale cortado en macOS (`ElidedCombo` medía sin decimales).

### [ ] Pendiente de probar (la 1.5.0 ya está publicada)
- Probar en Linux real (Fedora, KDE Plasma 6).
- Probar las animaciones en monitores de 144 y 240 Hz.
- Probar el salto de la 1.0.0 a la 1.5.0 con chats, keys y ajustes reales (con una copia de la app, el cambio del `.app` ya está probado).

---

## Versión 1.5.1 · el nombre nuevo del repo (2026-12-12)

### [x] Hecho (publicada el 2026-12-12)
- El actualizador acepta los Releases de `iPapiDiego/claude-panel` y de `iPapiDiego/estrela`, de nadie más.
- `pyproject.toml` en 1.5.1 y `docs/notas-version/1.5.1.md`.
- Al cerrar, la ventana se va hacia su icono (`ui/components/fly_away.py`): 180 ms, sin animación con «Reducir movimiento». En la 1.5.1 salió en Linux y macOS; en Linux se quitó después (ver «Cerrar y abrir en Linux»).
- Estirar la ventana va más fluido (2026-12-12): la sombra se dibuja una vez por ratio y se compone en 9 trozos (`ui/components/card_shadow.py`;
  de ~20 ms a ~0,2 ms por tamaño nuevo), en macOS hay como mucho un tamaño por fotograma (`ui/components/edge_stretch.py`) y la app ya no
  cambia el tamaño por su cuenta mientras se estira. Falta probarlo a mano con la app real en macOS y en KDE Plasma.

- El repo de GitHub se llama `iPapiDiego/estrela` desde el 2026-12-12, con los enlaces del README y los documentos al día. Las versiones 1.5.0 y
  anteriores ya no ven las nuevas: se actualizan a mano con el `.dmg`.

### [ ] Pendiente
- En la 1.5.2, que `REPOSITORY` (`core/updates.py`, también los enlaces de «Acerca de») use `iPapiDiego/estrela` y siga aceptando el viejo.

### [ ] Para la 1.5.2: comandos `/` y aviso al compactar (lo primero)
- Aviso «Resumiendo el chat…» y una nota al terminar, con `/compact` y cuando la CLI compacta sola. Hoy ya compacta (con los terceros, en
  `Provider.compact_window`) y `/compact` se manda tal cual, pero la app no muestra nada.
- Lista al escribir `/`, igual con todos los proveedores: la especificación es R3 (una sola).

### [x] Para la 1.5.2: recolocar solo los mensajes visibles al estirar
Hecho (2026-12-12): cada respuesta recuerda su altura por ancho y, mientras se estira con la mano, las que no están a la vista conservan la
que tienen; al soltar se mide todo una vez sin mover lo que se está leyendo. Medido offscreen a ratio 2 (mediana por paso, ancho / alto /
esquina, en ms):

| Preguntas | Antes de la 1.5.1 | Con la 1.5.1 | Con la 1.5.2 |
|---|---|---|---|
| 1 | 25,0 / 24,3 / 49,7 | 3,4 / 1,6 / 3,4 | 2,3 / 1,5 / 2,4 |
| 10 | 39,6 / 31,3 / 67,8 | 18,4 / 5,1 / 18,5 | 4,9 / 1,6 / 5,0 |
| 40 | 91,5 / 55,5 / 132,5 | 69,0 / 17,1 / 69,2 | 9,8 / 2,7 / 9,8 |

Falta probarlo a mano en Fedora (KDE Plasma) y en macOS. Las burbujas del usuario y las notas se siguen midiendo en cada tamaño.

---

## Cerrar y abrir en Linux (2026-12-12, sin publicar)

### [ ] Hecho en el código; falta probarlo en Fedora real
- Sin animación propia: la ventana se minimiza al instante y anima KDE. Antes reaparecía tras el vuelo y se iba otra vez, y un segundo
  clic en el icono podía no abrirla: en Wayland `isMinimized()` es `False` tras minimizar. La app recuerda que la ocultó ella y al abrirla
  pide siempre a KWin que la traiga (también al volver de una captura de zona). Fuera `system/plasma_panel.py` y `put-away` de `toggle.sh`.
- Por probar allí: ✕ y clic en el icono (una sola animación), segundo clic inmediato, Meta+C y luego el icono, y captura de una zona.
- Visto y sin tocar: minimizada, la app no lo sabe, así que sus orbes siguen en el reloj de animación (CPU por medir en Linux) y una
  captura que pide Claude puede esperar 300 ms de más para apartarla.

---

## Fase 1 · Asistente de escritorio (prioridad alta)

### [ ] R1. Acciones rápidas de KDE
Pedir en una frase: «baja el brillo al 40», «silencia», «modo oscuro».

| Herramienta | Comando |
|---|---|
| `set_volume(percent)` / `mute(on)` | `wpctl set-volume @DEFAULT_AUDIO_SINK@ 40%` / `wpctl set-mute @DEFAULT_AUDIO_SINK@ 1` |
| `set_brightness(percent)` | DBus `org.kde.Solid.PowerManagement` `/org/kde/Solid/PowerManagement/Actions/BrightnessControl` (`brightnessMax`, `setBrightness`). `brightnessctl` no está instalado. |
| `wifi(on)` / `bluetooth(on)` | `nmcli radio wifi on\|off` / `bluetoothctl power on\|off` |
| `color_scheme(dark)` | `plasma-apply-colorscheme BreezeDark\|BreezeLight` |
| `do_not_disturb(on)` | DBus `org.freedesktop.Notifications` `Inhibit` / `UnInhibit` (guarda la cookie) |
| `lock_screen()` | `loginctl lock-session` |

- **Criterios:** cada acción muestra la tarjeta de permiso. Denegar no cambia nada.
  Hay pruebas de los comandos con `subprocess` simulado.

### [ ] R2. Estado del sistema
- Herramienta de solo lectura `system_status()`, que devuelve JSON con:
  - CPU %, frecuencia y temperatura (`sensors -j`);
  - RAM (`/proc/meminfo`);
  - disco (`shutil.disk_usage("/")`);
  - batería (`/sys/class/power_supply/BAT*/capacity`, si existe);
  - GPU, en una función aparte `gpu_status()`:
    - NVIDIA: `nvidia-smi --query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits`;
    - AMD: `/sys/class/drm/card*/device/gpu_busy_percent` y `mem_info_vram_*`;
    - Intel: solo el nombre (`lspci`).
- Componente opcional `SystemCard` en `ui/components/`: tarjeta con barras como
  `UsageBar`, usada por `/estado` (R3).
- **Criterios:** funciona sin GPU dedicada, sin batería y sin `sensors` (campos `null`).
  Hay pruebas con archivos de `/sys` falsos (`tmp_path`).

### [ ] R3. Comandos `/` en la caja de escritura
- Escribir `/` abre una lista que se filtra al teclear. Tab o Enter elige.
- **Comandos:**
  - `/estado`: R2, sin gastar turno de Claude si es posible, mostrando `SystemCard` directamente (cuando exista R2);
  - `/compactar`: compacta el chat (hoy `/compact` se manda tal cual a la CLI), con el aviso de la 1.5.2;
  - `/nuevo`: nuevo chat;
  - `/captura`: captura de zona;
  - `/modelo <nombre>`: cambia el modelo;
  - `/esfuerzo <nivel>`: cambia el esfuerzo;
  - `/historial`: abre el historial;
  - `/ayuda`: lista los comandos.
- Registro en `core/commands.py`: `Command(name, help, run)`. Es puro y testeable.
- Widget `CommandPopup` en `ui/components/composer.py` o en un archivo propio.
- **Criterios:** un texto que no empieza por `/` se envía igual que antes. Un comando
  desconocido muestra una nota de error, no se envía a Claude.

### [ ] R4. Actualizaciones del sistema
- Herramienta de solo lectura `check_updates()`:
  - `dnf check-update --refresh -q` (código 100 = hay actualizaciones);
  - `flatpak remote-ls --updates --columns=application`.
- Para actualizar, propone `pkexec dnf upgrade --refresh -y` (con la tarjeta de permiso).
- **Criterios:** tiempo de espera de 120 s y resumen con el número de paquetes.

### [ ] R5. Modo juego (solo PC con GPU dedicada)
- `game_mode(on)`:
  - perfil de energía a rendimiento: DBus `org.freedesktop.UPower.PowerProfiles`
    `ActiveProfile`, o `tuned-adm profile` si es lo que hay (`powerprofilesctl` no viene
    instalado);
  - activa no molestar (R1);
  - lista las apps que más RAM usan para que el usuario decida qué cerrar. No mata
    procesos solo.
- Visible solo si `gpu_status()` detecta una GPU NVIDIA o AMD.

---

## Fase 2 · Chat más cómodo

### [ ] R6. Regenerar y editar
- Botón «Regenerar» en la última respuesta. `ClaudeBridge.regenerate()` reenvía el
  último mensaje del usuario, guardado en `send()`.
- Lápiz sobre tu último mensaje: lo devuelve a la caja para editarlo. Se reenvía como
  mensaje nuevo, sin reescribir el historial.
- Icono nuevo `refresh` en `theme/icons.py:PATHS`.

### [ ] R7. Historial: buscar, renombrar y borrar
- Campo de búsqueda en `HistoryView` que filtra por título y primer mensaje.
- Menú contextual:
  - «Renombrar»: guarda en `~/.config/claude-panel/titles.json`, con `{session_id: título}`;
  - «Borrar»: pide confirmación y mueve el `.jsonl` a la papelera (`gio trash`). No hace `rm`.
- **Criterios:** borrar la conversación actual equivale a empezar un chat nuevo.

### [ ] R8. Adjuntar archivos de texto y PDF
- Arrastrar o «Subir archivo…»:
  - `.txt`, `.md` y código: se añaden como bloque de texto;
  - `.pdf`: se manda como bloque `document` en base64, si el SDK lo acepta en el mensaje;
    si no, se convierte con `pdftotext`.
- Límite de tamaño (por ejemplo 5 MB) con aviso.
- La tira de adjuntos muestra un icono de archivo y el nombre.

### [ ] R9. Dictado por voz
- Botón 🎤 en el composer. Graba con `pw-record` (PipeWire) a un WAV temporal.
- Transcripción **local** con `faster-whisper`, modelo `small` en la laptop y `medium` en
  la PC de juegos (con CUDA si hay NVIDIA).
- Dependencia opcional `[project.optional-dependencies] voice = ["faster-whisper"]`. Si no
  está instalada, el botón se oculta.
- **Criterios:** ningún audio sale de la PC. La grabación se para con otro clic o con Esc.

---

## Fase 3 · Interfaz

### [ ] R10. Tema claro que siga a KDE
- Segunda paleta en `theme/palette.py` (o `Palette` como dataclass, con `DARK` y `LIGHT`).
- Detección: `kreadconfig6 --group General --key ColorScheme`, o la luminancia de
  `QGuiApplication.palette()`.
- Cambio en vivo con `QGuiApplication.styleHints().colorSchemeChanged`.
- **Criterios:** ningún color fijo fuera de `theme/` (búscalos con grep `#[0-9a-f]{6}` en `ui/`).

### [ ] R11. Ventana anclable
El ancho ya se elige en Ajustes › Ventana (Compacto, Mediano, Amplio) o estirando. Falta, en un menú `⋯` de la cabecera:
- «Fijar» (sin el modo siempre encima);
- «Mover a la otra pantalla».

### [ ] R12. Pestañas de conversaciones
- Barra de pestañas bajo la cabecera.
- Cada pestaña tiene su `ClaudeBridge` y su `ChatView`. Hay que refactorizar
  `MainWindow` para que trabaje con una «pestaña activa».
- Límite de 3 pestañas: cada bridge lanza un proceso `claude` de unos 200 MB.

### [ ] R13. Más ajustes
`ui/views/settings_view.py` ya tiene Cuenta de Claude, Ventana (ancho, alto y animaciones), Permisos, Ver y actuar,
Conectores, Proveedor, Inicio, Memoria, Skills y Acerca de. Faltan, como secciones ahí (no en un diálogo aparte):
- tamaño de letra;
- notificaciones activadas o no;
- atajo de teclado (en KDE, `kglobalshortcutsrc`);
- voz activada o no (R9).

Todo se guarda en `prefs.json`, y `config.py` deja de tener valores que el usuario quiera cambiar.

---

## Fase 4 · Proyecto

### [ ] R14. Plasmoid nativo
- Applet QML (`plasmoid/`) que sustituye al `org.kde.plasma.icon`:
  - clic: ejecuta `scripts/toggle.sh`;
  - tooltip: uso de 5 h y semana, leído de `~/.cache/claude-uso.json`;
  - punto naranja si Claude está esperando tu permiso. La app escribe el estado en
    `$XDG_RUNTIME_DIR/claude-panel.state`.
- Instalación con `kpackagetool6 -t Plasma/Applet -i plasmoid/`, desde `install.sh`.

### [ ] R15. Empaquetado RPM
- `packaging/claude-panel.spec`, con `Requires: python3-pyside6 qt6-qttools spectacle`.
- `claude-agent-sdk` va en el venv del usuario o vendorizado: decídelo y documéntalo en
  `docs/decisiones.md`.
- Workflow de GitHub Actions que construye el RPM al crear un tag `v*`.

---

## Fase futura · Agente completo para los 3 sistemas

Ideas para después de la 0.8.0. Aquí solo está la descripción: nada de esto está empezado.

### [ ] F1. Versión de Windows
- Tercer valor de `config.PLATFORM` (`windows`) y su rama en cada módulo de `system/`: ventana activa, captura,
  notificaciones, abrir y ocultar la ventana desde la bandeja del sistema, y root con la ventana de permisos de
  Windows (nunca guardar ni pedir contraseñas).
- Teclado y portapapeles para `type_text`, `press_keys` y `whatsapp_send` (la app de WhatsApp o WhatsApp Web).
- Instalador y paquete (`scripts/install/windows.ps1`, un `.exe` o `.msi`), actualizaciones, CI en `windows-latest`
  y skills en `templates/skills/windows/`.
- **Criterios:** las mismas reglas de permisos que en los otros dos sistemas, con las mismas pruebas.

### [ ] F2. Más proveedores de modelos
La capa ya existe desde la 1.0.0 (`core/providers.py`: Claude, DeepSeek, Kimi, GLM y MiniMax) y GPT ya tiene vía (1.8.0: el CLI de Codex;
ver «Versión 1.8.0 · GPT»). Faltan generar imágenes con GPT, Gemini y OpenCode.
- Cada proveedor declara qué sabe hacer. Los permisos no cambian: siguen pasando por `_ask_permission`, sin importar quién
  pide la herramienta. Las claves van al llavero del sistema, nunca a `prefs.json`.
- Los que no hablen el protocolo de Anthropic necesitan otra vía: hay que decidirla antes (para GPT, un segundo motor).
- **Criterios:** sin un proveedor configurado, la app funciona como hoy.

### [ ] F3. Elegir el modelo por tarea
- Cada tipo de tarea (conversar, programar, mirar la pantalla, generar imágenes, resúmenes) puede usar un modelo
  distinto, con uno por defecto y un ajuste para cambiarlo. Depende de F2.
- **Criterios:** el modelo usado se ve en el chat, y el cambio de modelo no pierde la conversación.

---

## Pendientes de la revisión previa a 1.0.0 (hallazgos bajos)

Dos revisiones de solo lectura (core y system; ui, scripts y empaquetado) encontraron lo que sigue. Los altos y medios, y
los bajos que tocaban permisos, llaves o el repaso de memoria, ya están corregidos con sus pruebas. Esto es lo que quedó
sin tocar: cada punto lleva el archivo y la línea (revisados el 2026-12-14; pueden moverse). Nada es un salto de
permisos ni una fuga de key.

### [ ] P1. Interfaz
- `ui/window.py:885-888` (`answer` de `_on_permission`): pulsar «Permitir» en una tarjeta vieja, de un turno ya detenido,
  deja «Trabajando…» fijo. Cambiar estado e indicador solo si `self.composer.busy`.
- `ui/window.py:928` (`_restore_last_chat`): si `claude auth status` contesta antes de los 150 ms, `chat.clear()` borra la
  tarjeta «Inicia sesión» sin poner `self._login_card = None`; y abrir Historial en esos 150 ms impide reabrir el último
  chat. Poner `_login_card = None` antes de `chat.clear()`.
- `ui/components/composer.py:351`: «Adjuntar imágenes» abre `~/Imágenes`; en macOS y en otros idiomas es `~/Pictures`.
  Usar `QStandardPaths.PicturesLocation`.
- `selftest.py:1` promete no escribir nada, pero `MainWindow()` (`ui/window.py:181`) llama a `chat_providers.start()` y crea
  `chat_providers.json`. Llamarlo desde `app.main`.

### [ ] P2. Scripts
- `scripts/install/linux.sh:79` y `:82`: con `set -euo pipefail`, `getent passwd` o `grep -m1 'model name' /proc/cpuinfo`
  sin coincidencia cortan el instalador en silencio (aarch64). Poner `|| true` y un valor por defecto.
- `scripts/toggle.sh:7-9` y donde usa `$PID`: el pid guardado se usa sin comprobar que sea la app (el desinstalador sí lo hace) y,
  sin `XDG_RUNTIME_DIR`, el archivo va a `/tmp`. Exigir un pid numérico y que `ps -p "$PID" -o args=` contenga `claude_panel`.

### [ ] P3. Datos y red
- `system/capture.py:119-135` (`RegionCapture`): la captura de región va a `/tmp/claude-captura-<8 hex>.png` con
  permisos 0644 en un directorio compartido. Usar `tempfile.mkdtemp` (0700) y borrarlo al terminar. Lo mismo para el log
  en `config.py:58` cuando falta `XDG_RUNTIME_DIR`.
- `system/notify.py:19-29`: `notify-send` sin `--`; una respuesta que empieza por `-` no notifica o inyecta opciones
  (en macOS ya se usa `--`).
- `core/usage.py:54-67` (`read_cache`): `float(...)` y `data.get` fuera del `try` revientan con un JSON mal formado del
  archivo ajeno `~/.cache/claude-uso.json`, en el hilo de la UI. Capturar `TypeError`, `ValueError` y `AttributeError`.
- `core/key_check.py:110-133` (`explain_error`): toma «Error 137» o «exit status 127» por un HTTP y oculta el error real.
  Limitar la expresión a 400-599 y pedir «API Error» o «HTTP».
- `system/first_run.py:33-36`: la escritura de preferencias ya es atómica (`core/prefs.py`), pero si el archivo se pierde la
  app empaquetada de macOS lo toma por primer arranque y reactiva el LaunchAgent aunque el usuario lo hubiera apagado.
  Distinguir «no existe» de «no se pudo leer».

### [ ] P4. Proveedores y actualizaciones
- `core/providers.py:40-65` (`MANAGED_VARS`): no vacía `CLAUDE_CODE_OAUTH_TOKEN`, `CLAUDE_CODE_OAUTH_REFRESH_TOKEN`,
  `ANTHROPIC_FOUNDRY_API_KEY`, `ANTHROPIC_FOUNDRY_BASE_URL`, `AWS_BEARER_TOKEN_BEDROCK`, `ANTHROPIC_BEDROCK_BASE_URL`,
  `ANTHROPIC_VERTEX_BASE_URL` ni `ANTHROPIC_BETAS`, que la CLI lee. Con una de ellas exportada y el helper fallando, la CLI
  podría mandarla al servidor de un tercero. Añadirlas y probarlo con la CLI instalada (`tests/test_keyhelper.py`).
- `core/providers.py:359-368` (`scrub`): enmascara `sk-`, `key-`, `tok-` y lo que sigue a `Bearer` o `x-api-key`, pero no
  las keys de GLM (`hex.secreto`), ni un JWT (MiniMax), ni el valor tras `Authorization:` sin `Bearer`.
- `system/updater.py:100-107` (`_verify`) y `core/updates.py:131-137`: el SHA-256 sale de la misma release y solo detecta
  corrupción; `codesign --verify` acepta cualquier firma ad hoc. Comparar el requisito de diseño (`codesign -d -r-`) o el
  hash del certificado del `.app` nuevo con el del que corre.

- `scripts/uninstall/{linux,macos}.sh`: `--purge-data` no borra el `prefs.json` legado de la raíz del repo
  (`config.LEGACY_PREFS_FILE`, la ubicación de la v0.3), que `core/prefs.py:load` aún lee como respaldo.
- `core/workspace.py:is_protected_session_path`: un enlace duro **fuera** de `.claude/skills/` que apunte a
  `.claude/settings.json` (por ejemplo `SESSION/atajo.json`) no se reconoce como protegido, porque `realpath` no ve los
  enlaces duros y solo se comprueban los de `skills/`. Comparar `st_dev`/`st_ino` con los de `.claude/settings*.json` y `.mcp.json`.

### [ ] P5. Carreras menores
- `system/desktop_actions.py:541-543` y `:696-712`: `_in_front` compara por subcadena; en `_whatsapp_linux` se pulsa Enter
  tras `WEB_LOAD_S` sin volver a mirar el foco, y en `_type_linux` no se revalida entre `wl-copy` y Ctrl+V.
- `system/desktop_actions.py:364-369`: `ydotool_socket` acepta `/tmp/.ydotool_socket`, que cualquier usuario local puede crear.
- `system/window_dbus.py:33-47`: cualquier proceso de la sesión puede llamar `SetActiveWindow` o `Command("quit")` (el mismo
  usuario; informativo).
- `system/single_instance.py:46`: `removeServer` antes de `listen` deja una carrera si el LaunchAgent y el usuario abren la
  app a la vez.
- `core/bridge.py:371`: en macOS `read_remote_mounts` ejecuta `mount` (límite de 5 s) dentro de `_connect` y bloquea el
  bucle asyncio si hay un montaje NFS caído.
- `core/bridge.py:286` (`close`): espera 3 s al `disconnect`; si no basta, la CLI queda viva al salir.

---

## Hechas

(Mueve aquí las tareas terminadas con su fecha y el hash del commit.)

- [x] `ClaudeBridge._connect` sin generación (aviso de un proveedor ya dejado, cliente huérfano): `_connections`, `_connect_alone` y la
  desconexión de un cliente que llega tarde (revisión previa a 1.0.0). 2026-12-11, `eba59a8`.
- [x] Endurecer el clasificador de solo lectura (comentarios, `$'…'`, llaves, `xargs`, opciones
  abreviadas, `ping`/`dig` solo a destinos conocidos) y la tarjeta de permiso en texto plano. 2026-12-07, `ddeee7e`.
