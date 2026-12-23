"""scripts/uninstall.sh tras instalar en cada escritorio (C6, decisión 12): quita solo lo nuestro.

Instala con la máquina falsa de tests/test_installer_distros.py y desinstala, también desde otro escritorio.
"""

import pytest

from test_hyprland_config import Hypr, autostart_command, include_target
from test_installer_distros import (
    CUSTOM_DIR,
    DESKTOPS,
    MEDIA_KEYS,
    UUID,
    Machine,
    bind,
)

pytestmark = pytest.mark.slow

MINE = f"{CUSTOM_DIR}/custom0/"
OTHER = f"{CUSTOM_DIR}/custom1/"


def uninstall(machine: Machine, desktop: str | None = None) -> str:
    out = machine.script("uninstall.sh", **({} if desktop is None else other_session(desktop)))
    assert out.returncode == 0, out.stdout + out.stderr
    assert not machine.forbidden(), machine.forbidden()
    return out.stdout


def other_session(desktop: str) -> dict[str, str]:
    """The variables of the session the user is in now (the signature of an old Hyprland emptied out)."""
    return {"HYPRLAND_INSTANCE_SIGNATURE": "", **DESKTOPS[desktop]}


def gnome(tmp_path, distro: str = "ubuntu2404") -> Machine:
    machine = Machine(tmp_path, distro, "gnome")
    machine.set_gsettings("org.gnome.shell", enabled_extensions=["appindicator@x"], disabled_extensions=["z@z"])
    machine.add_keybinding(MINE, "Terminal", "kgx", "<Super>t")
    machine.add_keybinding(OTHER, "Otro panel", "/opt/otro/scripts/toggle.sh", "<Super>o")
    other = machine.home / ".local/share/gnome-shell/extensions/appindicator@x"
    other.mkdir(parents=True)
    (other / "extension.js").write_text("")
    return machine


def assert_gnome_is_as_before(machine: Machine, before: dict) -> None:
    assert not machine.extension.exists()
    assert (machine.extension.parent / "appindicator@x" / "extension.js").is_file()
    shell = machine.gsettings()["org.gnome.shell"]
    assert shell["enabled-extensions"] == before["org.gnome.shell"]["enabled-extensions"]
    assert UUID not in shell["disabled-extensions"]
    assert machine.gsettings()[MEDIA_KEYS]["custom-keybindings"] == [MINE, OTHER]
    assert machine.keybindings() == {
        MINE: {"name": "Terminal", "command": "kgx", "binding": "<Super>t"},
        OTHER: {"name": "Otro panel", "command": "/opt/otro/scripts/toggle.sh", "binding": "<Super>o"},
    }
    ours = [s for s, keys in machine.gsettings().items() if str(machine.repo) in str(keys.get("command", ""))]
    assert not ours, ours  # the values of our entry are gone too, not only its path in the list


@pytest.mark.parametrize("desktop", [None, "kde", "hyprland", "xfce"])
def test_gnome_is_cleaned_from_any_desktop(tmp_path, desktop):
    machine = gnome(tmp_path)
    before = machine.gsettings()
    machine.installed()
    assert machine.extension.is_dir() and len(machine.our_keybindings()) == 1
    uninstall(machine, desktop)
    assert_gnome_is_as_before(machine, before)
    assert not machine.desktop_file.exists() and not (machine.repo / "venv").exists()


def test_what_the_user_added_after_installing_is_kept(tmp_path):
    machine = gnome(tmp_path, "fedora")
    machine.installed()
    later = f"{CUSTOM_DIR}/custom9/"
    machine.add_keybinding(later, "Notas", "gedit", "<Super>n")
    enabled = machine.gsettings()["org.gnome.shell"]["enabled-extensions"]
    machine.set_gsettings("org.gnome.shell", enabled_extensions=[*enabled, "nueva@y"])
    uninstall(machine)
    assert machine.gsettings()[MEDIA_KEYS]["custom-keybindings"] == [MINE, OTHER, later]
    assert machine.gsettings()["org.gnome.shell"]["enabled-extensions"] == ["appindicator@x", "nueva@y"]


def test_our_shortcut_is_removed_even_if_the_user_moved_it_to_another_key(tmp_path):
    machine = gnome(tmp_path, "arch")
    machine.installed()
    paths = machine.gsettings()[MEDIA_KEYS]["custom-keybindings"]
    (ours,) = [p for p in paths if p not in (MINE, OTHER)]
    schema = f"{MEDIA_KEYS}.custom-keybinding:{ours}"
    machine.set_gsettings(schema, binding="<Super>x")
    uninstall(machine)
    assert machine.gsettings()[MEDIA_KEYS]["custom-keybindings"] == [MINE, OTHER]


def test_uninstalling_gnome_twice_and_without_gsettings(tmp_path):
    machine = gnome(tmp_path)
    machine.installed()
    machine.remove("gsettings")
    out = uninstall(machine, "kde")  # GNOME was removed from the computer: it says it, and goes on
    assert not machine.extension.exists() and "GNOME" in out, out
    machine.logged("gsettings", "exit 1")  # no schemas (GNOME half removed): still not a failure
    uninstall(machine)


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
@pytest.mark.parametrize("desktop", [None, "kde", "gnome"])
def test_hyprland_is_cleaned_from_any_desktop(tmp_path, kind, desktop):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    assert include_target(hypr) == hypr.own
    uninstall(hypr, desktop)
    assert hypr.main.read_text().rstrip("\n") == hypr.original.rstrip("\n")
    assert not hypr.own.exists()


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_uninstalling_takes_the_start_at_login_of_hyprland_with_it(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    assert autostart_command(hypr) == [hypr.toggle(), "autostart"]
    uninstall(hypr, "kde")
    assert not hypr.own.exists() and hypr.main.read_text().rstrip("\n") == hypr.original.rstrip("\n")
    loaded = [p for p in hypr.folder.iterdir() if p.suffix in (".lua", ".conf")]
    assert not [p for p in loaded if "toggle.sh" in p.read_text()]


def test_hyprland_keeps_what_the_user_added_and_the_link(tmp_path):
    hypr = Hypr(tmp_path, "lua")
    real = hypr.home / "dotfiles" / "hyprland.lua"
    real.parent.mkdir(parents=True)
    hypr.main.rename(real)
    hypr.main.symlink_to(real)
    hypr.installed()
    with real.open("a") as handle:
        handle.write('hl.bind("SUPER + N", hl.dsp.exec_cmd("notas-de-estrella"))\n')
    hypr.hypr_set(binds=[bind("C", "exec", hypr.toggle())])
    uninstall(hypr)
    assert hypr.main.is_symlink()
    text = real.read_text()
    assert "notas-de-estrella" in text and text.startswith(hypr.original)
    assert not hypr.includes() and not hypr.own.exists()
    uninstall(hypr)  # twice is fine
    assert real.read_text() == text


def test_hyprland_that_was_never_ours_is_left_alone(tmp_path):
    hypr = Hypr(tmp_path, "hyprlang", text="source = ~/.config/hypr/estrella-fugaz.conf\nbind = SUPER, C, exec, x\n")
    hypr.installed()
    uninstall(hypr)
    assert hypr.main.read_text().rstrip("\n") == hypr.original.rstrip("\n")


def test_both_desktops_are_cleaned_in_one_go(tmp_path):
    machine = gnome(tmp_path, "arch")
    before = machine.gsettings()
    machine.installed()
    # the same user now logs into Hyprland and installs again
    folder = machine.home / ".config" / "hypr"
    folder.mkdir(parents=True)
    (folder / "hyprland.conf").write_text("bind = SUPER, Q, killactive\n")
    machine.add("grim")
    machine.add("slurp")
    machine.logged("hyprctl", 'case "$*" in *binds*) echo "[]" ;; *version*) echo \'{"version": "0.54.3"}\' ;; esac')
    out = machine.script("install.sh", **other_session("hyprland") | {"HYPRLAND_INSTANCE_SIGNATURE": "x"})
    assert out.returncode == 0, out.stdout + out.stderr
    assert (folder / "estrela.conf").is_file()
    uninstall(machine, "kde")
    assert (folder / "hyprland.conf").read_text().rstrip("\n") == "bind = SUPER, Q, killactive"
    assert not (folder / "estrela.conf").exists()
    assert_gnome_is_as_before(machine, before)
