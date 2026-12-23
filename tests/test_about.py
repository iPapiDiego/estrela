"""Acerca de and Ayuda: what the app says about itself, where it reports problems and its log."""

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import claude_agent_sdk
import pytest

from claude_panel import config
from claude_panel.core import about, updates
from claude_panel.system import claude_auth, host, logs
from conftest import program, wait_for

INFO = about.Info("0.6.0", "macOS 27.2", "2.1.339", "0.2.190", "3.12.15", "6.12.1")


# ------------------------------------------------------------ what it says
def test_the_author_and_the_links():
    assert (about.APP_NAME, about.AUTHOR, about.AUTHOR_HANDLE) == ("Estrela", "Diego AP", "iPapiDiego")
    assert about.PROFILE_URL == "https://github.com/iPapiDiego"
    assert f"https://github.com/{updates.REPOSITORY}" == about.REPOSITORY_URL
    assert f"{about.REPOSITORY_URL}/blob/main/LICENSE" == about.LICENSE_URL


def test_the_meaning_of_the_name():
    assert "Estrela" in about.MEANING and "estrella" in about.MEANING and "portugués y gallego" in about.MEANING
    assert len(about.MEANING) < 100  # a short sentence


def test_the_information():
    info = about.info("0.6.0", True, "macOS 27.2", "2.1.339 (Claude Code)\n", "6.12.1")
    assert (info.version, info.system, info.claude_code, info.qt) == ("0.6.0", "macOS 27.2", "2.1.339", "6.12.1")
    assert info.sdk == claude_agent_sdk.__version__ and info.python.startswith(f"{sys.version_info.major}.")
    assert about.info("0.6.0", False, "x", "", "6").version == "0.6.0 (desarrollo)"


@pytest.mark.parametrize("output", ["", "zsh: command not found: claude", "/Users/ana/bin/claude: 1.2.3 broken"])
def test_a_claude_that_does_not_answer_with_a_version(output):
    assert about.info("0.6.0", True, "x", output, "6").claude_code == "no encontrado"


def test_without_a_version_attribute_the_sdk_is_the_pinned_one(monkeypatch):
    monkeypatch.delattr(claude_agent_sdk, "__version__")
    assert about.info("0.6.0", True, "x", "", "6").sdk == "0.2.190"


def test_the_text_to_copy():
    assert about.as_text(INFO).splitlines() == [
        "Estrela 0.6.0",
        "Sistema: macOS 27.2",
        "Claude Code: 2.1.339",
        "Claude Agent SDK: 0.2.190",
        "Python: 3.12.15",
        "Qt: 6.12.1",
    ]


def test_the_issue_comes_filled_in_and_says_nothing_about_the_user():
    url = about.issue_url(INFO)
    parts = urlsplit(url)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == f"{about.REPOSITORY_URL}/issues/new"
    assert not set(" \n+#") & set(parts.query)  # encoded
    query = parse_qs(parts.query, keep_blank_values=True)
    assert query["title"] == [""] and set(query) == {"title", "body"}
    (body,) = query["body"]
    assert "Qué pasó" in body and "Qué esperabas" in body and about.as_text(INFO) in body
    assert str(Path.home()) not in body and "@" not in body and about.AUTHOR not in body


def test_the_release_notes():
    assert about.release_notes_url("0.6.0", True) == f"{updates.RELEASES_PAGE}/tag/v0.6.0"
    assert about.release_notes_url("0.6.0", False) == updates.RELEASES_PAGE


# ------------------------------------------------------------ the system
def test_the_name_of_a_mac():
    assert host.system_name("macos", mac_version="27.2") == "macOS 27.2"


@pytest.mark.parametrize(
    ("text", "desktop", "name"),
    [
        ('NAME="Fedora Linux"\nVERSION_ID=43\n', "KDE", "Fedora 43 · KDE Plasma"),
        ('NAME="Fedora Linux"\nVERSION_ID=43\n', "GNOME", "Fedora 43 · GNOME"),
        ('NAME="Ubuntu"\nVERSION_ID="26.04"\n', "ubuntu:GNOME", "Ubuntu 26.04 · GNOME"),
        ('NAME="Arch Linux"\n', "Hyprland", "Arch · Hyprland"),
        ('NAME="Fedora Linux"\nVERSION_ID=43\n', "X-Cinnamon", "Fedora 43"),
        ("", "", "Linux"),
    ],
)
def test_the_name_of_a_linux(tmp_path, text, desktop, name):
    release = tmp_path / "os-release"
    release.write_text(text)
    assert host.system_name("linux", os_release=release, desktop=desktop) == name
    assert host.system_name("linux", os_release=tmp_path / "missing", desktop="") == "Linux"


@pytest.mark.slow
@pytest.mark.parametrize(
    ("body", "said"), [('echo "2.1.339 (Claude Code)"', "2.1.339 (Claude Code)\n"), ("exit 1", ""), (None, "")]
)
def test_asking_claude_its_version(qapp, tmp_path, monkeypatch, body, said):
    claude = tmp_path / "claude"
    if body:
        program(claude, body)
    monkeypatch.setattr(claude_auth, "CLAUDE_BIN", claude)
    got = []
    auth = claude_auth.ClaudeAuth()
    auth.version(got.append)
    assert wait_for(lambda: got) and got == [said]


# ------------------------------------------------------------ the log
def test_where_the_log_is(tmp_path):
    assert config.log_file("macos", tmp_path, {}) == tmp_path / "Library" / "Logs" / "claude-panel.log"
    assert config.log_file("linux", tmp_path, {"XDG_RUNTIME_DIR": "/run/user/1000"}) == Path(
        "/run/user/1000/claude-panel.log"
    )
    assert config.log_file("linux", tmp_path, {}) == Path("/tmp/claude-panel.log")  # as scripts/toggle.sh
    assert config.log_file(config.PLATFORM, config.HOME, os.environ) == config.LOG_FILE


def test_a_big_log_keeps_its_end(tmp_path):
    log = tmp_path / "log"
    log.write_text("".join(f"línea {n}\n" for n in range(200)))
    inode = log.stat().st_ino
    logs.trim(log, max_bytes=1000)
    text = log.read_text()
    assert len(text.encode()) <= 500 and text.startswith("línea ") and text.endswith("línea 199\n")
    assert log.stat().st_ino == inode  # launchd may have it open
    logs.trim(log, max_bytes=1000)
    assert log.read_text() == text  # small enough: left alone
    logs.trim(tmp_path / "missing", max_bytes=1000)  # no error


@pytest.mark.slow
def test_the_output_goes_to_the_log(tmp_path):
    log = tmp_path / "Logs" / "claude-panel.log"
    code = (
        "import os, sys; from pathlib import Path; from claude_panel.system import logs\n"
        "logs.redirect_output(Path(sys.argv[1]))\n"
        "print('hola'); print('mal', file=sys.stderr); os.write(2, b'abajo\\n')"
    )
    env = {**os.environ, "PYTHONPATH": str(config.ROOT / "src")}
    for _ in range(2):  # it appends
        done = subprocess.run([sys.executable, "-c", code, str(log)], env=env, capture_output=True, check=True)
        assert done.stdout == b"" and done.stderr == b""
    assert log.read_text().split() == ["hola", "mal", "abajo"] * 2


@pytest.mark.parametrize("frozen", [True, False])
def test_only_the_packaged_app_redirects(monkeypatch, frozen):
    from claude_panel import app
    from claude_panel.system import single_instance

    calls = []

    class Stop(Exception):
        pass

    def no_app(*_):
        raise Stop

    monkeypatch.setattr(config, "FROZEN", frozen)
    monkeypatch.setattr(config, "PLATFORM", "linux")
    monkeypatch.setattr(single_instance, "send_toggle", lambda _: False)
    monkeypatch.setattr(app.logs, "redirect_output", calls.append)
    monkeypatch.setattr(app, "QApplication", no_app)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", os.environ.get("CLAUDE_CONFIG_DIR", ""))  # app.main sets it: restored
    with pytest.raises(Stop):
        app.main()
    assert calls == ([config.LOG_FILE] if frozen else [])


def test_from_a_terminal_the_output_stays_there(tmp_path, monkeypatch):
    monkeypatch.setattr(logs.os, "isatty", lambda _: True)
    logs.redirect_output(tmp_path / "log")
    assert not (tmp_path / "log").exists()
