"""Acting in other apps: typing, shortcuts and WhatsApp, on macOS and Linux (Wayland).

The functions that build commands are pure and take the platform, as capture.capture_command does;
the coroutines at the end run them with active_window.run_program. Typing goes through the clipboard
(the previous one is saved and put back), after bringing the app to the front and checking that it is.

macOS: one osascript per action, with System Events (needs Accessibility). Waiting for an app is a short
loop that checks it is in front, never a fixed sleep. Linux: ydotool for the keys (its daemon is turned on
once, see ACTIVATE_SCRIPT), wl-copy and wl-paste for the clipboard, and the desktop's backend to bring an
app to the front (window_backend.py; on KDE a one-shot KWin script).
"""

import asyncio
import ctypes
import ctypes.util
import functools
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import time
from dataclasses import dataclass
from urllib.parse import quote

from PySide6.QtCore import QProcess

from claude_panel import config
from claude_panel.system import active_window, bundle, kwin_watch
from claude_panel.system.active_window import OPEN, OSASCRIPT, run_program

TCCUTIL = "/usr/bin/tccutil"
WL_COPY, WL_PASTE, YDOTOOL, XDG_OPEN, PKEXEC = "wl-copy", "wl-paste", "ydotool", "xdg-open", "pkexec"
# System Settings > Privacy & Security > Accessibility
ACCESSIBILITY_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
TCC_SERVICES = ("ScreenCapture", "Accessibility")  # what "Restablecer permisos" resets

ACTION_TIMEOUT_S = 20.0  # one osascript or ydotool call
CONTACTS_TIMEOUT_S = 10.0  # a big address book takes a while
FRONT_WAIT_S = 2.0  # most an app gets to come to the front
POLL_S = 0.05
PASTE_SETTLE_S = 0.25  # the app reads the clipboard after Cmd+V: wait before putting the old one back
UI_SETTLE_S = 0.4  # once an app is in front, before it takes keys (WhatsApp draws its chat)
SEARCH_SETTLE_S = 0.8  # WhatsApp: the results of a search
WEB_TITLE_WAIT_S = 15.0  # Linux: the browser opens WhatsApp Web
WEB_LOAD_S = 6.0  # ...and WhatsApp Web loads the chat
LINUX_FRONT_SETTLE_S = 0.25  # KWin activates asynchronously and nobody says when it is done
MAX_KEYS = 10  # shortcuts in one press_keys

WHATSAPP_APP = "WhatsApp"
WHATSAPP_WEB = "https://web.whatsapp.com/send"
WHATSAPP_APP_URL = "whatsapp://send"

# A socket owned by the user, made by ACTIVATE_SCRIPT (the default one of ydotoold belongs to root)
YDOTOOL_SOCKET = "/run/claude-panel-ydotoold/socket"
SERVICE = "claude-panel-ydotoold.service"
TERMINALS = ("konsole", "kitty", "alacritty", "foot", "wezterm", "xterm", "terminal")

ACCESSIBILITY_HELP = (
    "macOS no deja a Estrela escribir en otras apps. Para concederlo: Ajustes del Sistema > "
    "Privacidad y seguridad > Accesibilidad, activa Estrela (o «Abrir Ajustes» en Ajustes > Ver y actuar) "
    "y vuelve a intentarlo."
)
LINUX_HELP = "Pídele al usuario que abra Ajustes > Ver y actuar y pulse «Activar» (pide la contraseña una vez)."


@dataclass
class Outcome:
    ok: bool
    text: str


# ------------------------------------------------------------ AppleScript text
_ESCAPES = {"\\": "\\\\", '"': '\\"', "\n": "\\n", "\r": "\\r", "\t": "\\t", "\u2028": "\\n", "\u2029": "\\n"}


def applescript_quote(text: str) -> str:
    """The text as an AppleScript string literal: quotes, backslashes and line breaks escaped.

    Unicode goes as it is (osascript reads UTF-8); other control characters have no place in a
    literal and are dropped.
    """
    return '"' + "".join(_ESCAPES.get(c, c) for c in text if c in _ESCAPES or (c >= " " and c != "\x7f")) + '"'


# ------------------------------------------------------------ keys
# AppleScript "key code" values (ANSI keyboard) and Linux input-event-codes (KEY_*)
_MAC_CODES = {
    "enter": 36, "tab": 48, "space": 49, "backspace": 51, "escape": 53, "delete": 117,
    "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
}  # fmt: skip
_LINUX_CODES = {
    "enter": 28, "tab": 15, "space": 57, "backspace": 14, "escape": 1, "delete": 111,
    "left": 105, "right": 106, "down": 108, "up": 103, "home": 102, "end": 107, "pageup": 104, "pagedown": 109,
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63, "f6": 64, "f7": 65, "f8": 66,
    "f9": 67, "f10": 68, "f11": 87, "f12": 88,
    "-": 12, "=": 13, ",": 51, ".": 52, "/": 53, ";": 39, "'": 40, "[": 26, "]": 27, "\\": 43,
    **dict(zip("qwertyuiop", range(16, 26), strict=True)),
    **dict(zip("asdfghjkl", range(30, 39), strict=True)),
    **dict(zip("zxcvbnm", range(44, 51), strict=True)),
    **dict(zip("1234567890", range(2, 12), strict=True)),
}  # fmt: skip
_LINUX_MODIFIERS = {"ctrl": 29, "shift": 42, "alt": 56, "super": 125}
_KEY_ALIASES = {
    "return": "enter", "esc": "escape", "del": "backspace", "supr": "delete", "forwarddelete": "delete",
    "arrowleft": "left", "arrowright": "right", "arrowup": "up", "arrowdown": "down",
    "pgup": "pageup", "pgdn": "pagedown", "spacebar": "space", "plus": "=", "minus": "-",
}  # fmt: skip
# the modifier as the user writes it -> (macOS, Linux). "cmd" is the shortcut key of each system.
_MODIFIERS = {
    "cmd": ("command", "ctrl"), "command": ("command", "ctrl"),
    "ctrl": ("control", "ctrl"), "control": ("control", "ctrl"),
    "alt": ("option", "alt"), "option": ("option", "alt"), "opt": ("option", "alt"),
    "shift": ("shift", "shift"),
    "super": ("command", "super"), "win": ("command", "super"), "meta": ("command", "super"),
}  # fmt: skip


@dataclass(frozen=True)
class Combo:
    """One shortcut. Its modifiers are in the words of the platform (command, option; ctrl, alt, super)."""

    modifiers: tuple[str, ...]
    key: str  # one character, or a name of the tables above


def parse_keys(spec: str, platform: str) -> list[Combo]:
    """ "cmd+s", "ctrl+shift+t", "enter", or several apart ("cmd+a delete"); ValueError says what is wrong."""
    words = [word for word in re.split(r"[\s,]+", spec.strip()) if word]
    if not words:
        raise ValueError("No indicaste ninguna tecla.")
    if len(words) > MAX_KEYS:
        raise ValueError(f"Demasiadas teclas de una vez (máximo {MAX_KEYS}).")
    mac = platform == "macos"
    table = _MAC_CODES if mac else _LINUX_CODES
    combos = []
    for word in words:
        *names, key = word.split("+")
        key = key.lower()
        key = _KEY_ALIASES.get(key, key)
        modifiers = []
        for name in names:
            found = _MODIFIERS.get(name.lower())
            if found is None:
                raise ValueError(f"No conozco el modificador «{name}» (usa cmd, ctrl, alt o shift).")
            if found[0 if mac else 1] not in modifiers:
                modifiers.append(found[0 if mac else 1])
        if key not in table and not (mac and len(key) == 1 and key.isprintable()):
            raise ValueError(f"No conozco la tecla «{key}».")
        combos.append(Combo(tuple(modifiers), key))
    return combos


def mac_key_statement(combo: Combo) -> str:
    """The System Events line that presses it: key code for named keys, keystroke for characters."""
    using = f" using {{{', '.join(m + ' down' for m in combo.modifiers)}}}" if combo.modifiers else ""
    if combo.key in _MAC_CODES:
        return f"key code {_MAC_CODES[combo.key]}{using}"
    return f"keystroke {applescript_quote(combo.key)}{using}"


def ydotool_key_args(combos: list[Combo]) -> list[str]:
    """Arguments for "ydotool key": modifiers down, the key down and up, modifiers up."""
    args = ["key"]
    for combo in combos:
        codes = [_LINUX_MODIFIERS[m] for m in combo.modifiers]
        key = _LINUX_CODES[combo.key]
        args += [f"{c}:1" for c in codes] + [f"{key}:1", f"{key}:0"] + [f"{c}:0" for c in reversed(codes)]
    return args


def paste_combo(platform: str, app: str) -> Combo:
    """Cmd+V; on Linux Ctrl+V, but Ctrl+Shift+V in a terminal."""
    if platform == "macos":
        return Combo(("command",), "v")
    if any(name in app.lower() for name in TERMINALS):
        return Combo(("ctrl", "shift"), "v")
    return Combo(("ctrl",), "v")


# ------------------------------------------------------------ macOS scripts
def _front_block(app: str) -> str:
    """AppleScript: bring the process forward and fail unless it is in front within FRONT_WAIT_S."""
    tries = round(FRONT_WAIT_S / POLL_S)
    return f"""set targetName to {applescript_quote(app)}
try
    tell application "System Events" to set frontmost of process targetName to true
on error
    try
        tell application targetName to activate
    end try
end try
set isFront to false
repeat {tries} times
    tell application "System Events"
        set frontProcess to first application process whose frontmost is true
        set frontNames to {{name of frontProcess, displayed name of frontProcess}}
        if frontNames contains targetName then set isFront to true
    end tell
    if isFront then exit repeat
    delay {POLL_S}
end repeat
if not isFront then error "No pude traer " & targetName & " al frente." number 1
delay {UI_SETTLE_S}
"""


_SAVE_CLIPBOARD = """set savedClipboard to missing value
try
    set savedClipboard to the clipboard as record
end try
"""
_RESTORE_CLIPBOARD = """try
    if savedClipboard is missing value then
        set the clipboard to ""
    else
        set the clipboard to savedClipboard
    end if
end try
"""
_ENTER = f'tell application "System Events" to key code {_MAC_CODES["enter"]}\n'


def _with_clipboard_restored(body: str) -> str:
    """The body between saving the clipboard and putting it back, also when the body fails."""
    indented = "".join(f"    {line}\n" if line else "\n" for line in body.splitlines())
    return (
        f"{_SAVE_CLIPBOARD}try\n{indented}on error errText number errNumber\n"
        f"{_RESTORE_CLIPBOARD}error errText number errNumber\nend try\n{_RESTORE_CLIPBOARD}"
    )


def mac_paste_body(text: str) -> str:
    """Put the text on the clipboard and paste it into whatever is in front."""
    return f"""set the clipboard to {applescript_quote(text)}
tell application "System Events" to keystroke "v" using {{command down}}
delay {PASTE_SETTLE_S}
"""


def mac_type_script(text: str, app: str, press_enter: bool) -> str:
    return _with_clipboard_restored(_front_block(app) + mac_paste_body(text) + (_ENTER if press_enter else ""))


def mac_keys_script(combos: list[Combo], app: str) -> str:
    presses = "".join(f'tell application "System Events" to {mac_key_statement(c)}\ndelay 0.05\n' for c in combos)
    return _front_block(app) + presses


def mac_whatsapp_script(phone: str | None, name: str, message: str, send: bool) -> str:
    """Open the chat and write the message. With a phone, by link (it brings the text written); else by search."""
    if phone:
        url = whatsapp_url("macos", phone, message)
        return f"open location {applescript_quote(url)}\n" + _front_block(WHATSAPP_APP) + (_ENTER if send else "")
    search = (
        'tell application "System Events" to keystroke "f" using {command down}\n'
        + mac_paste_body(name)
        + _ENTER
        + f"delay {SEARCH_SETTLE_S}\n"
        + mac_paste_body(message)
        + (_ENTER if send else "")
    )
    return _with_clipboard_restored(_front_block(WHATSAPP_APP) + search)


# ------------------------------------------------------------ WhatsApp
def normalize_phone(raw: str) -> str | None:
    """A phone as the digits of E.164 (no plus), or None: without a country code (+ or 00) it cannot be dialed."""
    text = raw.strip()
    digits = re.sub(r"\D", "", text)
    if digits.startswith("00") and not text.startswith("+"):
        digits = digits[2:]
    elif not text.startswith("+"):
        return None
    return digits if 7 <= len(digits) <= 15 and not digits.startswith("0") else None


def whatsapp_url(platform: str, phone: str, text: str) -> str:
    """The link that opens that chat with the text written: the app on macOS, WhatsApp Web on Linux."""
    digits = normalize_phone(phone)
    if digits is None:
        raise ValueError(f"Teléfono no válido: {phone!r}")
    base = WHATSAPP_APP_URL if platform == "macos" else WHATSAPP_WEB
    return f"{base}?phone={digits}&text={quote(text, safe='')}"


@dataclass(frozen=True)
class Contact:
    name: str
    phones: tuple[str, ...]  # as the address book has them


def contacts_script(name: str) -> str:
    """AppleScript: "name<TAB>phone" for each phone of every contact whose name contains the text."""
    return f"""tell application "Contacts"
    set found to {{}}
    repeat with candidate in (every person whose name contains {applescript_quote(name)})
        set personName to name of candidate
        set phoneList to phones of candidate
        if (count of phoneList) is 0 then set end of found to personName & tab & ""
        repeat with phoneItem in phoneList
            set end of found to personName & tab & (value of phoneItem)
        end repeat
    end repeat
    set AppleScript's text item delimiters to linefeed
    return found as text
end tell
"""


def parse_contacts(output: str) -> list[Contact]:
    """The lines of contacts_script, grouped by name (the same name twice is one contact)."""
    people: dict[str, list[str]] = {}
    for line in output.splitlines():
        name, _, phone = line.partition("\t")
        name, phone = name.strip(), phone.strip()
        if not name:
            continue
        phones = people.setdefault(name, [])
        if phone and phone not in phones:
            phones.append(phone)
    return [Contact(name, tuple(phones)) for name, phones in people.items()]


def contact_phone(contact: Contact) -> str | None:
    """The first phone of the contact that has a country code, with its plus."""
    return next((f"+{digits}" for phone in contact.phones if (digits := normalize_phone(phone))), None)


# ------------------------------------------------------------ Linux: the window in front and ydotool
def kwin_front_script(app: str) -> str:
    """KWin JS that gives the keyboard to a window by class or title (an exact match first)."""
    return f"""const TARGET = {json.dumps(app.lower())};
let found = null;
for (const w of workspace.windowList()) {{
  if (!w.normalWindow || String(w.resourceClass) === {json.dumps(config.APP_ID)}) continue;
  const cls = String(w.resourceClass).toLowerCase(), cap = String(w.caption).toLowerCase();
  if (cls === TARGET || cap === TARGET) {{ found = w; break; }}
  if (!found && (cls.indexOf(TARGET) >= 0 || cap.indexOf(TARGET) >= 0)) found = w;
}}
if (found) {{
  if (found.minimized) found.minimized = false;
  workspace.activeWindow = found;
}}
"""


def kwin_activate(app: str) -> bool:
    """KDE: run that script. Blocks on D-Bus."""
    return kwin_watch.run_once(kwin_front_script(app))


def socket_answers(path: str) -> bool:
    """Whether a datagram socket is there and this user may write to it (nothing is sent)."""
    try:
        if not stat.S_ISSOCK(os.stat(path).st_mode):
            return False
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as probe:
            probe.connect(path)
        return True
    except OSError:
        return False


def ydotool_socket(env=None) -> str | None:
    """The socket of ydotoold that answers, or None."""
    env = os.environ if env is None else env
    runtime = env.get("XDG_RUNTIME_DIR")
    candidates = [env.get("YDOTOOL_SOCKET"), YDOTOOL_SOCKET, f"{runtime}/.ydotool_socket" if runtime else None]
    return next((path for path in [*candidates, "/tmp/.ydotool_socket"] if path and socket_answers(path)), None)


def missing_typing_programs() -> list[str]:
    """Linux: the packages still to install (ydotool, wl-clipboard)."""
    missing = [] if shutil.which(YDOTOOL) else ["ydotool"]
    return missing + ([] if shutil.which(WL_COPY) and shutil.which(WL_PASTE) else ["wl-clipboard"])


def typing_ready() -> bool:
    """Linux: ydotool and wl-clipboard are installed and ydotoold answers. macOS asks nothing here."""
    return config.PLATFORM == "macos" or (not missing_typing_programs() and ydotool_socket() is not None)


# The one-time setup, run as root through pkexec (never sudo). It gets the user's ids as $1 and $2, and
# goes in "bash -c", not as a file: a file the user can write must not be run as root.
ACTIVATE_SCRIPT = """\
set -eu
uid=$1
gid=$2
for id in "$uid" "$gid"; do
  case "$id" in
    *[!0-9]*|"") echo "uid o gid no válidos" >&2; exit 2 ;;
  esac
done
need=""
command -v ydotoold >/dev/null 2>&1 || need="$need ydotool"
command -v wl-copy >/dev/null 2>&1 || need="$need wl-clipboard"
failed() { echo "No se pudo instalar$need: quizá tu distribución no tiene ese paquete" >&2; exit 8; }
if [ -n "$need" ]; then
  if [ -e /run/ostree-booted ]; then
    echo "Sistema atómico: ejecuta «rpm-ostree install$need», reinicia y vuelve a pulsar Activar" >&2
    exit 7
  elif command -v dnf >/dev/null 2>&1; then
    dnf install -y $need || failed
  elif command -v apt-get >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y $need || failed
  elif command -v pacman >/dev/null 2>&1; then
    pacman -S --noconfirm --needed $need || failed
  elif command -v zypper >/dev/null 2>&1; then
    zypper --non-interactive install $need || failed
  else
    echo "Instala$need con el gestor de paquetes de tu sistema" >&2
    exit 3
  fi
fi
daemon=$(command -v ydotoold) || {
  echo "No quedó instalado ydotoold: el ydotool de tu sistema es antiguo (0.1.x) o el paquete no lo trae" >&2
  exit 8
}
# 0.1.x (Debian 12, older Ubuntu) has one fixed socket and none of these options: no service that would only fail
limit=""
command -v timeout >/dev/null 2>&1 && limit="timeout 5"  # one that ignores --help would run for ever, as root
case "$($limit "$daemon" --help 2>&1 </dev/null || true)" in
  *--socket-path*) ;;
  *)
    echo "La versión de ydotool de tu sistema es antigua (0.1.x) y no sirve: hace falta la 1.0 o más nueva" >&2
    exit 6
    ;;
esac
modprobe uinput || true
echo uinput > /etc/modules-load.d/claude-panel-uinput.conf
cat > /etc/systemd/system/@SERVICE@ <<UNIT
[Unit]
Description=ydotoold para Estrela (escribir en otras apps)

[Service]
ExecStart=$daemon --socket-path=@SOCKET@ --socket-perm=0600 --socket-own=$uid:$gid
RuntimeDirectory=claude-panel-ydotoold
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now @SERVICE@
for _ in $(seq 1 50); do
  [ -S @SOCKET@ ] && break
  sleep 0.1
done
[ -S @SOCKET@ ] || { echo "ydotoold no creó su socket" >&2; exit 4; }
[ "$(stat -c %u @SOCKET@)" = "$uid" ] || { echo "El socket no es del usuario" >&2; exit 5; }
echo listo
""".replace("@SERVICE@", SERVICE).replace("@SOCKET@", YDOTOOL_SOCKET)


def activation_command(uid: int, gid: int) -> tuple[str, list[str]]:
    """What the "Activar" button runs: the script above as root, asked for with pkexec."""
    return PKEXEC, ["/bin/bash", "-c", ACTIVATE_SCRIPT, "claude-panel", str(uid), str(gid)]


def start_activation(on_finished) -> QProcess:
    """Run the setup; on_finished(ok, message) when it ends (the password window is pkexec's)."""
    process = QProcess()
    program, args = activation_command(os.getuid(), os.getgid())

    def done(code, _status):
        lines = bytes(process.readAllStandardOutput()).decode(errors="replace").strip().splitlines()
        ok = code == 0 and typing_ready()
        on_finished(ok, "" if ok else (lines[-1] if lines else "No se pudo activar."))

    def failed(error):
        if error == QProcess.FailedToStart:
            on_finished(False, "No encontré pkexec.")

    process.finished.connect(done)
    process.errorOccurred.connect(failed)
    process.setProcessChannelMode(QProcess.MergedChannels)
    process.start(program, args)
    return process


# ------------------------------------------------------------ macOS permissions
@functools.cache
def _ax():
    """ApplicationServices and CoreFoundation, with the types of what we call."""
    ax = ctypes.cdll.LoadLibrary(ctypes.util.find_library("ApplicationServices"))
    cf = ctypes.cdll.LoadLibrary(ctypes.util.find_library("CoreFoundation"))
    pointer = ctypes.c_void_p
    ax.AXIsProcessTrusted.restype, ax.AXIsProcessTrusted.argtypes = ctypes.c_bool, []
    ax.AXIsProcessTrustedWithOptions.restype, ax.AXIsProcessTrustedWithOptions.argtypes = ctypes.c_bool, [pointer]
    cf.CFDictionaryCreate.restype = pointer
    cf.CFDictionaryCreate.argtypes = [
        pointer,
        ctypes.POINTER(pointer),
        ctypes.POINTER(pointer),
        ctypes.c_long,
        pointer,
        pointer,
    ]
    cf.CFRelease.restype, cf.CFRelease.argtypes = None, [pointer]
    return ax, cf


def accessibility_access() -> bool:
    """Whether macOS lets this app press keys in others; Linux asks nothing here."""
    return config.PLATFORM != "macos" or _ax()[0].AXIsProcessTrusted()


def request_accessibility(prompt: bool = True) -> bool:
    """Have macOS show its Accessibility prompt (once; it also lists the app); True if already granted."""
    if config.PLATFORM != "macos":
        return True
    ax, cf = _ax()
    key = ctypes.c_void_p.in_dll(ax, "kAXTrustedCheckOptionPrompt")
    value = ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue" if prompt else "kCFBooleanFalse")
    key_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
    value_callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
    keys, values = (ctypes.c_void_p * 1)(key.value), (ctypes.c_void_p * 1)(value.value)
    options = cf.CFDictionaryCreate(None, keys, values, 1, key_callbacks, value_callbacks)
    try:
        return bool(ax.AXIsProcessTrustedWithOptions(options))
    finally:
        cf.CFRelease(options)


def open_accessibility_settings() -> None:
    QProcess.startDetached(OPEN, [ACCESSIBILITY_SETTINGS_URL])


def tccutil_commands(bundle_id: str = bundle.BUNDLE_ID) -> list[tuple[str, list[str]]]:
    """One "tccutil reset" per permission the app asks for."""
    return [(TCCUTIL, ["reset", service, bundle_id]) for service in TCC_SERVICES]


def reset_permissions() -> bool:
    """macOS: forget the answers to screen recording and Accessibility, so they are asked again.

    Needed when an update changes the signature and macOS keeps a grant that no longer matches.
    """
    if config.PLATFORM != "macos":
        return False
    ok = True
    for program, args in tccutil_commands():
        try:
            ok = subprocess.run([program, *args], capture_output=True, timeout=10).returncode == 0 and ok
        except (OSError, subprocess.TimeoutExpired):
            ok = False
    return ok


# ------------------------------------------------------------ running the actions
def system_not_ready() -> str | None:
    """Why the actions cannot run here yet, and what to do about it; None if they can."""
    if config.PLATFORM == "macos":
        return None if accessibility_access() else ACCESSIBILITY_HELP
    missing = missing_typing_programs()
    if missing:
        return f"Faltan programas para escribir en otras apps: {', '.join(missing)}. {LINUX_HELP}"
    return None if ydotool_socket() else f"ydotoold no responde. {LINUX_HELP}"


async def _wait_for(condition, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= end:
            return False
        await asyncio.sleep(POLL_S)
    return True


def _in_front(target: str) -> bool:
    info = active_window.frontmost_window()
    return info is not None and (target.lower() in info.app.lower() or target.lower() in info.title.lower())


async def target_app(app: str | None) -> str | None:
    """The app to act on: the one asked for, else the one the user has in front (never the panel)."""
    if app and app.strip():
        return app.strip()
    info = active_window.frontmost_window()
    return info.app if info and info.app else None


async def _bring_to_front_linux(app: str) -> bool:
    """Have the desktop activate the window, wait until it reports it, and a moment more."""
    from claude_panel.system import window_backend  # it brings widgets: core/ imports this module

    if not await asyncio.to_thread(window_backend.backend().activate_app, app):
        return False
    found = await _wait_for(lambda: _in_front(app), FRONT_WAIT_S)
    await asyncio.sleep(LINUX_FRONT_SETTLE_S)  # the panel may still hold the keyboard
    return found


async def _osascript(script: str, timeout: float = ACTION_TIMEOUT_S) -> bytes | None:
    return await run_program(OSASCRIPT, ["-e", script], timeout)


async def _ydotool(args: list[str]) -> bool:
    env = {**os.environ, "YDOTOOL_SOCKET": ydotool_socket() or YDOTOOL_SOCKET}
    return await run_program(YDOTOOL, args, ACTION_TIMEOUT_S, env=env, capture=False) is not None


def _failed(app: str) -> Outcome:
    hint = (
        " Comprueba que esté abierta y que Estrela tenga el permiso de Accesibilidad."
        if config.PLATFORM == "macos"
        else ""
    )
    return Outcome(False, f"No pude actuar en {app}.{hint}")


async def type_text(text: str, app: str | None, press_enter: bool) -> Outcome:
    """Paste the text into the app (the one asked for or the one in front) and put the clipboard back."""
    target = await target_app(app)
    if target is None:
        return Outcome(False, "No sé en qué app escribir: dime cuál (parámetro app).")
    note = ""
    if config.PLATFORM == "macos":
        if await _osascript(mac_type_script(text, target, press_enter)) is None:
            return _failed(target)
    else:
        failure, note = await _type_linux(text, target, press_enter)
        if failure:
            return failure
    return Outcome(True, f"Escrito en {target} ({len(text)} caracteres){' y Enter' if press_enter else ''}.{note}")


async def _type_linux(text: str, target: str, press_enter: bool) -> tuple[Outcome | None, str]:
    """(the failure, a note): the failure is None when it worked."""
    if not await _bring_to_front_linux(target):
        return Outcome(False, f"No pude traer {target} al frente (¿está abierta?)."), ""
    listing = await run_program(WL_PASTE, ["--list-types"], ACTION_TIMEOUT_S) or b""
    types = listing.decode(errors="replace").split()
    saved = None
    if any(kind.startswith("text/") or kind in ("UTF8_STRING", "STRING") for kind in types):
        saved = await run_program(WL_PASTE, ["--no-newline"], ACTION_TIMEOUT_S)
    lost = bool(types) and saved is None  # an image or files: they cannot be handed back
    try:
        copied = await run_program(
            WL_COPY, ["--type", "text/plain"], ACTION_TIMEOUT_S, stdin=text.encode(), capture=False
        )
        if copied is None:
            return Outcome(False, "No pude usar el portapapeles (wl-copy)."), ""
        if not await _ydotool(ydotool_key_args([paste_combo("linux", target)])):
            return Outcome(False, "ydotool no pudo pulsar las teclas."), ""
        await asyncio.sleep(PASTE_SETTLE_S)
        if press_enter and not await _ydotool(ydotool_key_args(parse_keys("enter", "linux"))):
            return Outcome(False, "ydotool no pudo pulsar Enter."), ""
    finally:
        if saved is not None:
            await run_program(WL_COPY, ["--type", "text/plain"], ACTION_TIMEOUT_S, stdin=saved, capture=False)
        elif not lost:
            await run_program(WL_COPY, ["--clear"], ACTION_TIMEOUT_S, capture=False)
    return None, " El portapapeles tenía algo que no es texto y no pude devolverlo." if lost else ""


async def press_keys(keys: str, app: str | None) -> Outcome:
    """Press shortcuts ("cmd+s") in the app (the one asked for or the one in front)."""
    try:
        combos = parse_keys(keys, config.PLATFORM)
    except ValueError as error:
        return Outcome(False, str(error))
    target = await target_app(app)
    if target is None:
        return Outcome(False, "No sé en qué app pulsar las teclas: dime cuál (parámetro app).")
    if config.PLATFORM == "macos":
        if await _osascript(mac_keys_script(combos, target)) is None:
            return _failed(target)
    else:
        if not await _bring_to_front_linux(target):
            return Outcome(False, f"No pude traer {target} al frente (¿está abierta?).")
        if not await _ydotool(ydotool_key_args(combos)):
            return Outcome(False, "ydotool no pudo pulsar las teclas.")
    return Outcome(True, f"Pulsado {keys.strip()} en {target}.")


async def find_contact(name: str) -> list[Contact] | None:
    """macOS: the contacts of the address book with that name; None if it could not be read."""
    output = await _osascript(contacts_script(name), CONTACTS_TIMEOUT_S)
    return None if output is None else parse_contacts(output.decode(errors="replace"))


def _bad_phone(phone: str) -> Outcome:
    return Outcome(False, f"El teléfono {phone!r} no es válido: pásalo con código de país (+593…).")


async def whatsapp_send(contact: str, message: str, send: bool, phone: str | None) -> Outcome:
    """Open the chat with that person and write the message; send it unless send is False.

    The text of a success starts with "Enviado a" or "Escrito sin enviar a" and names who it went to,
    with the number when there is one.
    """
    if phone and normalize_phone(phone) is None:
        return _bad_phone(phone)
    if config.PLATFORM == "macos":
        return await _whatsapp_mac(contact, message, send, phone)
    return await _whatsapp_linux(contact, message, send, phone)


def _sent(recipient: str, send: bool, phone: str | None = None) -> Outcome:
    """The number goes in the answer: the phone, not the name, is what really opens the chat."""
    digits = normalize_phone(phone) if phone else None
    who = f"{recipient} (+{digits})" if digits else recipient
    return Outcome(True, f"Enviado a {who}." if send else f"Escrito sin enviar a {who}.")


async def _whatsapp_mac(contact: str, message: str, send: bool, phone: str | None) -> Outcome:
    recipient = contact
    if not phone:
        people = await find_contact(contact)  # None: no permission or no Contacts: the search will do
        if people and len(people) > 1:
            options = "; ".join(f"{p.name} ({', '.join(p.phones) or 'sin teléfono'})" for p in people)
            return Outcome(
                False, f"Hay varios contactos que coinciden con «{contact}»: {options}. Pregunta al usuario a cuál."
            )
        if people:
            recipient, phone = people[0].name, contact_phone(people[0])
    if await _osascript(mac_whatsapp_script(phone, recipient, message, send)) is None:
        return Outcome(
            False,
            "No pude usar WhatsApp. Comprueba que esté instalada, abierta y con la sesión iniciada, "
            "y que Estrela tenga el permiso de Accesibilidad.",
        )
    return _sent(recipient, send, phone)


async def _whatsapp_linux(contact: str, message: str, send: bool, phone: str | None) -> Outcome:
    if not phone:
        return Outcome(
            False,
            f"Necesito el teléfono de {contact} (con código de país, +593…) para abrir WhatsApp Web: "
            "pregúntaselo al usuario.",
        )
    if await run_program(XDG_OPEN, [whatsapp_url("linux", phone, message)], ACTION_TIMEOUT_S, capture=False) is None:
        return Outcome(False, "No pude abrir el navegador (xdg-open).")
    if not await _wait_for(lambda: _in_front("whatsapp"), WEB_TITLE_WAIT_S):
        return Outcome(False, "No vi WhatsApp Web al frente. ¿Está la sesión iniciada en el navegador?")
    await asyncio.sleep(WEB_LOAD_S)
    if send and not await _ydotool(ydotool_key_args(parse_keys("enter", "linux"))):
        return Outcome(False, "ydotool no pudo pulsar Enter.")
    return _sent(contact, send, phone)
