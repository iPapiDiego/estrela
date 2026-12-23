"""Which family of distro this is, the command that installs something there, and what the app names of it."""

import re

import pytest

from claude_panel import config
from claude_panel.core import readonly
from linux_app_fakes import OS_RELEASES, fake_os_release

MANAGERS = ("dnf", "apt", "pacman", "zypper", "rpm-ostree")


@pytest.mark.parametrize(
    ("text", "family"),
    [
        ("ID=fedora\n", "fedora"),
        ("ID=nobara\nID_LIKE=fedora\n", "fedora"),
        ('ID=bazzite\nID_LIKE="fedora"\n', "fedora"),
        ('ID="rhel"\nID_LIKE="fedora"\n', "fedora"),
        ("ID=debian\n", "debian"),
        ("ID=ubuntu\nID_LIKE=debian\n", "debian"),
        ('ID=linuxmint\nID_LIKE="ubuntu debian"\n', "debian"),
        ('ID=pop\nID_LIKE="ubuntu debian"\n', "debian"),
        ("ID=arch\n", "arch"),
        ("ID=manjaro\nID_LIKE=arch\n", "arch"),
        ("ID=endeavouros\nID_LIKE=arch\n", "arch"),
        ('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n', "suse"),
        ('ID="opensuse-leap"\nID_LIKE="suse opensuse"\n', "suse"),
        ("ID='fedora'\n", "fedora"),
        ("ID=nixos\n", ""),
        ("ID=alpine\n", ""),
        ("ID_LIKE=notfedora\n", ""),  # whole words
        ("ID=fedora-ish; rm -rf ~\n", ""),
        ("ID=$(reboot)\n", ""),
        ('NAME="Fedora"\n', ""),  # the name is not the identifier
        ("# ID=fedora\n", ""),
        ("\x00\x01 garbage = = =\n", ""),
        ("", ""),
    ],
)
def test_family(tmp_path, text, family):
    from claude_panel.system import distro

    release = tmp_path / "os-release"
    release.write_bytes(text.encode())
    assert distro.family(release) == family


def test_family_without_the_file(tmp_path):
    from claude_panel.system import distro

    assert distro.family(tmp_path / "missing") == ""
    assert distro.family(tmp_path) == ""  # a folder


def test_family_of_a_file_that_is_not_utf8(tmp_path):
    from claude_panel.system import distro

    release = tmp_path / "os-release"
    release.write_bytes(b'PRETTY_NAME="\xff\xfe"\nID=arch\n')
    assert distro.family(release) in ("arch", "")  # it does not crash


@pytest.mark.parametrize(
    ("family", "command"),
    [
        ("fedora", r"\bdnf install\b"),
        ("debian", r"\bapt(-get)? install\b"),
        ("arch", r"\bpacman -S\b"),
        ("suse", r"\bzypper (--\S+ )*(install|in)\b"),
    ],
)
def test_the_command_that_installs(family, command):
    from claude_panel.system import distro

    text = distro.install_command(family, ["grim", "slurp"])
    assert re.search(command, text), text
    assert "grim" in text and "slurp" in text and "\n" not in text.strip()
    for other in MANAGERS:
        assert other in command or not re.search(rf"\b{other}\b", text), text


def test_an_unknown_family_gets_no_invented_command():
    from claude_panel.system import distro

    text = distro.install_command("", ["grim"])
    assert "grim" in text
    assert not any(re.search(rf"\b{manager}\b", text) for manager in MANAGERS), text


# ------------------------------------------------------------ Ajustes: the examples of commands that do not ask
@pytest.mark.parametrize("family", ["fedora", "debian", "arch", "suse", None])
def test_the_examples_are_commands_that_really_run_without_asking(monkeypatch, tmp_path, family):
    fake_os_release(monkeypatch, tmp_path, OS_RELEASES.get(family))
    text = config.read_only_examples("linux")
    commands = re.split(r", | o ", text)
    assert len(commands) >= 3
    for command in commands:
        assert readonly.is_read_only(command), command
    if family != "fedora":
        assert "dnf" not in text  # a Debian, Arch, openSUSE or unknown system is not told about Fedora's
