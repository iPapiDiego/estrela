"""GNOME and Hyprland for install.sh and uninstall.sh: the extension, the window rule, the start line and Super+C.

`linux_desktop.py gnome-install|gnome-remove|hypr-install|hypr-remove REPO`. Only the standard library: the uninstaller
runs it with the python of the system. Nothing runs as root. A key already in use is never taken (with Super+C busy,
Super+Shift+C is used if free), the user's
configuration files are copied before they change (links stay links), and removing takes out only what is ours.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

UUID = "estrela@claudepanel.github.io"
EXTENSION_FILES = ("metadata.json", "extension.js")

MEDIA_KEYS = "org.gnome.settings-daemon.plugins.media-keys"
SHORTCUT_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/estrela/"
SHORTCUT = f"{MEDIA_KEYS}.custom-keybinding:{SHORTCUT_PATH}"
BINDING_SCHEMAS = (
    "org.gnome.shell.keybindings",
    "org.gnome.desktop.wm.keybindings",
    "org.gnome.mutter.keybindings",
    "org.gnome.mutter.wayland.keybindings",
    MEDIA_KEYS,
)

MARK = "Estrela: lo escribe scripts/install.sh"
CLASS = "claude-panel"


def ok(text: str) -> None:
    print(f"  \033[32m✓\033[0m {text}")


def warn(text: str) -> None:
    print(f"  \033[33m!\033[0m {text}")


def printable(text: str) -> str:
    """Names and commands of the user's configuration go to the terminal: no control characters."""
    return "".join(c if c.isprintable() else " " for c in text)


def run(*command: str) -> str | None:
    """What the program printed, or None if it is missing or fails."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def back_up(path: Path, suffix: str) -> Path:
    """A copy next to the file (the content, if it is a link); an older copy is never replaced."""
    copy = path.with_name(path.name + suffix)
    if copy.exists():
        copy = path.with_name(f"{path.name}{suffix}-{datetime.now():%Y%m%d-%H%M%S-%f}")
    shutil.copy2(path, copy)
    return copy


# ------------------------------------------------------------ GNOME
def extension_folder() -> Path:
    data = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(data) / "gnome-shell" / "extensions" / UUID


def gsettings(*args: str) -> str | None:
    return run("gsettings", *args)


def get_list(schema: str, key: str) -> list[str] | None:
    text = gsettings("get", schema, key)
    if text is None:
        return None
    try:
        value = ast.literal_eval(text.strip().removeprefix("@as "))
    except (ValueError, SyntaxError):
        return None
    return value if isinstance(value, list) and all(isinstance(v, str) for v in value) else None


def get_text(schema: str, key: str) -> str:
    text = (gsettings("get", schema, key) or "").strip()
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text
    return value if isinstance(value, str) else text


def quoted(text: str) -> str:
    """A GVariant string."""
    escaped = text.replace("\\", "\\\\").replace("'", "\\'")
    return "'" + "".join(c if c.isprintable() else f"\\U{ord(c):08x}" for c in escaped) + "'"


def set_list(schema: str, key: str, values: list[str]) -> bool:
    text = "[" + ", ".join(quoted(v) for v in values) + "]" if values else "@as []"
    return gsettings("set", schema, key, text) is not None


def is_key(binding: str, modifiers: set[str]) -> bool:
    """Whether the accelerator is C with exactly those modifiers, in any order."""
    binding = binding.lower().replace("<mod4>", "<super>")
    return set(re.findall(r"<(\w+)>", binding)) == modifiers and binding.rsplit(">", 1)[-1] == "c"


def key_owner(paths: list[str], modifiers: set[str]) -> str | None:
    """Who has that key: a shortcut of the user's or one of the system; None if it is free."""
    for path in paths:
        schema = f"{MEDIA_KEYS}.custom-keybinding:{path}"
        if is_key(get_text(schema, "binding"), modifiers):
            return get_text(schema, "name") or get_text(schema, "command")
    for schema in BINDING_SCHEMAS:
        for line in (gsettings("list-recursively", schema) or "").splitlines():
            parts = line.split(" ", 2)
            if len(parts) == 3 and any(is_key(b, modifiers) for b in re.findall(r"""['"](<[^'"]*)['"]""", parts[2])):
                return f"{parts[1]} ({schema})"
    return None


def install_extension(source: Path) -> None:
    folder = extension_folder()
    if folder.is_symlink():
        warn(f"{folder} es un enlace tuyo: no lo toco.")
        return
    folder.mkdir(parents=True, exist_ok=True)
    for name in EXTENSION_FILES:
        target = folder / name
        if not target.is_symlink():
            shutil.copyfile(source / name, target)
    ok("extensión de GNOME copiada")


def enable_extension() -> None:
    if (gsettings("get", "org.gnome.shell", "disable-user-extensions") or "").strip() == "true":
        warn(
            "Las extensiones de usuario están desactivadas en GNOME (disable-user-extensions): la de Estrela no se "
            "cargará hasta que las actives en la app Extensiones. No lo cambio."
        )
    enabled = get_list("org.gnome.shell", "enabled-extensions")
    disabled = get_list("org.gnome.shell", "disabled-extensions")
    done = enabled is not None and (
        UUID in enabled or set_list("org.gnome.shell", "enabled-extensions", [*enabled, UUID])
    )
    if done and disabled and UUID in disabled:
        done = set_list("org.gnome.shell", "disabled-extensions", [u for u in disabled if u != UUID])
    if done:
        ok("extensión de GNOME activada")
    else:
        warn(f"No pude activar la extensión: después de volver a entrar, ejecuta «gnome-extensions enable {UUID}».")


def add_shortcut(command: str) -> None:
    by_hand = f"créalo en Configuración > Teclado > Atajos personalizados, con la orden: {command}"
    paths = get_list(MEDIA_KEYS, "custom-keybindings")
    if paths is None:
        warn(f"No pude usar gsettings para el atajo Super+C: {by_hand}")
        return
    if SHORTCUT_PATH in paths:  # ours: the key the user may have changed stays
        if get_text(SHORTCUT, "command") != command:
            gsettings("set", SHORTCUT, "command", quoted(command))
        ok(f"atajo de Estrela ({get_text(SHORTCUT, 'binding') or 'sin tecla: la quitaste'})")
        return
    keys, binding = "Super+C", "<Super>c"
    owner = key_owner(paths, {"super"})
    if owner is not None:
        if key_owner(paths, {"super", "shift"}) is not None:
            warn(f"Super+C ya está en uso por «{printable(owner)}», y Super+Shift+C también: no los cambio.")
            print(f"      Para abrir Estrela con otra tecla, {by_hand}")
            return
        warn(f"Super+C ya está en uso por «{printable(owner)}»: no lo cambio.")
        keys, binding = "Super+Shift+C", "<Super><Shift>c"
    values = (("name", "Estrela"), ("command", command), ("binding", binding))
    done = all(gsettings("set", SHORTCUT, key, quoted(value)) is not None for key, value in values)
    if done and set_list(MEDIA_KEYS, "custom-keybindings", [*paths, SHORTCUT_PATH]):
        ok(f"atajo {keys}")
    else:
        warn(f"No pude crear el atajo {keys}: {by_hand}")


def gnome_install(repo: Path) -> None:
    toggle = repo / "scripts" / "toggle.sh"
    install_extension(repo / "gnome-extension" / UUID)
    enable_extension()
    add_shortcut(shlex.quote(str(toggle)))
    warn("Cierra la sesión y vuelve a entrar una vez: GNOME solo carga la extensión al iniciar sesión.")


def gnome_remove(repo: Path) -> None:
    folder = extension_folder()
    installed = folder.exists()
    if folder.is_symlink():
        if folder.resolve().is_relative_to(repo.resolve()):
            folder.unlink()
    elif installed:
        shutil.rmtree(folder)
    changed = False
    for key in ("enabled-extensions", "disabled-extensions"):
        values = get_list("org.gnome.shell", key)
        if values and UUID in values:
            changed |= set_list("org.gnome.shell", key, [u for u in values if u != UUID])
    paths = get_list(MEDIA_KEYS, "custom-keybindings")
    if paths and SHORTCUT_PATH in paths:
        set_list(MEDIA_KEYS, "custom-keybindings", [p for p in paths if p != SHORTCUT_PATH])
        gsettings("reset-recursively", SHORTCUT)
        changed = True
    if installed or changed:
        ok("extensión y atajo de GNOME")
    if installed and paths is None:
        warn("GNOME: no pude usar gsettings; si quedó el atajo de Estrela, quítalo en Configuración > Teclado.")


# ------------------------------------------------------------ Hyprland
def hypr_folder() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "hypr"


def hypr_json(command: str):
    try:
        return json.loads(run("hyprctl", command, "-j") or "")
    except ValueError:
        return None


def hypr_version() -> tuple[int, int] | None:
    answer = hypr_json("version")
    texts = [str(answer.get("version") or answer.get("tag") or "")] if isinstance(answer, dict) else []
    for text in texts or [run("Hyprland", "--version") or ""]:
        found = re.search(r"(\d+)\.(\d+)", text)
        if found:
            return int(found[1]), int(found[2])
    return None


def lua_quoted(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + "".join(f"\\{ord(c):03d}" if ord(c) < 32 or ord(c) == 127 else c for c in escaped) + '"'


def hypr_command(lua: bool, command: str) -> str:
    """The command as our file holds it (in hyprlang one # starts a comment)."""
    return lua_quoted(command) if lua else command.replace("#", "##")


def bind_line(lua: bool, mods: str, command: str, key: str = "C") -> str:
    if lua:
        return f'hl.bind("{" + ".join([*mods.split(), key])}", hl.dsp.exec_cmd({hypr_command(lua, command)}))'
    return f"bind = {mods}, {key}, exec, {hypr_command(lua, command)}"


def start_line(lua: bool, command: str) -> str:
    """Runs once when Hyprland starts; toggle.sh does nothing unless «Abrir al iniciar sesión» is on."""
    if lua:
        return f'hl.on("hyprland.start", function () hl.exec_cmd({lua_quoted(command + " autostart")}) end)'
    return f"exec-once = {hypr_command(lua, command)} autostart"


def rule_line(lua: bool, version: tuple[int, int] | None) -> str:
    if lua:
        return f'hl.window_rule({{ match = {{ class = "^({CLASS})$" }}, float = true }})'
    if version is not None and version < (0, 53):
        return f"windowrule = float, class:^({CLASS})$"
    return f"windowrule = match:class ^({CLASS})$, float on"


def hypr_mods(text: str) -> set[str]:
    """The modifiers named in a text, as Hyprland reads them (by the words it holds)."""
    words = {"SUPER": ("SUPER", "MOD4", "WIN", "LOGO", "META"), "SHIFT": ("SHIFT",), "CTRL": ("CTRL", "CONTROL")}
    words["ALT"] = ("ALT", "MOD1")
    text = text.upper()
    return {name for name, spellings in words.items() if any(word in text for word in spellings)}


def config_bind(lua: bool, text: str, mods: str) -> str | None:
    """What the main config binds to C with those modifiers: its action, or None. It is read, never run."""
    wanted = set(mods.split())
    if lua:
        local = dict(re.findall(r"""^\s*local\s+(\w+)\s*=\s*["']([^"'\n]*)["']""", text, re.M))
        pattern = r"""^\s*hl\.bind\(\s*(?:(\w+)\s*\.\.\s*)?["']([^"'\n]*)["']\s*,\s*(.*)$"""
        for name, keys, action in re.findall(pattern, text, re.M):
            *held, key = (local.get(name, "") + keys).split("+")
            if key.strip().upper() == "C" and hypr_mods(" ".join(held)) == wanted:
                return action
        return None
    variables = dict(re.findall(r"^\s*\$(\w+)\s*=\s*([^#\n]*)", text, re.M))
    for held, action in re.findall(r"^\s*bind[a-z]*\s*=\s*([^,\n]*),\s*c\s*,(.*)$", text, re.M | re.I):
        for name, value in sorted(variables.items(), key=lambda item: -len(item[0])):
            held = held.replace(f"${name}", value.strip())
        if hypr_mods(held) == wanted:
            return action.strip()
    return None


def running_bind(toggle: str, mods: str) -> str | None:
    """What the running Hyprland has on C with those modifiers that is not ours."""
    modmask = 65 if "SHIFT" in mods else 64  # Super is 64 and Shift 1
    binds = hypr_json("binds")
    for bind in binds if isinstance(binds, list) else []:
        if not isinstance(bind, dict) or bind.get("modmask") != modmask or bind.get("submap"):
            continue
        action, arg = str(bind.get("dispatcher", "")), str(bind.get("arg", ""))
        if str(bind.get("key", "")).lower() == "c" and toggle not in arg:
            # a bind written in Lua says only its number
            return "un atajo de tu configuración" if action == "__lua" else f"{action}, {arg}"
    return None


def our_bind(lua: bool, old: str) -> tuple[str, str, str] | None:
    """The shortcut our file already has: (modifiers, key, line). The user may have changed its key."""
    pattern = r"""hl\.bind\(\s*"([^"]*)"\s*,""" if lua else r"bind[a-z]*\s*=\s*([^,]*),\s*([^,]+?)\s*,"
    for line in old.split("\n"):
        found = re.match(pattern, line.strip())
        if not found or "toggle.sh" not in line:
            continue
        if lua:
            *held, key = [part.strip() for part in found[1].split("+")]
            return " ".join(held), key, line
        return found[1].strip(), found[2], line
    return None


def include_line(lua: bool, own: Path) -> str:
    if lua:  # without pcall a missing module would break the rest of the user's file
        return 'pcall(require, "estrela")'
    home = Path.home()
    return f"source = {'~/' + own.relative_to(home).as_posix() if own.is_relative_to(home) else own}"


def included(lua: bool, text: str) -> bool:
    pattern = r"""^[^-\n]*require\s*[,(]\s*["']estrela["']""" if lua else r"^\s*source\s*=.*/estrela\.conf\s*$"
    return re.search(pattern, text, re.M) is not None


def comment_line(lua: bool) -> str:
    return f"{'--' if lua else '#'} Estrela (lo quita scripts/uninstall.sh)"


def hypr_install(repo: Path) -> None:
    toggle = str(repo / "scripts" / "toggle.sh")
    command = shlex.quote(toggle)
    folder, version = hypr_folder(), hypr_version()
    status = hypr_json("status")
    provider = status.get("configProvider") if isinstance(status, dict) else None
    lua = provider == "lua" or (
        provider is None and (folder / "hyprland.lua").is_file() and (version is None or version >= (0, 55))
    )
    main = folder / ("hyprland.lua" if lua else "hyprland.conf")
    by_hand = f"añade a tu configuración: {bind_line(lua, 'SUPER', command)}"
    if "\n" in toggle or "\r" in toggle:
        warn("La ruta de Estrela tiene saltos de línea: no puedo escribir el atajo.")
        return
    if not main.is_file() or (not lua and (version is None or version >= (0, 57))):
        # creating the other file, or writing a syntax nobody reads, would break the user's session
        warn(f"No sé qué configuración lee tu Hyprland ({folder}): no toco nada. Para el atajo, {by_hand}")
        return
    own = folder / ("estrela.lua" if lua else "estrela.conf")
    old = own.read_text(encoding="utf-8", errors="replace") if own.is_file() else ""
    if own.exists() and MARK not in old:
        warn(f"{own} ya existe y no es de Estrela: no lo toco. Para el atajo, {by_hand}")
        return
    text = main.read_text(encoding="utf-8", errors="replace")
    comment = "--" if lua else "#"
    lines = [f"{comment} {MARK} y lo quita scripts/uninstall.sh. Se reescribe al actualizar."]
    lines.append(rule_line(lua, version))
    lines.append(start_line(lua, command))
    ours = our_bind(lua, old)
    occupant = shortcut = keys = None
    if ours is not None:
        mods, key, line = ours
        # the key our file already has stays, unless it is one of ours that the main config has taken since
        if not (key.upper() == "C" and hypr_mods(mods) <= {"SUPER", "SHIFT"} and config_bind(lua, text, mods)):
            shortcut = line if hypr_command(lua, command) in line else bind_line(lua, mods, command, key)
            keys = "+".join([*(m.capitalize() for m in mods.split()), key.upper()])
    if shortcut is None:
        for mods, name in (("SUPER", "Super+C"), ("SUPER SHIFT", "Super+Shift+C")):
            taken = config_bind(lua, text, mods)
            # what runs on the key we already had is our own bind (Lua does not say its command)
            if taken is None and not (ours and ours[1].upper() == "C" and hypr_mods(ours[0]) == set(mods.split())):
                taken = running_bind(toggle, mods)
            if taken is None:
                shortcut, keys = bind_line(lua, mods, command), name
                break
            occupant = occupant or taken
    if shortcut is not None:
        lines.append(shortcut)
    content = "\n".join(lines) + "\n"
    if content != old:
        own.write_text(content, encoding="utf-8")
    if not included(lua, text):
        back_up(main, ".bak-estrela")
        data = main.read_bytes()
        gap = b"" if not data or data.endswith(b"\n") else b"\n"
        with open(main, "ab") as handle:  # through a link, which stays one
            handle.write(gap + f"{comment_line(lua)}\n{include_line(lua, own)}\n".encode())
    ok(f"regla de ventana de Hyprland ({own})")
    if occupant is not None:
        also = "" if shortcut else ", y Super+Shift+C también"
        warn(f"Super+C ya está en uso ({printable(occupant)}){also}: no lo toco.")
    if shortcut is not None:
        ok(f"atajo {printable(keys)}")
    else:
        print(f"      Para abrir Estrela con otra tecla, añade en {main}: {bind_line(lua, 'SUPER ALT', command)}")


def hypr_remove(repo: Path) -> None:
    folder = hypr_folder()
    removed = False
    for lua in (True, False):
        main = folder / ("hyprland.lua" if lua else "hyprland.conf")
        own = folder / ("estrela.lua" if lua else "estrela.conf")
        ours = own.is_file() and MARK in own.read_text(encoding="utf-8", errors="replace")
        if main.is_file():
            lines = main.read_bytes().splitlines(keepends=True)
            include, comment = include_line(lua, own).encode(), comment_line(lua).encode()
            drop = set()
            for i, line in enumerate(lines):
                after_comment = i > 0 and lines[i - 1].strip() == comment
                if line.strip() == include and (ours or after_comment):
                    drop |= {i, i - 1} if after_comment else {i}
            if drop:
                back_up(main, ".bak-estrela-uninstall")
                main.write_bytes(b"".join(line for i, line in enumerate(lines) if i not in drop))
                removed = True
        if ours:
            own.unlink()
            removed = True
    if removed:
        ok("regla y atajo de Hyprland")


COMMANDS = {
    "gnome-install": gnome_install,
    "gnome-remove": gnome_remove,
    "hypr-install": hypr_install,
    "hypr-remove": hypr_remove,
}

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in COMMANDS:
        sys.exit(f"uso: linux_desktop.py {'|'.join(COMMANDS)} carpeta-del-repositorio")
    try:
        COMMANDS[sys.argv[1]](Path(sys.argv[2]))
    except OSError as error:  # a read-only or broken configuration must not stop the rest of the script
        warn(f"No pude terminar: {printable(str(error))}")
