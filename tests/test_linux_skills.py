"""Las skills y lo que enlazan según la distro y el escritorio (C11, decisión 10)."""

import re
from pathlib import Path

import pytest

from claude_panel import config
from claude_panel.core.skills import builtin_names, list_skills
from claude_panel.core.workspace import link_skills
from claude_panel.system import distro as distro_mod
from conftest import stop_bridge

BASE = {"organizar-documentos", "apps-y-documentos", "juegos", "protondb", "diagnostico"}
MACOS = {"organizar-documentos", "apps-y-documentos", "macos-ajustes", "homebrew", "diagnostico"}
DESKTOP_SKILL = {"kde": "kde-plasma", "gnome": "gnome", "hyprland": "hyprland"}
DISTRO_SKILL = {
    "fedora": "fedora-paquetes",
    "debian": "debian-paquetes",
    "arch": "arch-paquetes",
    "suse": "opensuse-paquetes",
}
CONDITIONAL = {*DESKTOP_SKILL.values(), *DISTRO_SKILL.values()}


def text_of(name: str) -> str:
    return (config.SKILLS_DIR / "linux" / name / "SKILL.md").read_text(encoding="utf-8")


def linked(session: Path) -> set[str]:
    return {p.name for p in (session / ".claude" / "skills").iterdir() if p.is_symlink()}


@pytest.mark.parametrize("distro", sorted(DISTRO_SKILL))
@pytest.mark.parametrize("desktop", ["kde", "gnome", "hyprland", "other"])
def test_only_the_skills_of_this_distro_and_desktop(tmp_path, desktop, distro):
    names = link_skills(tmp_path, config.SKILLS_DIR, "linux", tags=(desktop, distro))
    expected = BASE | {DISTRO_SKILL[distro]} | ({DESKTOP_SKILL[desktop]} if desktop in DESKTOP_SKILL else set())
    assert set(names) == expected and linked(tmp_path) == expected


@pytest.mark.parametrize("tags", [(), ("", ""), ("plan9", "gentoo"), ("kde-plasma", "fedora-paquetes")])
def test_unknown_or_no_tags_link_none_of_them(tmp_path, tags):
    assert set(link_skills(tmp_path, config.SKILLS_DIR, "linux", tags=tags)) == BASE


def test_changing_desktop_or_distro_drops_the_old_links(tmp_path):
    link_skills(tmp_path, config.SKILLS_DIR, "linux", tags=("kde", "fedora"))
    link_skills(tmp_path, config.SKILLS_DIR, "linux", tags=("gnome", "arch"))
    assert linked(tmp_path) == BASE | {"gnome", "arch-paquetes"}


def test_macos_ignores_the_tags(tmp_path):
    assert set(link_skills(tmp_path, config.SKILLS_DIR, "macos", tags=("gnome", "debian"))) == MACOS


def test_a_users_skill_with_no_tags_needed_is_still_linked(tmp_path):
    mine = tmp_path / "mias"
    (mine / "recetas").mkdir(parents=True)
    (mine / "recetas" / "SKILL.md").write_text("---\nname: recetas\ndescription: x\nsistemas: linux\n---\n")
    names = link_skills(tmp_path / "s", config.SKILLS_DIR, "linux", mine, tags=("hyprland", "suse"))
    assert set(names) == BASE | {"hyprland", "opensuse-paquetes", "recetas"}


@pytest.mark.parametrize(
    ("name", "tool"),
    [
        ("debian-paquetes", r"\bapt\b"),
        ("arch-paquetes", r"\bpacman\b"),
        ("opensuse-paquetes", r"\bzypper\b"),
        ("gnome", r"\bgsettings\b"),
        ("hyprland", r"\bhyprctl\b"),
    ],
)
def test_each_new_skill_is_about_its_system(name, tool):
    text = text_of(name)
    assert re.search(tool, text), name
    assert text.startswith(f"---\nname: {name}\ndescription: ")
    assert not re.search(r"(^|`)[ \t]*sudo[ \t]+\S", text, re.M), "nunca sudo: pkexec"
    assert "kwriteconfig" not in text and "kreadconfig" not in text
    if name.endswith("paquetes"):
        assert "pkexec" in text and not re.search(r"\bdnf\b", text)


@pytest.mark.parametrize("distro", ["debian", "arch", "suse"])
@pytest.mark.parametrize("desktop", ["gnome", "hyprland", "other"])
def test_no_linked_skill_speaks_of_fedora_or_kde_elsewhere(tmp_path, desktop, distro):
    link_skills(tmp_path, config.SKILLS_DIR, "linux", tags=(desktop, distro))
    for skill in sorted((tmp_path / ".claude" / "skills").glob("*/SKILL.md")):
        text = skill.read_text(encoding="utf-8")
        assert "Linux (Fedora" not in text, skill.parent.name
        assert not re.search(r"k(read|write)config", text), skill.parent.name
        for line in text.splitlines():  # a dnf command only next to the others, or said to be Fedora's
            if re.search(r"\bdnf\s", line):
                assert re.search(r"Fedora|\bapt\b|\bpacman\b|\bzypper\b", line), f"{skill.parent.name}: {line}"


@pytest.mark.parametrize(
    ("current", "expected"), [("KDE", "kde-plasma"), ("GNOME", "gnome"), ("Hyprland", "hyprland"), ("XFCE", None)]
)
def test_the_session_links_the_skills_of_the_desktop_in_use(tmp_path, monkeypatch, current, expected):
    from claude_panel.core import bridge as bridge_mod

    monkeypatch.setenv("XDG_CURRENT_DESKTOP", current)
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.setattr(bridge_mod, "SESSION_DIR", tmp_path / "s")
    monkeypatch.setattr(bridge_mod, "PLATFORM", "linux")
    monkeypatch.setattr(bridge_mod.ClaudeBridge, "_submit", lambda self, coro: coro.close())  # no CLI
    bridge = bridge_mod.ClaudeBridge("haiku", "low")
    try:
        bridge._options()
        assert linked(tmp_path / "s") & set(DESKTOP_SKILL.values()) == ({expected} if expected else set())
        assert linked(tmp_path / "s") >= BASE
    finally:
        stop_bridge(bridge)


@pytest.mark.parametrize(
    ("current", "family", "extra"),
    [
        ("KDE", "fedora", {"kde-plasma", "fedora-paquetes"}),
        ("GNOME", "debian", {"gnome", "debian-paquetes"}),
        ("Hyprland", "arch", {"hyprland", "arch-paquetes"}),
        ("XFCE", "", set()),
    ],
)
def test_settings_list_only_the_built_in_skills_of_this_machine(tmp_path, monkeypatch, current, family, extra):
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", current)
    monkeypatch.delenv("HYPRLAND_INSTANCE_SIGNATURE", raising=False)
    monkeypatch.setattr(distro_mod, "family", lambda *_: family)
    listed = {s.name for s in list_skills("linux", user_root=tmp_path)}
    assert listed == BASE | extra
    assert builtin_names() >= CONDITIONAL  # a built-in name stays taken even where it is not linked


@pytest.mark.slow
@pytest.mark.parametrize(
    ("distro", "desktop", "expected"),
    [
        ("fedora", "kde", {"fedora-paquetes", "kde-plasma"}),
        ("ubuntu2404", "gnome", {"debian-paquetes", "gnome"}),
        ("mint", "xfce", {"debian-paquetes"}),
        ("arch", "hyprland", {"arch-paquetes", "hyprland"}),
        ("tumbleweed", "kde", {"opensuse-paquetes", "kde-plasma"}),
        ("silverblue", "gnome", {"fedora-paquetes", "gnome"}),
    ],
)
def test_the_installer_links_them_too(tmp_path, distro, desktop, expected):
    from test_installer_distros import Machine

    machine = Machine(tmp_path, distro, desktop)
    machine.installed()
    assert linked(machine.session) == BASE | expected
