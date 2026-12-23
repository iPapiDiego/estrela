# Estrela

<p align="center"><img src="assets/estrela-icon.svg" width="128" alt="Icono de Estrela: un orbe de luz de colores"></p>

*Estrela* significa «estrella» en portugués y gallego: una luz que te guía en tu PC.

Estrela es una asistente de escritorio en una ventanita de chat: le preguntas o le pides cosas con tus palabras y, por
defecto, te pide permiso antes de cambiar nada. Es para quien quiere ayuda con su equipo sin tener que saber de comandos.
Funciona en la barra de menús de macOS (Mac con Apple silicon) y en Linux: Fedora, Debian/Ubuntu, Arch, openSUSE y sus
derivadas, con KDE Plasma, GNOME, Hyprland u otro escritorio (ver [«Qué escritorio y qué distro»](#qué-escritorio-y-qué-distro)).

> **Necesitas [Claude Code](https://claude.ai/code) instalado** (con Claude, DeepSeek, Kimi, GLM o MiniMax es el motor de la
> app). GPT usa otro programa, [Codex](#gpt-con-codex), que instalas aparte. Iniciar sesión en Claude solo hace falta si vas a
> usar tu suscripción.
> Cómo instalar: [macOS](#instalar-en-macos) · [Linux](#instalar-en-linux-con-el-script-y-en-macos-para-desarrollar).

<p align="center"><img src="docs/img/bienvenida.png" width="420" alt="La ventana de Estrela recién abierta: el orbe, «Buenos días, Ana» y la caja para escribir"></p>

<p align="center"><sub>Las capturas de esta página son de macOS, con datos de ejemplo.</sub></p>

## Qué puede hacer

- **Ayudarte con tu equipo:** dudas, ajustes, programas, archivos y diagnóstico.
- **[Ver tu pantalla](#estrela-ve-tu-pantalla)** cuando se lo pides, o con el ojo encendido.
- **Actuar en tus apps:** escribir texto, pulsar atajos y mandar un mensaje por WhatsApp.
- **[Preguntarte antes](#permisos):** cada acción sale en una tarjeta que permites o deniegas.
- **Usar la IA que elijas:** Claude, GPT u [otro proveedor](#proveedores).
- **Recordar cosas sobre ti,** en una memoria que puedes ver, cambiar y borrar en *Ajustes*.

<table>
  <tr>
    <td align="center" width="50%"><img src="docs/img/chat.png" width="420" alt="Un chat: «¿Por qué va lento mi equipo?» y una respuesta con una lista, firmada con el orbe"><br><sub>Respuestas cortas y claras</sub></td>
    <td align="center" width="50%"><img src="docs/img/trabajando.png" width="420" alt="Estrela trabajando: el orbe junto a la línea que dice qué comando está ejecutando"><br><sub>Mientras trabaja, una línea dice qué está haciendo</sub></td>
  </tr>
  <tr>
    <td align="center" width="50%"><img src="docs/img/permiso.png" width="420" alt="Tarjeta de permiso para abrir el Monitor de Actividad, con los botones Denegar y Permitir"><br><sub>Antes de actuar, te pide permiso</sub></td>
    <td align="center" width="50%"><img src="docs/img/proveedores.png" width="420" alt="Ajustes, sección Proveedor: Claude, DeepSeek, Kimi, GLM y MiniMax"><br><sub>Tú eliges la IA en <i>Ajustes › Proveedor</i></sub></td>
  </tr>
</table>

### Con más detalle

Burbujas estilo app de Claude, selector de modelo y esfuerzo, medidores de uso (contexto; «5 h» y «Semana» con la
suscripción de Claude, y tokens con los demás), imágenes / captura de zona, historial y modos de permiso
(Preguntar, Plan, Aceptar ediciones, Auto, Bypass). El orbe de Estrela se mueve mientras trabaja y, en reposo, se para
tras un rato sin usar la ventana (*Ajustes › Ventana*).

En una ventana compacta, los controles conservan una fila mientras quepan con etiquetas abreviadas.
Al pasar el cursor por una etiqueta abreviada se ve el texto completo. El menú resalta la opción señalada con el cursor o las flechas.

El asistente puede trabajar en toda tu carpeta personal y tus bibliotecas de Steam, pedir
root con `pkexec` (tu escritorio te pide la contraseña en una ventana) y trae habilidades para tu escritorio (KDE, GNOME
o Hyprland) y los paquetes de tu distro, además de juegos, ProtonDB, diagnóstico y organizar documentos
([`templates/skills/`](templates/skills/): `common/`, `linux/` y `macos/`; la sesión ve las
comunes y las de su sistema y, en Linux, solo las de tu escritorio y tu distro). En macOS pide root con la ventana de contraseña del sistema y trae
habilidades para los ajustes de macOS, Homebrew, diagnóstico y organizar documentos.
Con Claude por suscripción usa también los conectores de la cuenta de claude.ai con la que entres en Estrela.

Estrela va aparte de Claude Code: no usa sus skills (ni las tuyas ni las de fábrica), su memoria, tus `CLAUDE.md` ni los
MCP que agregues con `claude mcp add`, y sus chats no salen en Claude Code (ver [«Dónde viven tus chats»](#dónde-viven-tus-chats)).
Tampoco lee los `CLAUDE.md`, `AGENTS.md` ni `.mcp.json` de tu carpeta personal ni de otras por encima de la suya. Y un
`claude` que arranque desde un comando es el tuyo de Claude Code, con su carpeta y su inicio de sesión, no el de Estrela.

Además de las de serie puedes tener **skills propias** (hasta 15): en *Ajustes > Skills* agregas una carpeta con un
`SKILL.md`, la apagas o la borras, y también puedes pedirle a Estrela que la cree (siempre te pregunta antes, también en
Bypass). Los cambios llegan al siguiente chat.

Usa tu suscripción de Claude, con un inicio de sesión propio de Estrela, o, si prefieres, otro [proveedor](#proveedores).

### Dónde viven tus chats

Estrela guarda sus chats, sus ajustes y su inicio de sesión de Claude en una carpeta suya,
`~/.local/state/claude-panel/claude` (en Linux y en macOS; en macOS la sesión se guarda en el llavero). Claude Code, en la
terminal, sigue usando la suya (`~/.claude`): ninguno ve los chats del otro.

- **Hay que iniciar sesión una vez en Estrela**, aunque ya la tengas en la terminal: lo pide una tarjeta en el chat. Puedes
  usar la misma cuenta u otra, y cerrar sesión en una no cierra la otra. Con una key de API o con GPT no cambia nada.
- **Tus chats anteriores se copian** solos la primera vez que abres esta versión. Los originales no se tocan ni se borran.
  Si algo no se puede copiar, la app abre igual, lo dice en el chat y lo reintenta la próxima vez.
- Las barras «5 h» y «Semana» aparecen con la primera respuesta de cada vez que abres la app.
- Estrela sigue pudiendo trabajar con los archivos de tu carpeta personal, incluidos los de `~/.claude`; lo que no hace es
  cargarlos como su configuración.
- **Para volver atrás**, instala la versión anterior (la 1.8.0: el `.dmg` de
  [Releases](https://github.com/iPapiDiego/estrela/releases), o `git checkout v1.8.0 && scripts/install.sh`) y deja sin
  marcar «Instalar actualizaciones automáticamente». Vuelve a usar la sesión de la terminal y los chats de `~/.claude`;
  los que hayas creado o continuado después solo están en la carpeta de Estrela, que no se borra. Si más adelante
  actualizas otra vez, **lo que hayas escrito en la 1.8.0 después de la primera actualización no pasa** a la versión nueva:
  la copia se hace una sola vez (esos chats siguen en `~/.claude`).

### Ventana, cola y avisos

- **Cola y Detener:** puedes seguir escribiendo mientras trabaja: el mensaje queda en cola (puedes cancelarla) y se envía
  al terminar; si hay varios, salen juntos. Para detenerla, pulsa **Esc** o el botón de detener (aparece cuando la caja de
  escritura está vacía).
- **Avisos:** si no estás mirando la ventana, te avisa con una notificación cuando pide permiso o cuando termina.
- **Tu cuenta de Claude:** con la suscripción puedes iniciar y cerrar sesión (y así cambiar de cuenta) desde
  *Ajustes > Cuenta de Claude*; si falta la sesión, el chat muestra una tarjeta con **Iniciar sesión**. Es la sesión de
  Estrela: la de Claude Code en la terminal no cambia.
- **Ventana:** eliges ancho y alto en *Ajustes > Ventana*, o la estiras desde los bordes; se mueve arrastrando la cabecera.
- **Sesión:** al abrirse retoma tu último chat. Tras 5 minutos sin uso apaga el proceso de Claude Code (o de Codex) para no gastar
  memoria; el siguiente mensaje lo vuelve a arrancar y el chat sigue donde estaba.

## Instalar en macOS

Lo normal en macOS es la app en un `.dmg`: no hace falta Python, `uv` ni clonar nada.
Es para **Mac con Apple silicon** (arm64); no hay versión para Intel.

1. Instala [Claude Code](https://claude.ai/code). Es **obligatorio**, también con otro proveedor (para GPT instala además
   [Codex](#gpt-con-codex)). No hace falta iniciar sesión en la terminal: con Claude por suscripción se entra una vez
   dentro de Estrela, y con una key de API no se entra:

   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```

2. Descarga `claude-panel-X.Y.Z-arm64.dmg` de [Releases](https://github.com/iPapiDiego/estrela/releases/latest),
   ábrelo y **arrastra Estrela a Aplicaciones**. Ábrela desde ahí, no desde el `.dmg`.
3. **El primer arranque:** la app no tiene firma de desarrollador de Apple (ni notarización), así que macOS la
   bloquea la primera vez. Abre *Ajustes del Sistema > Privacidad y seguridad*, baja hasta el aviso de
   «Estrela» y pulsa **Abrir igualmente**. O, desde la terminal, antes de abrirla:
   `xattr -dr com.apple.quarantine "/Applications/Estrela.app"`.
   Es solo esa vez: las actualizaciones que ella misma instala no vuelven a pedirlo.
4. Aparece el icono en la barra de menús. En el primer arranque la app prepara sus notas y skills, y se pone
   para **abrirse al iniciar sesión** (oculta: solo el icono). Se quita en *Ajustes > Aplicación* o en el menú
   del icono.

El uso (abrir, atajo de teclado, permisos de macOS, registro) es el de [«En macOS»](#en-macos), más abajo.

### Actualizar la app del `.dmg`

En *Ajustes > Aplicación* la app avisa de una versión nueva (un punto en el icono de Ajustes, y «Versión X
disponible» con sus notas) y la instala con **Actualizar**: la descarga, comprueba su SHA-256, reemplaza la app y
se vuelve a abrir. Busca una vez al día; **Buscar actualizaciones** lo hace al momento. Solo se baja de los
Releases de este repositorio. Si la app está en una carpeta donde no puede reemplazarse, abre la página del
Release para que la bajes tú. Si Estrela está respondiendo no se reinicia: cuando termine, pulsa **Actualizar** otra vez.

**Instalar actualizaciones automáticamente** (en *Ajustes > Aplicación*, desactivada por defecto): la versión
nueva se descarga sola y se instala cuando eliges «Salir» (sin volver a abrirse) o cuando la ventana lleva unos
minutos oculta, Estrela no está trabajando y no dejaste nada escrito sin enviar (entonces se reabre oculta). Con
la ventana a la vista no interrumpe: dice «Lista para instalar» y espera a **Actualizar**. La primera vez que
arranca la versión nueva te avisa.

Si la abres desde el `.dmg` montado (o macOS la ejecuta aislada tras descargarla), avisa «Mueve Estrela a
Aplicaciones» y no se actualiza ni se abre al iniciar sesión hasta entonces.

### Desinstalar la app del `.dmg`

Desactiva «Abrir al iniciar sesión» en Ajustes, elige «Salir» en su menú y arrastra Estrela a la
papelera. Tus notas, preferencias, skills, memoria y caché quedan en `~/.local/state/claude-panel`, `~/.config/claude-panel` (ahí
están `skills/` y `memory/`) y `~/.cache/claude-panel`; bórralos a mano si no los quieres. Los chats de Estrela están en
`~/.local/state/claude-panel/claude`; lo de Claude Code (`~/.claude`) no se toca. La sesión de Claude que iniciaste en
Estrela queda en el llavero: ciérrala en Ajustes antes de desinstalar si no la quieres ahí.
Las keys de los proveedores siguen en el llavero (servicio `claude-panel`): usa «Borrar key» en *Ajustes > Proveedor*
antes de desinstalar, o bórralas después en «Acceso a Llaveros».
Si antes la instalaste con el script, corre primero `scripts/uninstall.sh`: así no quedan dos apps iguales.

## Qué escritorio y qué distro

| Escritorio | Abrir u ocultar | Capturas | Qué hay que saber |
|---|---|---|---|
| **KDE Plasma 6** | Meta+C | Spectacle | Como siempre. |
| **GNOME 45 a 51** | Super+C (si está ocupado, Super+Shift+C) | el sistema de capturas de GNOME (puede pedir permiso) | Cierra sesión y vuelve a entrar una vez. El icono de la bandeja necesita una extensión AppIndicator. |
| **Hyprland** | Super+C o Super+Shift+C (de fábrica Super+C cierra ventanas, así que suele ser la segunda) | `grim` y `slurp` | El icono solo sale si tu barra tiene bandeja. |
| **Otros** (XFCE, Cinnamon, MATE… y Plasma 5) | creas tú el atajo (el instalador te da la orden) | el sistema de capturas de tu escritorio; Estrela solo puede mirar la pantalla entera | No ve qué app tienes delante, no trae otras al frente ni manda WhatsApp. En Wayland tampoco se queda encima ni recuerda su sitio. |

Si las dos teclas están ocupadas, el instalador no toca ninguna y te explica cómo crear el atajo. En
*Ajustes › Ver y actuar* Estrela dice qué no puede hacer en tu escritorio.

| Distro (y derivadas) | Escribir en otras apps |
|---|---|
| **Fedora** (también Silverblue, Kinoite, Bazzite) | sí; en las atómicas instalas tú los paquetes con `rpm-ostree` y reinicias |
| **Debian** y **Ubuntu** | Ubuntu 26.04 o Debian 14 en adelante; Debian 13 solo con `trixie-backports`; en versiones anteriores, no |
| **Arch** | sí |
| **openSUSE** | Tumbleweed sí; Leap no |

Hace falta `ydotool` 1.0 o más nuevo; sin él, todo lo demás funciona. **NixOS, Alpine, Devuan, Artix y las distros sin
systemd no están admitidas:** el instalador lo dice y no toca nada (`--force` lo intenta).

> La compatibilidad con GNOME, Hyprland y las distros que no son Fedora con KDE es nueva y **todavía no se ha probado en un
> equipo Linux real**. Si algo falla, cuéntalo en [los *issues*](https://github.com/iPapiDiego/estrela/issues).

## Instalar en Linux con el script (y en macOS para desarrollar)

`scripts/install.sh` detecta tu distro y tu escritorio. **Nunca usa `sudo` ni instala paquetes del sistema:** si falta
algo, te escribe la orden exacta, la corres tú y vuelves a ejecutarlo.

### Requisitos en Linux

Primero, una vez, [Claude Code](https://claude.ai/code) y `uv`:

```bash
curl -fsSL https://claude.ai/install.sh | bash   # Claude Code (la sesión se inicia después, en Estrela)
```

| Distro | Qué instalar antes | Si usas KDE, además |
|---|---|---|
| Fedora | `sudo dnf install git python3-pyside6 uv` | `sudo dnf install qt6-qttools spectacle` |
| Debian y Ubuntu | `sudo apt install git curl` y `uv` (abajo) | `sudo apt install qdbus-qt6 kde-spectacle` |
| Arch | `sudo pacman -S --needed git uv` | `sudo pacman -S --needed qt6-tools spectacle` |
| openSUSE | `sudo zypper install git curl` y `uv` (abajo) | `sudo zypper install qt6-tools-qdbus spectacle` |

Donde `uv` no está en la distro (y en las Fedora atómicas): `curl -LsSf https://astral.sh/uv/install.sh | sh`.
En Hyprland, para las capturas, instala además `grim` y `slurp` (el instalador lo avisa).

Luego, la app:

```bash
git clone https://github.com/iPapiDiego/estrela.git ~/.local/share/claude-panel
cd ~/.local/share/claude-panel
scripts/install.sh
```

Fuera de Fedora, el instalador descarga Qt (PySide6) dentro de la carpeta de Estrela; si al final avisa de que faltan
librerías, instálalas con la orden que te da. En GNOME, **cierra sesión y vuelve a entrar** para que cargue su extensión.

### macOS (para desarrollar)

Necesitas [Claude Code](https://claude.ai/code) (la sesión se inicia después, en Estrela) y
[uv](https://docs.astral.sh/uv/). No usa `sudo` ni Homebrew.

```bash
curl -fsSL https://claude.ai/install.sh | bash     # Claude Code
curl -LsSf https://astral.sh/uv/install.sh | sh    # uv (o: brew install uv)
uv python install 3.12                             # el Python que usará la app
git clone https://github.com/iPapiDiego/estrela.git ~/.local/share/claude-panel
cd ~/.local/share/claude-panel
scripts/install.sh
```

`scripts/install.sh --help` muestra todas las opciones.

### En Linux

Se abre con el atajo de la tabla (o «Estrela» en el menú de aplicaciones). Mientras está abierta, su icono está en la
bandeja del sistema, como en la barra de menús de macOS: clic para mostrarla u ocultarla, clic derecho para el menú
(Abrir, Nuevo chat, Ajustes…, Abrir al iniciar sesión, Acerca de, Ayuda y Salir). La ✕ solo la oculta; para cerrarla
del todo, «Salir» en ese menú.

- **Sin bandeja** (GNOME sin AppIndicator, Hyprland sin barra) la ✕ cierra Estrela del todo; la abres otra vez con el
  atajo o el lanzador.
- En GNOME, Hyprland y otros, cerrarla con el atajo de tu escritorio (Alt+F4 o similar) sale de Estrela del todo.

### En macOS

El script es para **desarrollar** en el repositorio (la app del `.dmg` ya trae todo). El instalador crea el `venv`, la app `~/Applications/Estrela.app` y un arranque al iniciar sesión
(oculta: solo el icono en la barra de menús). Para no arrancarla sola: `scripts/install.sh --no-autostart`
(`--autostart` la vuelve a activar). Clónalo fuera de Documentos, Escritorio y Descargas; si no, macOS
pedirá permiso para leer esa carpeta. Hasta la 1.0 la app se llamaba «Claude Panel»: si existe
`~/Applications/Claude Panel.app` y es nuestra (mismo identificador), el instalador la quita y deja solo `Estrela.app`.

- **Abrir:** clic en el icono de la barra de menús, o «Estrela» en Spotlight. Al ocultarla vuelves a la app
  en la que estabas.
- **Menú del icono** (clic derecho o Ctrl+clic): Abrir, Nuevo chat, Ajustes…, Abrir al iniciar sesión, Acerca de,
  Ayuda y Salir. La app del `.dmg` añade «Buscar actualizaciones…».
- **Atajo de teclado:** en Atajos, un atajo con la acción «Abrir app» → Estrela y una tecla; en Raycast,
  un *Hotkey* para «Estrela». Volver a abrirla muestra u oculta la ventana.
- **Permisos de macOS:** pulsa «Permitir» cuando pregunte por las notificaciones (hasta entonces los avisos
  salen a nombre de «Editor de Scripts»). Las capturas y los títulos de las ventanas necesitan «Grabación de
  pantalla» (ver [«Estrela ve tu pantalla»](#estrela-ve-tu-pantalla)).
- **Registros:** *Ayuda > Abrir registros* (ver [«Acerca de y ayuda»](#acerca-de-y-ayuda)).

## Actualizar

La app del `.dmg` se actualiza desde *Ajustes > Aplicación* (arriba). Con el script, en los dos sistemas, el instalador se vuelve a correr (respeta tus notas y, en macOS, tu elección de arranque):

```bash
cd ~/.local/share/claude-panel && git pull && scripts/install.sh
```

Luego reinicia la app: en Linux, `pkill -f '[c]laude_panel'` y ábrela con tu atajo (en GNOME, si la actualización cambió
la extensión, cierra sesión y vuelve a entrar); en macOS, si la habías abierto a mano, ciérrala con «Salir» y ábrela otra vez.

## Desinstalar (script)

```bash
cd ~/.local/share/claude-panel && scripts/uninstall.sh
```

Conserva tus chats, notas, preferencias, skills, memoria y caché, y las keys de los proveedores en el llavero; con
`--purge-data` borra todo eso (en macOS la sesión de Claude queda en el llavero: ciérrala antes en Ajustes). Lo de Claude
Code (`~/.claude`) no se toca. En Linux quita lo que puso en cualquier escritorio, estés en el que estés: el lanzador y el
arranque automático; en KDE, el atajo y la regla de ventana; en GNOME, la extensión y el atajo; en Hyprland, su archivo
`estrela.lua` o `estrela.conf` y la línea que lo carga (deja una copia de tu configuración). Si instalaste una versión vieja en KDE, el icono que
ponía en la barra de arriba lo quita el instalador actual; si desinstalas sin actualizar, quítalo a mano (clic derecho en el
panel → «Entrar en modo de edición» → «Quitar» sobre el icono de Claude).

En Linux, si pulsaste **Activar** en *Ajustes > Ver y actuar*, quedó instalado el servicio `claude-panel-ydotoold` (con `/etc/modules-load.d/claude-panel-uinput.conf`), que es de root: el desinstalador no usa `sudo`, así que no lo quita y te avisa con el comando. Para quitarlo, con la ventana de contraseña del sistema:

```bash
pkexec /bin/sh -c 'systemctl disable --now claude-panel-ydotoold.service; rm -f /etc/systemd/system/claude-panel-ydotoold.service /etc/modules-load.d/claude-panel-uinput.conf; systemctl daemon-reload'
```

`ydotool` y `wl-clipboard` se quedan instalados; si no los usas para otra cosa, quítalos con el gestor de tu distro
(`sudo dnf remove`, `sudo apt remove`, `sudo pacman -R` o `sudo zypper remove`, seguido de `ydotool wl-clipboard`).

## Proveedores

En *Ajustes > Proveedor* eliges con qué IA habla el chat. **Solo uno a la vez**: al cambiar empieza un chat nuevo (el
historial de cada chat es de su proveedor). Cambiar nunca cierra tu sesión de Claude ni borra una key.

| Proveedor | Imágenes y ojo | Búsqueda web | Modo Auto | Notas |
|---|---|---|---|---|
| **Claude** (suscripción) | sí | sí | sí | Usa la sesión que inicias en Estrela y muestra los límites «5 h» y «Semana». |
| **Claude** (API key) | sí | sí | sí | Gasta de tu saldo de la API. Por probar con key real. |
| **DeepSeek** | solo con Flash | sí | no | Pro no ve imágenes. |
| **Kimi** | sí | no | no | |
| **GLM** | no | no | no | Si tu key es del GLM Coding Plan, sus condiciones pueden no permitir usarla en apps de terceros: usa una key de API. |
| **MiniMax** | sí | no | no | La key de su Coding Plan es distinta de la de la API. |
| **GPT** (ChatGPT) | imágenes sí, el ojo todavía no | sí, sin tarjeta | no | Necesita [Codex](#gpt-con-codex). Usa tu cuenta de ChatGPT y muestra sus límites de Codex. |
| **GPT** (API key) | imágenes sí, el ojo todavía no | sí, sin tarjeta | no | Necesita [Codex](#gpt-con-codex). Gasta de tu saldo de la API de OpenAI. |

### Modelos al día

El selector muestra los modelos que ofrece tu proveedor, sin esperar a una versión nueva de Estrela:

| Proveedor | De dónde sale la lista | Qué hay que hacer para ver un modelo nuevo |
|---|---|---|
| **Claude** (suscripción y API key) | La da la CLI de Claude Code al conectar, con la versión que de verdad usa («Opus 5.6») | Tener Claude Code al día |
| **GPT** (ChatGPT) | La da Codex al conectar, para tu cuenta | Nada; si acabas de iniciar sesión, se ve en la siguiente conexión |
| **GPT** (API key) | El catálogo que trae Codex | Actualizar Codex |
| **DeepSeek, Kimi, MiniMax** | Estrela se la pide al proveedor con tu key, como mucho una vez al día | Nada |
| **GLM** | Fija: no documenta cómo pedirla | Actualizar Estrela |

- Lo último que se vio queda guardado (sin la key): sin red se sigue mostrando, y si la respuesta llega rara no cambia nada.
- En DeepSeek, Kimi y MiniMax los modelos nuevos se **suman** a los de serie.
- Si el proveedor retira el modelo que tenías elegido, se usa el de por defecto y el chat lo dice. Tu elección no se borra: si
  vuelve, se recupera la próxima vez que abras Estrela.
- Un modelo nuevo del que el proveedor no dice si ve imágenes se trata como que **no** las ve (MiniMax nunca lo dice).
- El selector no cambia con la lista abierta ni durante una respuesta.

Sin imágenes se apagan adjuntar, pegar, capturar y el ojo (el botón queda tachado y el chat lo explica). Los permisos
(Preguntar, Plan, Aceptar ediciones, Bypass) funcionan igual con todos (GPT tiene las diferencias de abajo); *Auto* solo existe con Claude. Antes de usar un
proveedor la app te muestra lo que no puede hacer.

**Poner una key:** elige el proveedor, pega la key y pulsa **Guardar y probar**: la app hace una petición de un token para
comprobarla y, si funciona, la guarda, te muestra lo que ese proveedor no puede hacer y lo activa si aceptas. «Borrar key» la quita. Cambiar de proveedor usa la que ya
guardaste.

**Dónde vive la key:** solo en el **llavero del sistema** (KWallet o Secret Service en Linux, Llavero en macOS), nunca en un
archivo, en las preferencias, en un registro ni en el entorno de Claude o de Codex (sus comandos no pueden verla con
`printenv`): el programa la pide al llavero cuando la necesita. Sin llavero no se guarda y la app lo dice. En Linux hace falta uno instalado y
desbloqueado.

**Privacidad:** con un proveedor de terceros, lo que escribes, las imágenes y capturas que mandas, lo que Estrela lee con sus
herramientas y el resumen de tu memoria automática van a **ese proveedor**, no a la suscripción de Claude, y se rigen por sus
condiciones y su saldo; con GPT van a OpenAI y con Claude por API key, a la API de Anthropic. El repaso de la memoria usa el proveedor del chat. La app no
muestra dinero. Los proveedores por API muestran los tokens del chat y el contexto. Claude y ChatGPT por
suscripción muestran las ventanas «5 h» y «Semana» de sus respectivos planes cuando hay datos.

Kimi, GLM y MiniMax están probados con servidores locales; todavía no con una key real. Claude por API key real también está
por probar, igual que GPT.

### GPT (con Codex)

GPT funciona con **Codex**, el programa de OpenAI para la terminal, que instalas tú (versión **0.177.4** o más nueva; para que
la memoria aprenda de tus chats de GPT hace falta la **0.179.0** o más nueva):

```bash
npm install -g @openai/codex    # o, con Homebrew: brew install --cask codex
```

En *Ajustes > Proveedor*, elige **OpenAI** y selecciona **Suscripción** o **API key** en su desplegable. El indicador «activo»
marca la fila del proveedor en uso. La selección en Ajustes muestra los controles del modo elegido. Si falta Codex o
necesita actualizarse, Estrela ofrece **Volver a comprobar**.

- **Suscripción:** pulsa **Usar este proveedor**, acepta el aviso y luego pulsa **Iniciar sesión**. Elige tu cuenta en el navegador. En Ajustes
  aparecen la cuenta, su plan cuando está disponible y **Cerrar sesión en Estrela**. Estrela usa su propia carpeta de Codex
  y el llavero del sistema. Si falta la sesión o caduca, el borrador queda listo para reintentar.
- **API key:** pega una key de la API de OpenAI, pulsa **Guardar y probar** y acepta el aviso. Si ya tienes una key guardada,
  puedes pulsar **Usar este proveedor** y aceptar el aviso. Este modo usa el saldo de la API y muestra los tokens del chat y
  el contexto.

Con ChatGPT, pasa el cursor por «5 h» o «Semana» para ver cuándo se reinicia cada ventana si Codex devuelve la fecha.

**La memoria funciona como con los demás proveedores:** al terminar un chat, GPT lee solo lo que tú escribiste y apunta lo
que vale la pena, y en un chat puede consultar lo que recuerda de ti (los chats empezados antes de esto, no). Ten en cuenta:

- El repaso y la consulta piden **Codex 0.179.0** o más nuevo. Con uno más antiguo el chat funciona, pero no se aprende de
  él ni puede consultar tus notas (*Ajustes › Memoria* lo recuerda).
- Con **ChatGPT**, un chat que sigue abierto al cerrar Estrela no se revisa: no se guarda en disco de qué cuenta es. Con API
  key se revisa al abrirla de nuevo.
- Mientras dura, unos segundos, hay un segundo proceso de Codex (~100 a 140 MB).

Lo que **todavía no hace** con GPT:

- El ojo, mirar la pantalla, escribir en otras apps ni mandar mensajes por WhatsApp. Adjuntar, pegar y capturar imágenes sí.
- Skills, conectores MCP ni el modo Auto.
- Sus chats aún no salen en el historial. GPT por API puede retomar el último hilo al abrir Estrela y sigue sin mostrar
  los mensajes anteriores. GPT con ChatGPT empieza un chat nuevo en cada apertura de Estrela.

Permisos con GPT:

- **La búsqueda web no pide permiso:** la hace OpenAI en sus servidores, también en Preguntar y en Plan.
- En macOS pide permiso para **cada comando**, también los que solo leen (un `ls`): Codex usa zsh, y la app solo sabe aprobar solos
  los de bash.

La vía de API se ha probado en macOS con Codex contra un servidor local. Quedan pendientes la validación de las imágenes,
el ingreso real con ChatGPT en macOS y Linux, y la prueba de GPT por API con una cuenta real de OpenAI y en Fedora.

## Abrir al iniciar sesión

Una casilla en *Ajustes > Inicio* (en la app del `.dmg`, *Ajustes > Aplicación*) y en el menú del icono. Muestra lo que de
verdad hay en tu equipo y **empieza desactivada** en Linux (la app empaquetada de macOS la activa en el primer arranque). En
Linux crea `~/.config/autostart/claude-panel.desktop`, que abre la app sin ventana a la vista (en KDE, minimizada; el atajo o
el icono de la bandeja la traen). En Hyprland la casilla también vale: el instalador añade una línea de arranque que la
respeta. En
macOS, el LaunchAgent que la abre oculta. Desmarcarla borra el archivo. Desde el repositorio en macOS hace falta la
`~/Applications/Estrela.app` que crea el instalador: sin ella la casilla sale apagada y dice por qué.

## Permisos

Por defecto Estrela **pregunta antes de cambiar nada**. Dos cosas pasan sin preguntar: los comandos que solo leen
información, como ver el espacio en disco (se desactiva en *Ajustes > Permisos*), y **leer archivos** de tu carpeta
personal y tus bibliotecas de Steam, que lo aprueba el propio Claude Code también con esa casilla apagada (con GPT cambia:
ver [«GPT (con Codex)»](#gpt-con-codex)). Con el candado de la caja de escritura eliges otro modo:
Preguntar, Plan (solo lee y te propone un plan), Aceptar ediciones, Auto o Bypass. El modo elegido se recuerda.

**Permiso global (Bypass).** Estrela actúa sin preguntar: lee, crea, edita y borra archivos, ejecuta comandos,
controla otras apps (escribir y enviar mensajes, hacer clic) y mira tu pantalla. Si lee una página, un archivo o un
mensaje con instrucciones maliciosas, podría seguirlas. Antes de activarlo, una advertencia lo explica y hay que
marcar «Entiendo los riesgos y los acepto».

- Con «Recordarlo al abrir la app» (marcada por defecto) la app vuelve a arrancar en Bypass: lo ves en el candado, que
  está en rojo. Sin ella, dura hasta que cierres la app.
- Crear una skill es lo único que sigue preguntando, también en Bypass.
- Para dejarlo, elige «Preguntar» en el candado; para volver a Bypass hay que aceptar la advertencia otra vez.
- Root sigue pidiendo tu contraseña en la ventana del sistema.
- Bypass solo quita las preguntas de Estrela: macOS puede seguir pidiendo sus propios permisos (Automatización,
  Accesibilidad, Grabación de pantalla, acceso a carpetas) la primera vez que haga falta cada uno.

## Estrela ve tu pantalla

Para trabajar juntos en un documento, un código o un ajuste sin pegar capturas a mano. Funciona en macOS y en
Linux. No graba ni captura de forma continua: solo se captura cuando
Estrela lo necesita para responderte.

- **Qué app tienes delante:** Estrela puede preguntar la app y el título de la ventana (en macOS, también la carpeta
  de Finder o la dirección de la pestaña en Safari, Chrome, Brave, Edge y Arc). Es solo texto y no pide permiso,
  salvo que desactives en Ajustes > Permisos los comandos de solo lectura.
- **Mirar la pantalla:** pídele «mira mi pantalla» o «¿qué ves aquí?». Captura la ventana que tienes delante (o la
  pantalla completa si se lo pides; en macOS, la principal) y antes **te muestra la tarjeta de permiso**. Nunca
  sale el propio panel: solo se aparta si puede salir en la imagen (en macOS, al capturar la pantalla completa; en
  Linux, si está sobre la zona que se recorta, si se captura todo o si no se sabe dónde está). Entonces se oculta unos
  300 ms durante la captura y vuelve a su sitio sin quitarte el teclado.
- **Modo acompañar (el ojo de la cabecera):** encendido, cada mensaje lleva en una línea la app, el título y, en
  macOS, la carpeta o dirección que tienes delante (la verás bajo tu mensaje, junto a 👁) y Estrela puede mirar la
  pantalla **sin preguntar**.
  La app recuerda el ojo al reiniciarse: apágalo si vas a tener delante algo que no quieres que vea.

La imagen y el texto viajan al modelo como parte de la conversación, igual que una captura que adjuntes tú, y quedan
en su historial. El modo de permisos del candado sigue mandando: en Bypass nada pregunta, tampoco esto.

**El permiso de macOS.** Hace falta «Grabación de pantalla»: sin él, Estrela no ve los títulos de las ventanas ni
puede capturar. En *Ajustes* (de Estrela) > *Ver y actuar* está el estado y el botón **Abrir Ajustes**;
activa Estrela en *Privacidad y seguridad > Grabación de pantalla y audio del sistema* y vuelve a abrir la
app. Como no tiene firma de Apple, macOS puede volver a pedirlo después de actualizar, salvo que la versión venga
con la firma estable (ver abajo). La primera vez que consulte
la carpeta de Finder o la dirección del navegador, macOS pregunta aparte si Estrela puede controlar esa app.

## Qué permisos pide la app y para qué

Ninguno se pide al instalar: cada uno aparece la primera vez que hace falta. Si lo niegas, solo falla esa función.
En *Ajustes* (de Estrela) > *Ver y actuar* está el estado de los que se pueden mirar, con un botón para abrir el
apartado y **Restablecer permisos** si macOS los dejó mal.

### macOS

| Permiso (Ajustes del Sistema > Privacidad y seguridad) | Para qué | Si falta |
|---|---|---|
| **Grabación de pantalla y audio del sistema** | Capturar la pantalla o una ventana (`look_at_screen`, la captura de `whatsapp_send`) y leer los títulos de las ventanas. | Estrela no ve títulos ni puede capturar; la herramienta explica cómo concederlo. |
| **Accesibilidad** | Escribir y pulsar teclas en otras apps (`type_text`, `press_keys`, `whatsapp_send`), con System Events. | Esas tres herramientas devuelven un error con las instrucciones. |
| **Automatización** (una vez por app) | Preguntar a Finder, Safari, Chrome, Brave, Edge o Arc la carpeta o la URL que tienes delante, y a System Events para actuar. | Estrela sigue viendo la app y el título, pero no la carpeta ni la URL. |
| **Contactos** | Buscar el teléfono de un contacto cuando le pides un mensaje de WhatsApp por su nombre. | Hay que dar el teléfono (`phone`) o Estrela lo busca dentro de WhatsApp. |
| **Archivos y carpetas** (Escritorio, Documentos, Descargas, unidades externas) | Leer y editar tus documentos cuando se lo pides. | macOS pregunta al tocar la carpeta; si dices que no, Estrela no puede abrirla. |

Como la app no tiene firma de Apple, macOS puede volver a pedir Grabación de pantalla y Accesibilidad tras
actualizar, salvo que la versión venga con la firma estable (`docs/publicar-version.md`). Con el modo Bypass, Estrela
deja de preguntar, pero macOS sigue pidiendo estos permisos.

### Linux

No hay ventanas de permisos como en macOS. Lo que sí hace falta:

| Qué | Para qué | Cómo |
|---|---|---|
| **`ydotool`** 1.0 o más nuevo (servicio `ydotoold`) | Escribir y pulsar teclas en otras apps (`type_text`, `press_keys`, `whatsapp_send`). | *Ajustes > Ver y actuar > Activar*: una sola vez, con la ventana de contraseña del sistema (`pkexec`, nunca `sudo`). Instala el paquete con el gestor de tu distro (en las atómicas solo te dice la orden) y el servicio `claude-panel-ydotoold`; para quitarlo, mira «Desinstalar». Con `ydotool` 0.1 o sin paquete, lo dice. |
| **`wl-clipboard`** (`wl-copy` y `wl-paste`) | Pegar texto sin perder lo que tenías copiado. | Lo instala el mismo botón; `scripts/install.sh` avisa si falta. |
| **Capturas y ventana activa** | Mirar la pantalla y saber qué app tienes delante. | KDE: Spectacle y KWin (vienen con Plasma). Hyprland: `grim` y `slurp`. GNOME y otros: el sistema de capturas del escritorio (puede pedir permiso). En GNOME, además, la extensión de Estrela. |
| **`pkexec` y su agente** | Que puedas escribir la contraseña cuando algo necesita root. | Viene con KDE y GNOME; en Hyprland y otros hay que tener uno en marcha (por ejemplo `hyprpolkitagent`). |

Sin `ydotool`, Estrela sigue viendo la pantalla y las herramientas de actuar explican qué falta.

## Acerca de y ayuda

En *Ajustes > Acerca de* y desde el menú del icono (Linux y macOS):

- **Acerca de:** versión, autor (Diego AP, iPapiDiego), licencia MIT, el código en GitHub y las versiones de
  Claude Code, del SDK, de Python y de Qt. **Copiar información** las copia para pegarlas donde haga falta.
- **Reportar un problema:** abre un *issue* en GitHub ya relleno con esas versiones. No lleva tu nombre, tu correo
  ni rutas de tu equipo; revísalo y envíalo tú.
- **Notas de la versión:** la página del Release (en español, de `docs/notas-version/`).
- **Abrir registros:** lo que la app escribe cuando algo falla. En macOS, `~/Library/Logs/claude-panel.log` (la
  app del `.dmg` siempre; con el script, cuando arranca al iniciar sesión); en Linux,
  `$XDG_RUNTIME_DIR/claude-panel.log`. Si la lanzas desde una terminal, los mensajes salen en la terminal.

## Estructura

```
src/claude_panel/
  core/        lógica: puente con el SDK, uso, imágenes, historial (sin widgets)
  ui/          components/ (piezas), views/ (pantallas), window.py (las une)
  theme/       colores, iconos, estilo y el orbe
  system/      notificaciones, captura y ventana activa
scripts/       install.sh y uninstall.sh (detectan el sistema; lo de cada uno en install/ y uninstall/),
               toggle.sh (abrir/ocultar: con KWin en KDE, por D-Bus en el resto), linux_desktop.py (GNOME y Hyprland),
               build-dmg.sh y claude-panel.spec (el .dmg de macOS),
               make-screenshots.py (las capturas de docs/img/)
gnome-extension/  la extensión de GNOME que coloca la ventana y sabe qué app tienes delante
docs/          arquitectura, componentes, cómo agregar funciones y decisiones
tests/         pruebas (pytest)
```

Más detalle en [`docs/`](docs/); cómo sacar una versión: [`docs/publicar-version.md`](docs/publicar-version.md). Para programar con Claude, mira [`CLAUDE.md`](CLAUDE.md). Mejoras planeadas: [`ROADMAP.md`](ROADMAP.md).

## Desarrollo

```bash
uv pip install --python venv/bin/python -e . ruff pytest pytest-timeout pytest-xdist
venv/bin/ruff check src tests scripts && venv/bin/pytest -q    # rápidas
venv/bin/pytest -q -m "" -n auto                               # todas, como en CI (Linux y macOS), en paralelo
scripts/build-dmg.sh                                           # solo macOS: dist/claude-panel-X.Y.Z-arm64.dmg
venv/bin/python scripts/make-screenshots.py                    # solo macOS (pantalla Retina): rehace docs/img/
```

## Licencia

[MIT](LICENSE) © 2026 Diego AP ([iPapiDiego](https://github.com/iPapiDiego)).
