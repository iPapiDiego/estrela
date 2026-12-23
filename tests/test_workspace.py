import shutil
from pathlib import Path

import pytest

from claude_panel import config
from claude_panel.core import workspace
from claude_panel.core.workspace import (
    extra_dirs,
    is_protected_session_path,
    link_skills,
    mac_remote_mounts,
    read_remote_mounts,
    remote_mounts,
    steam_library_dirs,
)
from conftest import program, stop_bridge

VDF = """"libraryfolders"
{
\t"0"\t{ "path"\t"%s" }
\t"1"\t{ "path"\t"%s" }
\t"2"\t{ "path"\t"/no/existe" }
}"""


def test_steam_libraries(tmp_path):
    home = tmp_path / "home"
    games = tmp_path / "juegos"
    steam = home / ".local/share/Steam"
    (steam / "steamapps").mkdir(parents=True)
    games.mkdir()
    (steam / "steamapps/libraryfolders.vdf").write_text(VDF % (steam, games))
    assert steam_library_dirs(home) == [steam, games]
    assert extra_dirs(home) == [home, games]  # libraries inside home are already covered


def test_steam_on_a_mac(tmp_path):
    home = tmp_path / "home"
    games = tmp_path / "juegos"
    steam = home / "Library/Application Support/Steam"
    (steam / "steamapps").mkdir(parents=True)
    games.mkdir()
    (steam / "steamapps/libraryfolders.vdf").write_text(VDF % (steam, games))
    assert extra_dirs(home) == [home, games]


def test_no_steam(tmp_path):
    assert extra_dirs(tmp_path) == [tmp_path]


MARK = ".claude-panel-managed"
LINUX_SKILLS = {
    "organizar-documentos",
    "apps-y-documentos",
    "kde-plasma",
    "fedora-paquetes",
    "juegos",
    "protondb",
    "diagnostico",
}
MACOS_SKILLS = {"organizar-documentos", "apps-y-documentos", "macos-ajustes", "homebrew", "diagnostico"}


def make_skill(root, group, name):
    folder = root / group / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\n---\n")
    return folder


@pytest.fixture
def skills(tmp_path):
    root = tmp_path / "repo/skills"
    make_skill(root, "common", "organizar")
    make_skill(root, "linux", "kde")
    make_skill(root, "macos", "brew")
    return root


def links(session):
    return {p.name: p.resolve() for p in (session / ".claude/skills").iterdir() if p.is_symlink()}


@pytest.mark.parametrize(("platform", "own"), [("linux", "kde"), ("macos", "brew")])
def test_link_skills_common_plus_platform(tmp_path, skills, platform, own):
    session = tmp_path / "session"
    expected = {"organizar": skills / "common/organizar", own: skills / platform / own}
    for _ in range(2):  # idempotent
        assert link_skills(session, skills, platform) == sorted(expected)
        folder = session / ".claude/skills"
        assert folder.is_dir() and not folder.is_symlink()
        assert (folder / MARK).is_file()
        assert links(session) == expected


@pytest.mark.parametrize("old", ["link", "broken link", "file"])
def test_link_skills_migrates_the_old_layout(tmp_path, skills, old):
    session = tmp_path / "session"
    target = session / ".claude/skills"
    target.parent.mkdir(parents=True)
    if old == "file":
        target.write_text("x")
    else:
        target.symlink_to(skills if old == "link" else tmp_path / "gone", target_is_directory=True)
    assert link_skills(session, skills, "linux") == ["kde", "organizar"]
    assert target.is_dir() and not target.is_symlink()
    assert not (skills / MARK).exists()  # nothing written through the old link into the repo
    assert sorted(p.name for p in skills.iterdir()) == ["common", "linux", "macos"]


def test_link_skills_keeps_the_users_own_folder(tmp_path, skills):
    session = tmp_path / "session"
    own = make_skill(session / ".claude", "skills", "mia")
    assert link_skills(session, skills, "linux") is None
    assert [p.name for p in own.parent.iterdir()] == ["mia"]
    assert own.is_dir() and not own.is_symlink()


def test_link_skills_removes_stale_links_and_repoints(tmp_path, skills):
    session = tmp_path / "session"
    link_skills(session, skills, "linux")
    folder = session / ".claude/skills"
    (folder / "organizar").unlink()
    (folder / "organizar").symlink_to(tmp_path / "old-repo", target_is_directory=True)  # repo moved
    (folder / "extra").mkdir()  # something the user dropped in: not a link, not ours to delete
    shutil.rmtree(skills / "linux/kde")
    make_skill(skills, "linux", "juegos")
    assert link_skills(session, skills, "linux") == ["juegos", "organizar"]
    assert links(session) == {"juegos": skills / "linux/juegos", "organizar": skills / "common/organizar"}
    assert (folder / "extra").is_dir()


def test_platform_skill_wins_over_common(tmp_path, skills):
    make_skill(skills, "common", "diagnostico")
    mine = make_skill(skills, "macos", "diagnostico")
    link_skills(tmp_path / "s", skills, "macos")
    assert links(tmp_path / "s")["diagnostico"] == mine


@pytest.mark.parametrize(("platform", "names"), [("linux", LINUX_SKILLS), ("macos", MACOS_SKILLS)])
def test_repo_skills_per_platform(tmp_path, platform, names):
    # KDE on Fedora: the skills of a desktop or a distro are linked only there (tests/test_linux_skills.py)
    tags = {"tags": ("kde", "fedora")} if platform == "linux" else {}
    assert set(link_skills(tmp_path, config.SKILLS_DIR, platform, **tags)) == names


def test_every_repo_skill_has_frontmatter():
    found = sorted(config.SKILLS_DIR.rglob("SKILL.md"))
    assert found
    for path in found:
        assert path.parent.parent.name in ("common", "linux", "macos"), path
        assert path.read_text().startswith(f"---\nname: {path.parent.name}\ndescription: "), path


def test_macos_skills_use_the_native_root_window():
    for path in (config.SKILLS_DIR / "macos").rglob("SKILL.md"):
        text = path.read_text()
        assert "pkexec" not in text and "gio trash" not in text, path


def test_session_options_link_the_platform_skills(tmp_path, monkeypatch):
    from claude_panel.core import bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "SESSION_DIR", tmp_path / "s")
    monkeypatch.setattr(bridge_mod, "PLATFORM", "macos")
    monkeypatch.setattr(bridge_mod.ClaudeBridge, "_submit", lambda self, coro: coro.close())  # no CLI
    bridge = bridge_mod.ClaudeBridge("haiku", "low")
    try:
        bridge._options()
        assert set(links(tmp_path / "s")) == MACOS_SKILLS
    finally:
        stop_bridge(bridge)


def user_skill(root, name, systems=None):
    folder = root / name
    folder.mkdir(parents=True)
    field = f"sistemas: {systems}\n" if systems else ""
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Hace {name}\n{field}---\nPasos\n")
    return folder


@pytest.fixture
def mine(tmp_path):
    root = tmp_path / "config/skills"
    user_skill(root, "recetas", "linux, macos")
    user_skill(root, "solo-linux", "linux")
    user_skill(root, "solo-mac", "macos")
    user_skill(root, "sin-sistema")
    return root


@pytest.mark.parametrize(("platform", "own"), [("linux", {"kde", "solo-linux"}), ("macos", {"brew", "solo-mac"})])
def test_link_skills_adds_the_users_skills_of_its_system(tmp_path, skills, mine, platform, own):
    session = tmp_path / "session"
    expected = {"organizar", "recetas", "sin-sistema"} | own
    for _ in range(2):  # idempotent
        assert link_skills(session, skills, platform, mine) == sorted(expected)
        assert set(links(session)) == expected
    assert links(session)["recetas"] == mine / "recetas"
    assert links(session)["organizar"] == skills / "common/organizar"  # the built-in ones stay as they were


def test_link_skills_leaves_out_the_disabled_ones(tmp_path, skills, mine):
    session = tmp_path / "session"
    link_skills(session, skills, "linux", mine, disabled=["recetas", "kde"])
    assert set(links(session)) == {"organizar", "kde", "solo-linux", "sin-sistema"}  # a built-in cannot be turned off


def test_link_skills_drops_the_link_of_a_skill_turned_off_or_deleted(tmp_path, skills, mine):
    session = tmp_path / "session"
    link_skills(session, skills, "linux", mine)
    assert "recetas" in links(session)
    link_skills(session, skills, "linux", mine, disabled=["recetas"])
    assert not (session / ".claude/skills/recetas").is_symlink()
    link_skills(session, skills, "linux", mine)  # turned on again
    assert (session / ".claude/skills/recetas").is_symlink()
    shutil.rmtree(mine / "recetas")  # deleted
    assert "recetas" not in (link_skills(session, skills, "linux", mine) or [])
    assert not (session / ".claude/skills/recetas").is_symlink()


def test_link_skills_never_lets_a_users_skill_take_a_built_in_name(tmp_path, skills, mine):
    user_skill(mine, "kde")  # it cannot be created through skills.validate, but the folder could be put there
    session = tmp_path / "session"
    link_skills(session, skills, "linux", mine)
    assert links(session)["kde"] == skills / "linux/kde"


def test_link_skills_ignores_a_missing_users_folder(tmp_path, skills):
    session = tmp_path / "session"
    assert link_skills(session, skills, "linux", tmp_path / "nada") == ["kde", "organizar"]


def test_link_skills_without_the_new_arguments_is_the_same(tmp_path, skills, mine):
    old, new = tmp_path / "old", tmp_path / "new"
    assert link_skills(old, skills, "linux") == link_skills(new, skills, "linux", None, ())
    assert links(old) == links(new)
    assert not (old / ".claude/skills/recetas").exists()


def test_session_options_link_the_users_skills_and_skip_the_disabled(tmp_path, monkeypatch, mine):
    from claude_panel.core import bridge as bridge_mod

    monkeypatch.setattr(bridge_mod, "SESSION_DIR", tmp_path / "s")
    monkeypatch.setattr(bridge_mod, "PLATFORM", "macos")
    monkeypatch.setattr(bridge_mod, "USER_SKILLS_DIR", mine)
    monkeypatch.setattr(bridge_mod.ClaudeBridge, "_submit", lambda self, coro: coro.close())  # no CLI
    bridge = bridge_mod.ClaudeBridge("haiku", "low")
    try:
        assert bridge.skills_disabled == []
        bridge._options()
        assert {"recetas", "solo-mac", "sin-sistema"} <= set(links(tmp_path / "s"))
        assert "solo-linux" not in links(tmp_path / "s")
        bridge.skills_disabled = ["recetas"]
        bridge._options()  # the next chat: the link goes away
        assert "recetas" not in links(tmp_path / "s") and "solo-mac" in links(tmp_path / "s")
    finally:
        stop_bridge(bridge)


MOUNTS = """/dev/nvme0n1p3 / btrfs rw 0 0
portal /run/user/1000/doc fuse.portal rw 0 0
GoogleDrive: /home/diego/GoogleDrive fuse.rclone rw 0 0
srv:/x /mnt/Mis\\040Juegos nfs4 rw 0 0
"""


def test_remote_mounts():
    mounts = remote_mounts(MOUNTS)
    assert mounts == [Path("/home/diego/GoogleDrive"), Path("/mnt/Mis Juegos")]


MAC_MOUNTS = """/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)
devfs on /dev (devfs, local, nobrowse)
map auto_home on /System/Volumes/Data/home (autofs, automounted, nobrowse)
//ana@nas.local/Fotos on /Volumes/Mis Fotos (2) (smbfs, nodev, nosuid, mounted by ana)
nas:/export/music on /Volumes/music (nfs, nodev, nosuid)
//ana@old/Share on /Volumes/Share (afpfs, nodev, nosuid, mounted by ana)
https://dav.example.com/ on /Volumes/dav.example.com (webdav, nodev, noexec, nosuid)
sshfs@host:/ on /Users/ana/server (macfuse, nodev, nosuid, synchronous, mounted by ana)
drive on /Users/ana/drive (osxfuse, nodev)
/dev/disk4s1 on /Volumes/USB on the go (exfat, local, nodev)
"""
MAC_REMOTE = [
    "/Volumes/Mis Fotos (2)",
    "/Volumes/music",
    "/Volumes/Share",
    "/Volumes/dav.example.com",
    "/Users/ana/server",
    "/Users/ana/drive",
]


def test_mac_remote_mounts():
    assert mac_remote_mounts(MAC_MOUNTS) == [Path(p) for p in MAC_REMOTE]


def test_read_remote_mounts_on_a_mac(tmp_path, monkeypatch):
    text = tmp_path / "mounts.txt"
    text.write_text(MAC_MOUNTS)
    monkeypatch.setattr(workspace, "MAC_MOUNT", program(tmp_path / "mount", f'cat "{text}"'))
    home = tmp_path / "home"
    assert read_remote_mounts("macos", home) == [Path(p) for p in MAC_REMOTE]  # no cloud folders yet
    cloud = home / "Library/CloudStorage"
    for name in ("OneDrive-Personal", "Dropbox"):
        (cloud / name).mkdir(parents=True)
    (cloud / ".DS_Store").write_text("")
    (home / "Library/Mobile Documents").mkdir()
    found = read_remote_mounts("macos", home)
    assert found[len(MAC_REMOTE) :] == [
        cloud / "Dropbox",
        cloud / "OneDrive-Personal",
        home / "Library/Mobile Documents",
    ]
    monkeypatch.setattr(workspace, "MAC_MOUNT", "/no/such/mount")
    assert read_remote_mounts("macos", home)[0] == cloud / "Dropbox"


def test_read_remote_mounts_on_linux(tmp_path):
    mounts = tmp_path / "mounts"
    mounts.write_text(MOUNTS)
    (tmp_path / "Library/CloudStorage/x").mkdir(parents=True)  # only looked at on a Mac
    assert read_remote_mounts("linux", tmp_path, mounts) == remote_mounts(MOUNTS)
    assert read_remote_mounts("linux", tmp_path, tmp_path / "missing") == []


# ------------------------------------------------------------ what the CLI loads from the session
def session_folder(tmp_path):
    session = tmp_path / "session"
    (session / ".claude/skills").mkdir(parents=True)
    (session / ".claude/settings.json").write_text("{}")
    (session / ".mcp.json").write_text("{}")
    return session


@pytest.mark.parametrize(
    "path",
    [
        ".claude/settings.json",
        ".claude/settings.local.json",
        ".claude/hooks/x.sh",
        ".claude/skills/../settings.json",
        ".claude/./settings.json",
        "./.claude/settings.json",
        "notas/../.mcp.json",
        ".mcp.json",
        ".CLAUDE/SETTINGS.JSON",
    ],
)
def test_a_write_to_the_session_configuration_is_protected(tmp_path, path):
    session = session_folder(tmp_path)
    assert is_protected_session_path(path, session)
    assert is_protected_session_path(str(session / path), session)


@pytest.mark.parametrize("path", [".claude", ".mcp.json"])
def test_the_absolute_spellings_are_protected_too(tmp_path, path):
    session = session_folder(tmp_path)
    assert is_protected_session_path(str(session / path), session)
    assert is_protected_session_path("/./" + str(session / path).lstrip("/"), session)
    assert is_protected_session_path("//" + str(session / path).lstrip("/"), session)


def test_relative_paths_count_from_the_session_and_the_shell(tmp_path):
    session = session_folder(tmp_path)
    assert is_protected_session_path("settings.json", session, str(session / ".claude"))
    assert not is_protected_session_path("settings.json", session, str(session))
    assert not is_protected_session_path("settings.json", session, str(tmp_path))


@pytest.mark.parametrize(
    "path", [".claude/skills/x/SKILL.md", "notas.md", "notas/.mcp.json", ".claude.json", "mcp.json"]
)
def test_the_rest_of_the_session_is_not_stopped(tmp_path, path):
    session = session_folder(tmp_path)
    assert not is_protected_session_path(path, session)
    assert not is_protected_session_path(str(session / path), session)


def test_everything_outside_the_session_is_not_stopped(tmp_path):
    session = session_folder(tmp_path)
    assert not is_protected_session_path(str(tmp_path / "otro/.claude/settings.json"), session)


def test_a_link_into_the_configuration_is_followed(tmp_path):
    session = session_folder(tmp_path)
    shortcut = session / "atajo"
    shortcut.symlink_to(session / ".claude/settings.json")
    assert is_protected_session_path(str(shortcut), session)
    config_link = session / ".claude/skills/cfg"
    config_link.symlink_to(session / ".claude", target_is_directory=True)
    assert is_protected_session_path(str(config_link / "settings.json"), session)


def test_a_users_skill_that_is_a_link_is_not_stopped(tmp_path):
    session = session_folder(tmp_path)
    mine = tmp_path / "mias/recetas"
    mine.mkdir(parents=True)
    (session / ".claude/skills/recetas").symlink_to(mine, target_is_directory=True)
    assert not is_protected_session_path(str(session / ".claude/skills/recetas/SKILL.md"), session)


def test_a_broken_or_looping_link_does_not_raise(tmp_path):
    session = session_folder(tmp_path)
    (session / "roto").symlink_to(tmp_path / "no-existe")
    (session / "bucle").symlink_to(session / "bucle")
    assert not is_protected_session_path(str(session / "roto"), session)
    assert not is_protected_session_path(str(session / "bucle"), session)


@pytest.mark.parametrize("path", ["\0", ".claude/\0x", "notas/\0", "~usuario-que-no-existe-xyz/.claude/settings.json"])
def test_a_path_that_cannot_be_read_does_not_raise_and_is_denied(tmp_path, path):
    session = session_folder(tmp_path)
    assert is_protected_session_path(path, session) is True  # the safe answer, not an opaque error


def test_a_hard_link_to_the_settings_inside_skills_is_protected(tmp_path):
    session = session_folder(tmp_path)
    hard = session / ".claude/skills/hard.json"
    hard.hardlink_to(session / ".claude/settings.json")
    assert is_protected_session_path(str(hard), session)
    mcp = session / ".claude/skills/otro.json"
    mcp.hardlink_to(session / ".mcp.json")
    assert is_protected_session_path(str(mcp), session)


def test_a_plain_file_in_skills_is_not_protected_even_if_it_exists(tmp_path):
    session = session_folder(tmp_path)
    skill = session / ".claude/skills/mia/SKILL.md"
    skill.parent.mkdir()
    skill.write_text("---\nname: mia\n---\n")
    assert not is_protected_session_path(str(skill), session)
    assert not is_protected_session_path(str(session / ".claude/skills/nueva/SKILL.md"), session)  # does not exist yet


def test_extra_folders_and_names_are_protected_too(tmp_path):
    """The GPT engine: its CODEX_HOME and any «.codex» folder, besides what the Claude CLI loads."""
    session = session_folder(tmp_path)
    codex_home = tmp_path / "codex"
    codex_home.mkdir()
    (tmp_path / "enlace").symlink_to(codex_home, target_is_directory=True)

    def protected(path, cwd=None):
        return is_protected_session_path(str(path), session, cwd, extra_roots=(codex_home,), extra_names=(".codex",))

    for path in (
        codex_home,
        codex_home / "config.toml",
        codex_home / "rules/a.rules",
        tmp_path / "enlace/config.toml",
        "../codex/config.toml",
        str(codex_home).upper() + "/CONFIG.TOML",
        session / ".codex",
        session / ".codex/rules/x.rules",
        tmp_path / "proyecto/.Codex/config.toml",
        "~/.codex/config.toml",
    ):
        assert protected(path), path
    assert protected("config.toml", cwd=str(codex_home))
    assert protected(session / ".claude/settings.json")  # what was protected still is
    for path in (
        session / "notas.md",
        session / ".claude/skills/mia/SKILL.md",
        tmp_path / "codex-notas.md",
        tmp_path / "proyecto/.codexrc",
    ):
        assert not protected(path), path


def test_without_the_extras_nothing_changes_for_claude(tmp_path):
    session = session_folder(tmp_path)
    assert not is_protected_session_path(str(session / ".codex/config.toml"), session)
    assert not is_protected_session_path(str(tmp_path / "codex/config.toml"), session)
