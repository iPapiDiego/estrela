"""Acting in other apps (system/desktop_actions.py): the commands it builds and how it runs them.

Nothing here touches a real desktop: programs are recorded by a fake run_program, and the
clipboard, KWin and the keys are only words.
"""

import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from claude_panel import config
from claude_panel.system import active_window, kwin_watch
from claude_panel.system import desktop_actions as da
from claude_panel.system.active_window import WindowInfo
from conftest import program, wait_for


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------ AppleScript text
@pytest.mark.parametrize(
    ("text", "literal"),
    [
        ("hola", '"hola"'),
        ('dijo "sí"', '"dijo \\"sí\\""'),
        ("c:\\carpeta", '"c:\\\\carpeta"'),
        ("uno\ndos\r\ttres", '"uno\\ndos\\r\\ttres"'),
        ("ñandú 日本語 🎉", '"ñandú 日本語 🎉"'),
        ("a\x00b\x1bc\x7f", '"abc"'),  # no place for control characters in a literal
        ("a\u2028b", '"a\\nb"'),
    ],
)
def test_applescript_quote(text, literal):
    assert da.applescript_quote(text) == literal


def test_an_injection_attempt_stays_inside_the_literal():
    quoted = da.applescript_quote('x" & (do shell script "rm x") & "')
    assert quoted == '"x\\" & (do shell script \\"rm x\\") & \\""'


# ------------------------------------------------------------ keys
def test_cmd_is_the_shortcut_key_of_each_system():
    assert da.parse_keys("cmd+s", "macos") == [da.Combo(("command",), "s")]
    assert da.parse_keys("cmd+s", "linux") == [da.Combo(("ctrl",), "s")]
    assert da.parse_keys("ctrl+w", "linux") == [da.Combo(("ctrl",), "w")]
    assert da.parse_keys("ctrl+w", "macos") == [da.Combo(("control",), "w")]  # the real Control key
    assert da.parse_keys("Cmd+Shift+T", "macos") == [da.Combo(("command", "shift"), "t")]
    assert da.parse_keys("alt+tab", "macos") == [da.Combo(("option",), "tab")]
    assert da.parse_keys("alt+tab", "linux") == [da.Combo(("alt",), "tab")]


def test_named_keys_and_several_shortcuts():
    assert da.parse_keys("Return", "linux") == [da.Combo((), "enter")]
    assert da.parse_keys("esc", "macos") == [da.Combo((), "escape")]
    assert da.parse_keys("cmd+a, delete", "macos") == [da.Combo(("command",), "a"), da.Combo((), "delete")]
    assert da.parse_keys("ctrl+plus", "linux") == [da.Combo(("ctrl",), "=")]


@pytest.mark.parametrize(
    ("spec", "problem"),
    [
        ("", "ninguna tecla"),
        ("  ", "ninguna tecla"),
        ("hyper+s", "modificador «hyper»"),
        ("cmd+", "tecla «»"),
        ("cmd+ñ", "tecla «ñ»"),  # no code for it in the Linux table
        ("a " * 11, "Demasiadas"),
    ],
)
def test_wrong_keys_say_what_is_wrong(spec, problem):
    with pytest.raises(ValueError, match=problem):
        da.parse_keys(spec, "linux")


def test_macos_types_any_single_character():
    [combo] = da.parse_keys("cmd+ñ", "macos")
    assert da.mac_key_statement(combo) == 'keystroke "ñ" using {command down}'


@pytest.mark.parametrize(
    ("spec", "statement"),
    [
        ("cmd+s", 'keystroke "s" using {command down}'),
        ("cmd+shift+z", 'keystroke "z" using {command down, shift down}'),
        ("ctrl+w", 'keystroke "w" using {control down}'),
        ("enter", "key code 36"),
        ("esc", "key code 53"),
        ("cmd+left", "key code 123 using {command down}"),
        ("f5", "key code 96"),
    ],
)
def test_macos_statements(spec, statement):
    [combo] = da.parse_keys(spec, "macos")
    assert da.mac_key_statement(combo) == statement


@pytest.mark.parametrize(
    ("spec", "args"),
    [
        ("ctrl+s", ["key", "29:1", "31:1", "31:0", "29:0"]),
        ("cmd+s", ["key", "29:1", "31:1", "31:0", "29:0"]),
        ("ctrl+shift+t", ["key", "29:1", "42:1", "20:1", "20:0", "42:0", "29:0"]),
        ("enter", ["key", "28:1", "28:0"]),
        ("esc", ["key", "1:1", "1:0"]),
        ("alt+f4", ["key", "56:1", "62:1", "62:0", "56:0"]),
        ("ctrl+a delete", ["key", "29:1", "30:1", "30:0", "29:0", "111:1", "111:0"]),
    ],
)
def test_ydotool_arguments(spec, args):
    assert da.ydotool_key_args(da.parse_keys(spec, "linux")) == args


def test_paste_is_ctrl_shift_v_in_a_terminal():
    assert da.paste_combo("macos", "Terminal") == da.Combo(("command",), "v")
    assert da.paste_combo("linux", "kate") == da.Combo(("ctrl",), "v")
    assert da.paste_combo("linux", "org.kde.konsole") == da.Combo(("ctrl", "shift"), "v")


# ------------------------------------------------------------ macOS scripts
def test_waiting_for_the_app_is_a_short_loop_and_fails_if_it_never_comes():
    script = da.mac_keys_script(da.parse_keys("cmd+s", "macos"), "WordCraft")
    assert 'set targetName to "WordCraft"' in script
    assert f"repeat {round(da.FRONT_WAIT_S / da.POLL_S)} times" in script  # at most 2 s, checking
    assert "whose frontmost is true" in script and "exit repeat" in script
    assert 'error "No pude traer " & targetName' in script  # never types into the wrong app
    assert script.index("whose frontmost") < script.index('keystroke "s"')
    assert da.FRONT_WAIT_S <= 2.0


def test_one_osascript_does_the_typing_and_puts_the_clipboard_back():
    script = da.mac_type_script('Hola "mundo" ñ\nfin', "Notas", press_enter=True)
    assert 'set the clipboard to "Hola \\"mundo\\" ñ\\nfin"' in script
    assert 'keystroke "v" using {command down}' in script
    assert script.index("keystroke") < script.index("key code 36")  # Enter after the paste
    assert script.count("set the clipboard to savedClipboard") == 2  # at the end and when it fails
    assert "on error errText number errNumber" in script and "error errText number errNumber" in script
    assert "key code 36" not in da.mac_type_script("x", "Notas", press_enter=False)


def test_whatsapp_with_a_phone_goes_by_link():
    script = da.mac_whatsapp_script("+593991234567", "Jimmy", "hola & adiós", send=True)
    assert 'open location "whatsapp://send?phone=593991234567&text=hola%20%26%20adi%C3%B3s"' in script
    assert 'set targetName to "WhatsApp"' in script and script.rstrip().endswith("key code 36")
    assert "key code 36" not in da.mac_whatsapp_script("+593991234567", "Jimmy", "hola", send=False)


def test_whatsapp_without_a_phone_searches_for_the_name():
    script = da.mac_whatsapp_script(None, "Jimmy", "hola", send=True)
    order = [script.index(text) for text in ('keystroke "f"', 'clipboard to "Jimmy"', 'clipboard to "hola"')]
    assert order == sorted(order)
    assert script.count("key code 36") == 2  # opens the chat, and sends
    assert "open location" not in script
    assert script.count("key code 36") == da.mac_whatsapp_script(None, "J", "h", send=False).count("key code 36") + 1


# ------------------------------------------------------------ WhatsApp
@pytest.mark.parametrize(
    ("raw", "digits"),
    [
        ("+593 99 123 4567", "593991234567"),
        ("+1 (415) 555-2671", "14155552671"),
        ("00593991234567", "593991234567"),
        ("+52 1 55 1234 5678", "5215512345678"),
        ("0991234567", None),  # no country code: it cannot be dialed
        ("991234567", None),
        ("+12", None),
        ("+" + "9" * 16, None),
        ("+0123456789", None),
        ("", None),
        ("nada", None),
    ],
)
def test_normalize_phone(raw, digits):
    assert da.normalize_phone(raw) == digits


def test_whatsapp_url_per_platform():
    assert da.whatsapp_url("macos", "+593 99 123 4567", "hola") == "whatsapp://send?phone=593991234567&text=hola"
    assert (
        da.whatsapp_url("linux", "+593991234567", "¿Vamos? a=b&c #1")
        == "https://web.whatsapp.com/send?phone=593991234567&text=%C2%BFVamos%3F%20a%3Db%26c%20%231"
    )
    with pytest.raises(ValueError, match="Teléfono no válido"):
        da.whatsapp_url("macos", "0991234567", "hola")


def test_contacts_script_escapes_the_name():
    script = da.contacts_script('Ji"mmy')
    assert 'whose name contains "Ji\\"mmy"' in script and 'tell application "Contacts"' in script


def test_contacts_are_grouped_by_name():
    output = "Jimmy Pérez\t+593 99 123 4567\nJimmy Pérez\t022345678\nJimmy Pérez\t+593 99 123 4567\nJimmy López\t\n\n"
    assert da.parse_contacts(output) == [
        da.Contact("Jimmy Pérez", ("+593 99 123 4567", "022345678")),
        da.Contact("Jimmy López", ()),
    ]
    assert da.parse_contacts("") == []


def test_the_phone_of_a_contact_is_the_first_with_a_country_code():
    assert da.contact_phone(da.Contact("A", ("022345678", "+593 99 123 4567"))) == "+593991234567"
    assert da.contact_phone(da.Contact("A", ("022345678",))) is None
    assert da.contact_phone(da.Contact("A", ())) is None


# ------------------------------------------------------------ Linux: KWin and ydotool
def test_the_kwin_script_looks_for_class_or_title_and_activates():
    js = da.kwin_front_script('Ka"te')
    assert 'const TARGET = "ka\\"te";' in js
    assert "w.resourceClass" in js and "w.caption" in js
    assert "workspace.activeWindow = found;" in js
    assert 'String(w.resourceClass) === "claude-panel"' in js  # never the panel itself


def test_a_one_shot_kwin_script_is_loaded_run_and_unloaded(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)

    def call(path, interface, method, *args):
        calls.append((method, *args))
        return [7] if method == "loadScript" else []

    monkeypatch.setattr(kwin_watch, "_call", call)
    assert kwin_watch.run_once("print(1);")
    methods = [c[0] for c in calls]
    assert methods == ["unloadScript", "loadScript", "run", "unloadScript"]
    assert (tmp_path / "claude-panel-once.js").read_text() == "print(1);"


def test_a_one_shot_kwin_script_without_kwin_says_no(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(kwin_watch, "_call", lambda *a: None)
    assert kwin_watch.run_once("x") is False


def listening_socket():
    """A datagram socket like ydotoold's, on a short path (macOS cuts them at ~100 characters)."""
    folder = tempfile.mkdtemp(prefix="yd")
    path = os.path.join(folder, "s")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    server.bind(path)
    return server, path


def test_ydotoold_answers_when_its_socket_takes_connections(tmp_path):
    server, path = listening_socket()
    try:
        assert da.socket_answers(path)
        assert da.ydotool_socket({"YDOTOOL_SOCKET": path}) == path
    finally:
        server.close()
    assert not da.socket_answers(str(tmp_path / "missing"))
    plain = tmp_path / "plain"
    plain.write_text("")
    assert not da.socket_answers(str(plain))  # a file is not a socket


def test_no_socket_means_not_ready(monkeypatch, tmp_path):
    monkeypatch.setattr(da, "YDOTOOL_SOCKET", str(tmp_path / "none"))
    monkeypatch.setattr(da, "socket_answers", lambda path: False)
    assert da.ydotool_socket({"XDG_RUNTIME_DIR": str(tmp_path)}) is None


def test_typing_is_ready_when_the_programs_and_the_socket_are_there(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "linux")
    present = {"ydotool", "wl-copy", "wl-paste"}
    monkeypatch.setattr(da.shutil, "which", lambda name: f"/usr/bin/{name}" if name in present else None)
    monkeypatch.setattr(da, "ydotool_socket", lambda env=None: "/run/x")
    assert da.typing_ready() and da.missing_typing_programs() == []
    present.discard("wl-paste")
    assert not da.typing_ready() and da.missing_typing_programs() == ["wl-clipboard"]
    present.clear()
    assert da.missing_typing_programs() == ["ydotool", "wl-clipboard"]
    present.update({"ydotool", "wl-copy", "wl-paste"})
    monkeypatch.setattr(da, "ydotool_socket", lambda env=None: None)
    assert not da.typing_ready()


def test_macos_needs_nothing_for_typing_here(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "macos")
    assert da.typing_ready()


# ------------------------------------------------------------ the pkexec setup (Linux)
def test_the_setup_asks_for_root_with_pkexec_and_never_sudo():
    program_name, args = da.activation_command(1000, 1001)
    assert program_name == "pkexec"
    assert args[:2] == ["/bin/bash", "-c"] and args[2] == da.ACTIVATE_SCRIPT  # the text, not a file to edit
    assert args[3:] == ["claude-panel", "1000", "1001"]
    assert "sudo" not in da.ACTIVATE_SCRIPT


def test_the_setup_does_what_it_promises():
    text = da.ACTIVATE_SCRIPT
    assert "dnf install -y $need" in text and "wl-clipboard" in text and "ydotool" in text
    assert "systemctl enable --now claude-panel-ydotoold.service" in text
    assert "--socket-path=/run/claude-panel-ydotoold/socket" in text  # the one the app looks for
    assert "--socket-perm=0600 --socket-own=$uid:$gid" in text  # the user's, nobody else's
    assert "/etc/systemd/system/claude-panel-ydotoold.service" in text
    assert "exit 4" in text and "[ -S /run/claude-panel-ydotoold/socket ]" in text  # it checks the result
    assert "@" not in text  # every placeholder was filled


def test_the_setup_is_valid_bash_and_rejects_odd_ids():
    assert subprocess.run(["bash", "-n", "-c", da.ACTIVATE_SCRIPT]).returncode == 0
    done = subprocess.run(["bash", "-c", da.ACTIVATE_SCRIPT, "x", "1000; rm", "1"], capture_output=True, text=True)
    assert done.returncode == 2 and "no válidos" in done.stderr  # stops before touching anything


def test_the_setup_reports_back(qapp, monkeypatch, tmp_path):
    results = []
    monkeypatch.setattr(da, "typing_ready", lambda: True)
    monkeypatch.setattr(da, "PKEXEC", program(tmp_path / "pkexec-ok", "echo listo; exit 0"))
    process = da.start_activation(lambda ok, message: results.append((ok, message)))
    assert wait_for(lambda: results)
    assert results == [(True, "")]
    del process
    monkeypatch.setattr(da, "PKEXEC", program(tmp_path / "pkexec-bad", 'echo "ydotoold no creó su socket"; exit 4'))
    process = da.start_activation(lambda ok, message: results.append((ok, message)))
    assert wait_for(lambda: len(results) == 2)
    assert results[1] == (False, "ydotoold no creó su socket")
    del process


def test_the_setup_without_pkexec_says_so(qapp, monkeypatch, tmp_path):
    results = []
    monkeypatch.setattr(da, "PKEXEC", str(tmp_path / "no-such-program"))
    process = da.start_activation(lambda ok, message: results.append((ok, message)))
    assert wait_for(lambda: results)
    assert results == [(False, "No encontré pkexec.")]
    del process


# ------------------------------------------------------------ macOS permissions
def test_tccutil_resets_both_permissions_of_the_app():
    assert da.tccutil_commands() == [
        ("/usr/bin/tccutil", ["reset", "ScreenCapture", "io.github.claudepanel"]),
        ("/usr/bin/tccutil", ["reset", "Accessibility", "io.github.claudepanel"]),
    ]
    assert da.tccutil_commands("x.y")[0][1] == ["reset", "ScreenCapture", "x.y"]


def test_resetting_runs_tccutil_for_each(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "macos")
    ran = []

    def fake_run(command, **kwargs):
        ran.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(da.subprocess, "run", fake_run)
    assert da.reset_permissions()
    assert [c[:3] for c in ran] == [
        ["/usr/bin/tccutil", "reset", "ScreenCapture"],
        ["/usr/bin/tccutil", "reset", "Accessibility"],
    ]
    monkeypatch.setattr(da.subprocess, "run", lambda c, **k: subprocess.CompletedProcess(c, 1))
    assert not da.reset_permissions()
    monkeypatch.setattr(config, "PLATFORM", "linux")
    assert da.reset_permissions() is False and len(ran) == 2  # nothing to reset


def test_linux_needs_no_accessibility(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "linux")
    assert da.accessibility_access() and da.request_accessibility()


@pytest.mark.skipif(sys.platform != "darwin", reason="ApplicationServices")
def test_real_accessibility_status_is_a_bool(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "macos")
    assert da.accessibility_access() in (True, False)
    # the same call as the prompt, but with the prompt turned off: it must build its options and answer
    assert da.request_accessibility(prompt=False) == da.accessibility_access()


# ------------------------------------------------------------ running: the fakes
class Run:
    """A fake run_program: records every call and answers from a table of {program: answer}."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    async def __call__(self, program_name, args, timeout, **kwargs):
        self.calls.append((program_name, list(args), kwargs))
        answer = self.answers.get(program_name, b"")
        if callable(answer):
            answer = answer(args, kwargs)
        return answer

    def of(self, program_name):
        return [(args, kwargs) for name, args, kwargs in self.calls if name == program_name]


def in_front(app="Kate", title="doc.txt"):
    return WindowInfo(app=app, title=title, pid=5)


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "macos")
    monkeypatch.setattr(active_window, "frontmost_window", lambda: in_front("TextEdit", "Sin título"))
    fake = Run({da.OSASCRIPT: b"ok"})
    monkeypatch.setattr(da, "run_program", fake)
    return fake


@pytest.fixture
def linux(monkeypatch):
    class Linux:
        window = in_front("kate", "doc.txt")
        activated: list = []
        clipboard: bytes | None = b"antes"
        types = b"text/plain\n"
        keys_work = True

    state = Linux()
    state.activated = []
    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setattr(active_window, "frontmost_window", lambda: state.window)
    monkeypatch.setattr(da.kwin_watch, "run_once", lambda source: state.activated.append(source) or True)
    monkeypatch.setattr(da, "ydotool_socket", lambda env=None: "/run/test-socket")
    for name in ("FRONT_WAIT_S", "POLL_S", "PASTE_SETTLE_S", "LINUX_FRONT_SETTLE_S", "WEB_LOAD_S", "WEB_TITLE_WAIT_S"):
        monkeypatch.setattr(da, name, 0.01)

    def wl_paste(args, kwargs):
        return state.types if args == ["--list-types"] else state.clipboard

    state.run = Run(
        {
            da.WL_PASTE: wl_paste,
            da.WL_COPY: b"",
            da.YDOTOOL: lambda args, kwargs: b"" if state.keys_work else None,
            da.XDG_OPEN: b"",
        }
    )
    monkeypatch.setattr(da, "run_program", state.run)
    return state


# ------------------------------------------------------------ type_text and press_keys on macOS
def test_macos_types_in_the_app_in_front_when_none_is_named(mac):
    outcome = run(da.type_text("hola", None, True))
    assert outcome.ok and outcome.text == "Escrito en TextEdit (4 caracteres) y Enter."
    [(args, _)] = mac.of(da.OSASCRIPT)
    assert args[0] == "-e" and 'set targetName to "TextEdit"' in args[1] and 'clipboard to "hola"' in args[1]


def test_macos_types_in_the_app_asked_for(mac):
    assert run(da.type_text("hola", "  WordCraft ", False)).text == "Escrito en WordCraft (4 caracteres)."
    assert 'set targetName to "WordCraft"' in mac.of(da.OSASCRIPT)[0][0][1]


def test_without_an_app_and_nothing_in_front_it_asks_which(mac, monkeypatch):
    monkeypatch.setattr(active_window, "frontmost_window", lambda: None)
    outcome = run(da.type_text("hola", None, False))
    assert not outcome.ok and "parámetro app" in outcome.text and mac.calls == []


def test_a_failed_osascript_is_an_error_that_mentions_accessibility(mac):
    mac.answers[da.OSASCRIPT] = None
    outcome = run(da.type_text("hola", "Notas", False))
    assert not outcome.ok and "No pude actuar en Notas" in outcome.text and "Accesibilidad" in outcome.text


def test_macos_presses_the_keys(mac):
    outcome = run(da.press_keys("cmd+s", "WordCraft"))
    assert outcome.ok and outcome.text == "Pulsado cmd+s en WordCraft."
    [(args, _)] = mac.of(da.OSASCRIPT)
    assert 'keystroke "s" using {command down}' in args[1]


def test_wrong_keys_are_an_error_before_running_anything(mac):
    outcome = run(da.press_keys("hyper+s", None))
    assert not outcome.ok and "hyper" in outcome.text and mac.calls == []


# ------------------------------------------------------------ type_text and press_keys on Linux
def test_linux_pastes_through_the_clipboard_and_puts_it_back(linux):
    outcome = run(da.type_text("hola ñ", "kate", True))
    assert outcome.ok and outcome.text == "Escrito en kate (6 caracteres) y Enter."
    assert 'const TARGET = "kate";' in linux.activated[0]
    names = [(name, args) for name, args, _ in linux.run.calls]
    assert names == [
        (da.WL_PASTE, ["--list-types"]),
        (da.WL_PASTE, ["--no-newline"]),
        (da.WL_COPY, ["--type", "text/plain"]),
        (da.YDOTOOL, ["key", "29:1", "47:1", "47:0", "29:0"]),  # Ctrl+V
        (da.YDOTOOL, ["key", "28:1", "28:0"]),  # Enter
        (da.WL_COPY, ["--type", "text/plain"]),  # the old one, back
    ]
    copies = linux.run.of(da.WL_COPY)
    assert copies[0][1]["stdin"] == "hola ñ".encode() and copies[1][1]["stdin"] == b"antes"
    assert all(kwargs["capture"] is False for _, kwargs in copies)  # wl-copy leaves a child: do not wait for its output
    assert all(kwargs["env"]["YDOTOOL_SOCKET"] == "/run/test-socket" for _, kwargs in linux.run.of(da.YDOTOOL))


def test_linux_uses_ctrl_shift_v_in_a_terminal(linux):
    linux.window = in_front("org.kde.konsole", "bash")
    run(da.type_text("ls", None, False))
    assert linux.run.of(da.YDOTOOL)[0][0] == ["key", "29:1", "42:1", "47:1", "47:0", "42:0", "29:0"]


def test_linux_leaves_an_empty_clipboard_empty(linux):
    linux.types, linux.clipboard = b"", None
    assert run(da.type_text("hola", "kate", False)).ok
    assert linux.run.of(da.WL_COPY)[-1][0] == ["--clear"]


def test_linux_says_when_the_clipboard_held_something_it_cannot_return(linux):
    linux.types, linux.clipboard = b"image/png\n", None
    outcome = run(da.type_text("hola", "kate", False))
    assert outcome.ok and "no es texto" in outcome.text
    assert [args for args, _ in linux.run.of(da.WL_COPY)] == [["--type", "text/plain"]]  # nothing "restored"


def test_linux_puts_the_clipboard_back_even_if_the_keys_fail(linux):
    linux.keys_work = False
    outcome = run(da.type_text("secreto", "kate", False))
    assert not outcome.ok and "ydotool" in outcome.text
    assert linux.run.of(da.WL_COPY)[-1][1]["stdin"] == b"antes"


def test_linux_does_not_type_if_the_app_never_comes_to_the_front(linux, monkeypatch):
    monkeypatch.setattr(da.kwin_watch, "run_once", lambda source: False)
    outcome = run(da.type_text("hola", "kate", False))
    assert not outcome.ok and "al frente" in outcome.text and linux.run.calls == []


def test_linux_waits_for_kwin_to_report_the_window(linux, monkeypatch):
    linux.window = in_front("firefox", "Inicio")
    outcome = run(da.type_text("hola", "kate", False))  # still firefox in front: its keys must not go there
    assert not outcome.ok and linux.run.of(da.YDOTOOL) == []


def test_linux_presses_the_keys(linux):
    outcome = run(da.press_keys("cmd+s", None))
    assert outcome.ok and outcome.text == "Pulsado cmd+s en kate."
    assert [args for args, _ in linux.run.of(da.YDOTOOL)] == [["key", "29:1", "31:1", "31:0", "29:0"]]


# ------------------------------------------------------------ WhatsApp on macOS
JIMMY = b"Jimmy P\xc3\xa9rez\t+593 99 123 4567\n"


def scripts(mac):
    return [args[1] for args, _ in mac.of(da.OSASCRIPT)]


def test_whatsapp_looks_the_phone_up_in_contacts_and_opens_the_chat(mac):
    mac.answers[da.OSASCRIPT] = lambda args, kwargs: JIMMY if "Contacts" in args[1] else b""
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, None))
    assert outcome.ok and outcome.text == "Enviado a Jimmy Pérez (+593991234567)."
    lookup, chat = scripts(mac)
    assert 'whose name contains "Jimmy"' in lookup
    assert 'open location "whatsapp://send?phone=593991234567&text=hola"' in chat and chat.rstrip().endswith(
        "key code 36"
    )


def test_whatsapp_with_several_contacts_asks_which(mac):
    mac.answers[da.OSASCRIPT] = b"Jimmy P\xc3\xa9rez\t+593 99 123 4567\nJimmy L\xc3\xb3pez\t+593 98 765 4321\n"
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, None))
    assert not outcome.ok
    assert "Jimmy Pérez (+593 99 123 4567); Jimmy López (+593 98 765 4321)" in outcome.text
    assert "Pregunta al usuario" in outcome.text
    assert len(mac.calls) == 1  # only looked: nothing was opened or sent


def test_whatsapp_with_a_phone_does_not_look_in_contacts(mac):
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, "+593 99 123 4567"))
    assert outcome.ok and outcome.text == "Enviado a Jimmy (+593991234567)."  # the number, not only the name
    [script] = scripts(mac)
    assert "Contacts" not in script and "phone=593991234567" in script


def test_whatsapp_without_a_known_contact_uses_the_search(mac):
    mac.answers[da.OSASCRIPT] = b""  # Contacts has nobody by that name
    outcome = run(da.whatsapp_send("Grupo Familia", "hola", True, None))
    assert outcome.ok and outcome.text == "Enviado a Grupo Familia."
    assert 'keystroke "f" using {command down}' in scripts(mac)[1]


def test_whatsapp_uses_the_search_when_contacts_cannot_be_read(mac):
    mac.answers[da.OSASCRIPT] = lambda args, kwargs: None if "Contacts" in args[1] else b""  # no permission
    assert run(da.whatsapp_send("Jimmy", "hola", True, None)).ok
    assert 'keystroke "f" using {command down}' in scripts(mac)[1]


def test_whatsapp_uses_the_search_when_the_contact_has_no_country_code(mac):
    mac.answers[da.OSASCRIPT] = lambda args, kwargs: b"Jimmy\t0991234567\n" if "Contacts" in args[1] else b""
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, None))
    assert outcome.ok and outcome.text == "Enviado a Jimmy."
    assert 'keystroke "f"' in scripts(mac)[1] and "open location" not in scripts(mac)[1]  # it cannot go by link


def test_whatsapp_written_but_not_sent(mac):
    outcome = run(da.whatsapp_send("Jimmy", "hola", False, "+593991234567"))
    assert outcome.text == "Escrito sin enviar a Jimmy (+593991234567)."
    assert "key code 36" not in scripts(mac)[0]


def test_whatsapp_rejects_a_phone_without_country_code(mac):
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, "0991234567"))
    assert not outcome.ok and "código de país" in outcome.text and mac.calls == []


def test_whatsapp_failure_says_what_to_check(mac):
    mac.answers[da.OSASCRIPT] = None
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, "+593991234567"))
    assert not outcome.ok and "WhatsApp" in outcome.text and "Accesibilidad" in outcome.text


# ------------------------------------------------------------ WhatsApp on Linux
def test_linux_opens_whatsapp_web_and_presses_enter(linux):
    linux.window = in_front("firefox", "(1) WhatsApp — Mozilla Firefox")
    outcome = run(da.whatsapp_send("Jimmy", "hola mundo", True, "+593 99 123 4567"))
    assert outcome.ok and outcome.text == "Enviado a Jimmy (+593991234567)."
    [(args, kwargs)] = linux.run.of(da.XDG_OPEN)
    assert args == ["https://web.whatsapp.com/send?phone=593991234567&text=hola%20mundo"]
    assert kwargs["capture"] is False  # the browser stays alive holding its output
    assert [args for args, _ in linux.run.of(da.YDOTOOL)] == [["key", "28:1", "28:0"]]


def test_linux_needs_the_phone_and_asks_for_it(linux):
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, None))
    assert not outcome.ok and "teléfono de Jimmy" in outcome.text and "pregúntaselo al usuario" in outcome.text
    assert linux.run.calls == []


def test_linux_does_not_press_enter_if_whatsapp_never_shows(linux):
    outcome = run(da.whatsapp_send("Jimmy", "hola", True, "+593991234567"))  # kate is in front
    assert not outcome.ok and "WhatsApp Web" in outcome.text and linux.run.of(da.YDOTOOL) == []


def test_linux_written_but_not_sent(linux):
    linux.window = in_front("firefox", "WhatsApp")
    outcome = run(da.whatsapp_send("Jimmy", "hola", False, "+593991234567"))
    assert outcome.text == "Escrito sin enviar a Jimmy (+593991234567)." and linux.run.of(da.YDOTOOL) == []


# ------------------------------------------------------------ what is missing in the system
def test_macos_without_accessibility_says_how_to_grant_it(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "macos")
    monkeypatch.setattr(da, "accessibility_access", lambda: False)
    assert "Privacidad y seguridad > Accesibilidad" in da.system_not_ready()
    monkeypatch.setattr(da, "accessibility_access", lambda: True)
    assert da.system_not_ready() is None


def test_linux_says_what_is_missing(monkeypatch):
    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setattr(da, "missing_typing_programs", lambda: ["ydotool"])
    assert "ydotool" in da.system_not_ready() and "«Activar»" in da.system_not_ready()
    monkeypatch.setattr(da, "missing_typing_programs", lambda: [])
    monkeypatch.setattr(da, "ydotool_socket", lambda env=None: None)
    assert "ydotoold no responde" in da.system_not_ready()
    monkeypatch.setattr(da, "ydotool_socket", lambda env=None: "/run/x")
    assert da.system_not_ready() is None


# ------------------------------------------------------------ run_program, as the actions need it
def test_run_program_feeds_stdin_and_does_not_wait_for_output_if_asked(tmp_path):
    echo = program(tmp_path / "echo-stdin", "cat")
    assert run(active_window.run_program(echo, [], 5, stdin=b"hola")) == b"hola"
    assert run(active_window.run_program(echo, [], 5, stdin=b"hola", capture=False)) == b""
    sleeper = program(tmp_path / "forks", "sleep 3 &\nexit 0")  # a child keeps the output open, like wl-copy
    assert run(active_window.run_program(sleeper, [], 1, capture=False)) == b""


def test_run_program_passes_the_environment(tmp_path):
    show = program(tmp_path / "show-env", 'printf %s "$MI_VARIABLE"')
    assert run(active_window.run_program(show, [], 5, env={**os.environ, "MI_VARIABLE": "valor"})) == b"valor"


def test_run_program_still_says_none_on_failure(tmp_path):
    assert run(active_window.run_program(program(tmp_path / "fails", "exit 3"), [], 5)) is None
    assert run(active_window.run_program(str(tmp_path / "missing"), [], 5)) is None


def test_the_one_shot_name_is_not_the_resident_one():
    assert kwin_watch.ONE_SHOT_NAME != kwin_watch.NAME
    assert Path(da.__file__).name == "desktop_actions.py"


@pytest.mark.skipif(sys.platform != "darwin", reason="osacompile")
def test_every_script_it_builds_compiles(tmp_path):
    # compiling runs nothing and touches no app: it only checks the AppleScript (and the names it uses)
    scripts = {
        "type": da.mac_type_script('Hola "x" ñ\nz', "WordCraft", True),
        "keys": da.mac_keys_script(da.parse_keys("cmd+shift+z enter esc ctrl+w f5", "macos"), "Notas"),
        "link": da.mac_whatsapp_script("+593991234567", "Jimmy", "hola & más", True),
        "unsent": da.mac_whatsapp_script("+593991234567", "Jimmy", "hola", False),
        "search": da.mac_whatsapp_script(None, "Jimmy", "hola", True),
        "contacts": da.contacts_script('Jimmy "J"'),
    }
    for name, script in scripts.items():
        done = subprocess.run(
            ["osacompile", "-o", str(tmp_path / f"{name}.scpt"), "-e", script], capture_output=True, text=True
        )
        assert done.returncode == 0, f"{name}: {done.stderr}"


# ------------------------------------------------------------ GNOME, Hyprland and the rest: through their backend
def on_backend(linux, monkeypatch, **options):
    from linux_app_fakes import FakeBackend, install_backend

    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "Hyprland")
    monkeypatch.setattr(da.kwin_watch, "run_once", lambda source: pytest.fail("asked KWin"))
    return install_backend(monkeypatch, FakeBackend("hyprland", **options))


def test_outside_kde_the_app_is_brought_forward_by_the_backend_off_the_loop(linux, monkeypatch):
    backend = on_backend(linux, monkeypatch)
    outcome = run(da.type_text("hola", "kate", False))
    assert outcome.ok and linux.run.of(da.YDOTOOL)
    [(name, thread)] = backend.args("activate_app")
    assert name == "kate" and thread is not threading.main_thread()


@pytest.mark.parametrize("action", ["type", "keys"])
def test_without_a_way_to_bring_the_app_forward_nothing_is_typed(linux, monkeypatch, action):
    on_backend(linux, monkeypatch, activates=False)
    linux.window = in_front("kate", "notas")  # even if it looks to be in front
    coroutine = da.type_text("hola", "kate", True) if action == "type" else da.press_keys("cmd+s", "kate")
    outcome = run(coroutine)
    assert not outcome.ok and "al frente" in outcome.text and linux.run.calls == []


def test_a_desktop_with_no_backend_does_not_pretend(linux, monkeypatch, tmp_path):
    from linux_app_fakes import use_desktop

    use_desktop(monkeypatch, "other", tmp_path)
    monkeypatch.setattr(da.kwin_watch, "run_once", lambda source: pytest.fail("asked KWin"))
    outcome = run(da.type_text("hola", "kate", False))
    assert not outcome.ok and "al frente" in outcome.text and linux.run.calls == []


def test_the_app_name_reaches_the_backend_as_it_is(linux, monkeypatch):
    backend = on_backend(linux, monkeypatch, activates=False)
    hostile = 'x"; os.execute("rm -rf ~") --\n$(reboot)'
    run(da.press_keys("cmd+s", hostile))
    assert [args[0] for args in backend.args("activate_app")] == [hostile.strip()]


# ------------------------------------------------------------ «Activar» on each distro (the root script, run for real
# on folders of the test: fake package managers and systemd in a PATH with nothing else that could change the system)
MANAGERS = ("dnf", "apt-get", "pacman", "zypper")
TOOLS = ("cat", "seq", "sleep", "mkdir", "grep", "sed", "head", "tr", "cut", "rm", "cp", "chmod", "ln", "env", "uname")


def executable(path, body):
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def activate(tmp_path):
    folder = Path(tempfile.mkdtemp(prefix="yd", dir="/tmp"))  # a unix socket path must be short
    server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    server.bind(str(folder / "s"))

    def go(managers=("dnf",), installed=False, atomic=False, socket_path=True, install_fails=False):
        for name in ("bin", "avail", "etc/systemd/system", "etc/modules-load.d"):
            (tmp_path / name).mkdir(parents=True, exist_ok=True)
        bin_, avail, log = tmp_path / "bin", tmp_path / "avail", tmp_path / "log"
        for tool in TOOLS:
            if real := shutil.which(tool):
                (bin_ / tool).symlink_to(real)
        usage = "  -p, --socket-path=PATH  Custom socket path" if socket_path else "Usage: ydotoold [-h]"
        executable(avail / "ydotoold", f"echo '{usage}'")
        for name in ("ydotool", "wl-copy", "wl-paste"):
            executable(avail / name, "exit 0")
        if installed:
            for path in avail.iterdir():
                (bin_ / path.name).symlink_to(path)
        install = (
            'echo "E: Unable to locate package ydotool" >&2; exit 100'
            if install_fails
            else f'for f in "{avail}"/*; do [ -e "{bin_}/${{f##*/}}" ] || ln -s "$f" "{bin_}/${{f##*/}}"; done'
        )
        for manager in managers:
            executable(bin_ / manager, f'echo "{manager} $*" >> "{log}"\n{install}')
        executable(bin_ / "systemctl", f'echo "systemctl $*" >> "{log}"')
        executable(bin_ / "modprobe", "exit 0")
        executable(bin_ / "stat", "echo 1000")
        if atomic:
            (tmp_path / "ostree-booted").touch()
        script = (
            da.ACTIVATE_SCRIPT.replace("/etc/", f"{tmp_path}/etc/")
            .replace("/run/ostree-booted", f"{tmp_path}/ostree-booted")
            .replace(da.YDOTOOL_SOCKET, str(folder / "s"))
        )
        done = subprocess.run(
            [shutil.which("bash"), "-c", script, "claude-panel", "1000", "1000"],
            env={"PATH": str(bin_)},
            capture_output=True,
            text=True,
            timeout=30,
        )
        ran = log.read_text().splitlines() if log.exists() else []
        unit = tmp_path / "etc/systemd/system" / da.SERVICE
        return SimpleNamespace(
            code=done.returncode,
            said=(done.stdout + done.stderr).strip(),
            packages=[line for line in ran if line.split()[0] in MANAGERS],
            enabled=any("enable" in line for line in ran if line.startswith("systemctl")),
            unit=unit.exists(),
        )

    yield go
    server.close()
    shutil.rmtree(folder, ignore_errors=True)


@pytest.mark.parametrize(
    ("manager", "install"),
    [("dnf", "install -y"), ("apt-get", "install"), ("pacman", "-S"), ("zypper", "install")],
)
def test_activating_installs_with_the_manager_of_the_distro(activate, manager, install):
    done = activate(managers=(manager,))
    assert done.code == 0, done.said
    [line] = [line for line in done.packages if " update" not in line]
    assert line.startswith(f"{manager} ") and install in line and "ydotool" in line and "wl-clipboard" in line
    if manager != "dnf":
        unattended = {"-y", "--yes", "--noconfirm", "--non-interactive"}
        assert unattended & set(line.split())  # there is no one to answer a question
    assert done.unit and done.enabled


def test_nothing_is_installed_when_it_is_all_there(activate):
    done = activate(installed=True)
    assert done.code == 0, done.said
    assert done.packages == [] and done.unit and done.enabled


@pytest.mark.parametrize("installed", [False, True])
def test_an_old_ydotool_is_said_and_leaves_no_service(activate, installed):
    """0.1.x (Debian 12, Ubuntu 22.04 to 25.10) does not know --socket-path: the service would never work."""
    done = activate(managers=("apt-get",), installed=installed, socket_path=False)
    assert done.code not in (0, 1, 2, 3, 4, 5), done.said  # a code of its own
    assert "ydotool" in done.said.splitlines()[-1]  # the line the app shows
    assert not done.unit and not done.enabled


def test_a_package_that_the_distro_does_not_have(activate):
    done = activate(managers=("apt-get",), install_fails=True)
    assert done.code != 0 and "ydotool" in done.said
    assert not done.unit and not done.enabled


def test_an_atomic_image_is_told_what_to_type_and_nothing_is_installed(activate):
    done = activate(managers=("dnf",), atomic=True)
    assert done.code != 0 and done.packages == [] and not done.unit and not done.enabled
    last = done.said.splitlines()[-1]
    assert "rpm-ostree install" in last and "ydotool" in last and "wl-clipboard" in last


def test_an_atomic_image_with_everything_layered_is_activated(activate):
    done = activate(atomic=True, installed=True)
    assert done.code == 0, done.said
    assert done.unit


def test_without_any_package_manager_it_stops_and_says_so(activate):
    done = activate(managers=())
    assert done.code != 0 and "ydotool" in done.said and not done.unit


def test_the_setup_takes_only_the_ids_from_outside():
    program_name, args = da.activation_command(1000, 1001)
    assert args[3:] == ["claude-panel", "1000", "1001"] and args[2] == da.ACTIVATE_SCRIPT
