"""Folders the assistant can work in, folders it must ignore, and the skills it loads."""

import errno
import json
import os
import re
import stat
import subprocess
from collections.abc import Collection, Iterable
from pathlib import Path

from claude_panel.system import desktop, distro

# Cloud and network filesystems: slow (each stat may hit the network). The assistant
# ignores them unless the user asks for them explicitly.
REMOTE_FS_TYPES = {
    "fuse.rclone",
    "fuse.sshfs",
    "sshfs",
    "nfs",
    "nfs4",
    "cifs",
    "smb3",
    "fuse.s3fs",
    "fuse.gvfsd-fuse",
    "fuse.onedriver",
}
MOUNTS_FILE = Path("/proc/self/mounts")
MAC_REMOTE_FS_TYPES = {"smbfs", "nfs", "afpfs", "webdav", "macfuse", "osxfuse"}
MAC_MOUNT = "/sbin/mount"
# A .claude/skills folder with this file belongs to the app; without it, to the user.
MANAGED_MARK = ".claude-panel-managed"
# Skills of the repo that only make sense on one desktop or distro family: linked only with that tag.
SKILL_REQUIRES = {
    "kde-plasma": "kde",
    "gnome": "gnome",
    "hyprland": "hyprland",
    "fedora-paquetes": "fedora",
    "debian-paquetes": "debian",
    "arch-paquetes": "arch",
    "opensuse-paquetes": "suse",
}
MCP_FILE = ".mcp.json"
# Measured with the CLI 2.1.357: it starts no server of a .mcp.json over 2 MiB. Up to the second size a file is read
# here anyway (another CLI may allow more); past it, nobody knows what is inside.
CLI_MCP_BYTES = 2 * 1024 * 1024
MAX_MCP_BYTES = 4 * 1024 * 1024


def remote_mounts(mounts_text: str) -> list[Path]:
    """Mount points of cloud/network filesystems, from /proc/self/mounts text."""
    found = []
    for line in mounts_text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] in REMOTE_FS_TYPES:
            target = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), parts[1]))
            if target not in found:
                found.append(target)
    return found


def mac_remote_mounts(mount_text: str) -> list[Path]:
    """Same, from the output of macOS `mount`: `source on /point (type, options…)`."""
    found = []
    for line in mount_text.splitlines():
        entry, _, options = line.rpartition(" (")  # the mount point may hold parentheses
        _, _, point = entry.partition(" on ")
        if point and options.rstrip(")").split(",")[0] in MAC_REMOTE_FS_TYPES and Path(point) not in found:
            found.append(Path(point))
    return found


def mac_cloud_dirs(home: Path) -> list[Path]:
    """Synced folders of macOS (OneDrive, Drive, Dropbox, iCloud): not mounts, but reading may download."""
    try:
        dirs = sorted(p for p in (home / "Library/CloudStorage").iterdir() if p.is_dir())
    except OSError:
        dirs = []
    icloud = home / "Library/Mobile Documents"
    return [*dirs, icloud] if icloud.is_dir() else dirs


def read_remote_mounts(platform: str, home: Path, mounts_file: Path = MOUNTS_FILE) -> list[Path]:
    """Cloud and network folders of this machine."""
    if platform != "macos":
        try:
            return remote_mounts(mounts_file.read_text())
        except OSError:
            return []
    try:
        text = subprocess.run([MAC_MOUNT], capture_output=True, text=True, errors="replace", timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        text = ""
    return mac_remote_mounts(text) + mac_cloud_dirs(home)


def steam_library_dirs(home: Path) -> list[Path]:
    """Steam libraries listed in libraryfolders.vdf (games on other disks)."""
    dirs = []
    for vdf in (
        home / ".local/share/Steam/steamapps/libraryfolders.vdf",
        home / ".var/app/com.valvesoftware.Steam/data/Steam/steamapps/libraryfolders.vdf",
        home / "Library/Application Support/Steam/steamapps/libraryfolders.vdf",  # macOS
    ):
        try:
            text = vdf.read_text(errors="replace")
        except OSError:
            continue
        for raw in re.findall(r'"path"\s+"([^"]+)"', text):
            path = Path(raw.replace("\\\\", "\\"))
            if path.is_dir() and path not in dirs:
                dirs.append(path)
    return dirs


def extra_dirs(home: Path) -> list[Path]:
    """The whole home plus Steam libraries outside it (e.g. a games disk)."""
    dirs = [home]
    for path in steam_library_dirs(home):
        if not path.is_relative_to(home):
            dirs.append(path)
    return dirs


def skill_folders(skills_root: Path, platform: str) -> dict[str, Path]:
    """name -> folder of the common skills and the platform's; the platform wins on a name clash."""
    found = {}
    for group in ("common", platform):
        for skill in sorted((skills_root / group).glob("*/SKILL.md")):
            found[skill.parent.name] = skill.parent
    return found


def skill_tags(platform: str) -> tuple[str, ...]:
    """The desktop and distro family in use: what SKILL_REQUIRES is matched against. None outside Linux."""
    return (desktop.detect(), distro.family()) if platform == "linux" else ()


def builtin_skill_folders(skills_root: Path, platform: str, tags: Collection[str] = ()) -> dict[str, Path]:
    """The built-in skills to link here: those of `skill_folders` whose SKILL_REQUIRES tag, if any, is in `tags`."""
    found = skill_folders(skills_root, platform).items()
    return {name: folder for name, folder in found if SKILL_REQUIRES.get(name) in (None, *tags)}


def link_skills(
    session_dir: Path,
    skills_root: Path,
    platform: str,
    user_root: Path | None = None,
    disabled: Iterable[str] = (),
    tags: Collection[str] = (),
) -> list[str] | None:
    """Keep SESSION/.claude/skills with one link per skill into the repo, so `git pull` updates them.

    With `user_root`, the user's own skills for this `platform` (those not in `disabled`) are linked too;
    a built-in skill keeps its name. A skill that was turned off or deleted loses its link on the next call.
    `tags` says the desktop and distro family in use: a skill of SKILL_REQUIRES is linked only with its tag.
    Returns the linked names, or None if that folder is the user's own (no mark): left alone.
    """
    folder = session_dir / ".claude" / "skills"
    if folder.is_symlink() or folder.is_file():  # old layout: one link to the whole repo folder
        folder.unlink()
    elif folder.is_dir() and not (folder / MANAGED_MARK).is_file():
        return None
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MANAGED_MARK).touch()
    wanted = builtin_skill_folders(skills_root, platform, tags)
    if user_root is not None:
        from claude_panel.core.skills import user_skill_folders  # skills.py imports this module

        for name, source in user_skill_folders(user_root, platform, disabled).items():
            wanted.setdefault(name, source)
    for entry in folder.iterdir():
        if entry.is_symlink() and (entry.name not in wanted or entry.readlink() != wanted[entry.name]):
            entry.unlink()
    linked = []
    for name, source in wanted.items():
        link = folder / name
        if not link.exists() and not link.is_symlink():
            link.symlink_to(source, target_is_directory=True)
        if link.is_symlink():  # a real folder with that name is the user's: not counted
            linked.append(name)
    return sorted(linked)


def is_protected_session_path(
    path: str,
    session_dir: Path,
    cwd: str | None = None,
    extra_roots: Iterable[str | Path] = (),
    extra_names: Iterable[str] = (),
) -> bool:
    """Whether writing this file would change what the CLI loads from the session as configuration.

    That is `SESSION/.claude/` (settings with hooks, agents, commands…) except `skills/`, and `SESSION/.mcp.json`
    (servers the CLI starts). Both run commands of their own, with no permission card. Relative paths count from the
    session and from `cwd` (where the CLI's shell is); links are followed, and the case is ignored (macOS). A file in
    `skills/` with more than one hard link could be `settings.json` under another name (`realpath` cannot see it): it
    counts as protected. A path that cannot be read (a NUL, `~nobody`) is denied: the safe answer.

    The GPT engine protects more (core/codex_bridge.py): `extra_roots`, folders whose whole content counts (its
    CODEX_HOME), and `extra_names`, folder or file names protected wherever they are (`.codex`).
    """
    if not isinstance(path, str) or not path.strip():
        return False
    try:
        return _is_protected(path, session_dir, cwd, extra_roots, extra_names)
    except (ValueError, RuntimeError, OSError):
        return True


def _is_protected(
    path: str, session_dir: Path, cwd: str | None, extra_roots: Iterable[str | Path], extra_names: Iterable[str]
) -> bool:
    raw = Path(path).expanduser()
    joined = [raw] if raw.is_absolute() else [Path(base) / raw for base in (session_dir, cwd) if base]
    found = [Path(f(p)) for p in joined for f in (os.path.abspath, os.path.realpath)]
    candidates = {str(c).lower(): c for c in found}
    names = {name.lower() for name in extra_names}
    if any(names.intersection(lowered.split(os.sep)) for lowered in candidates):
        return True
    for extra in extra_roots:
        for folder in {os.path.abspath(extra).lower(), os.path.realpath(extra).lower()}:
            if any(lowered == folder or lowered.startswith(folder + os.sep) for lowered in candidates):
                return True
    for root in {Path(os.path.abspath(session_dir)), Path(os.path.realpath(session_dir))}:
        config_dir = str(root / ".claude").lower()
        skills_dir = str(root / ".claude" / "skills").lower()
        mcp_file = str(root / ".mcp.json").lower()
        for lowered, original in candidates.items():
            if lowered in (mcp_file, config_dir):
                return True
            if not lowered.startswith(config_dir + os.sep):
                continue
            if not (lowered == skills_dir or lowered.startswith(skills_dir + os.sep)):
                return True
            if _hard_linked(original):
                return True
    return False


def mcp_servers_above(session_dir: Path) -> list[str] | None:
    """The servers of the `.mcp.json` of every folder above the session, the ones the CLI would start by itself,
    with no permission card: all of them but the names the session's own file defines (that one wins).

    None if a file above cannot be read here and the CLI might read it (too big, too nested, a failing disk): the
    caller then loads no `.mcp.json` at all. A file the CLI cannot use either (missing, not a regular file, no
    permission, not JSON) has no servers. Nothing is run; links are followed, as the CLI does.
    """
    above: dict[Path, None] = {}
    for path in (Path(os.path.abspath(session_dir)), Path(os.path.realpath(session_dir))):
        above.update(dict.fromkeys(path.parents))
    names: dict[str, None] = {}
    for folder in above:
        servers = _mcp_servers(folder / MCP_FILE, MAX_MCP_BYTES)
        if servers is None:
            return None
        names.update(dict.fromkeys(servers))
    # the session's file, only what the CLI surely takes from it: an entry it skips leaves the one above in place
    own = _mcp_servers(Path(session_dir) / MCP_FILE, CLI_MCP_BYTES, strict=True) or {}
    return [name for name in names if not _is_server(own.get(name))]


def _is_server(entry: object) -> bool:
    return isinstance(entry, dict) and any(isinstance(entry.get(key), str) for key in ("command", "url"))


def _mcp_servers(path: Path, limit: int, *, strict: bool = False) -> dict | None:
    """`mcpServers` of one file ({} if it has none for the CLI); None if it cannot be known. `strict`: no NaN nor
    Infinity, which the CLI rejects (reading more than it does is harmless above, not for the session)."""
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode):  # a folder, a FIFO, a device: never opened, it could block or not end
            return {}
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
    except (FileNotFoundError, NotADirectoryError, PermissionError):
        return {}  # the CLI runs as this user: it cannot read it either
    except OSError as error:
        return {} if error.errno == errno.ELOOP else None
    if len(data) > limit:
        return None

    def reject(value: str):
        raise ValueError(value)

    try:  # as the CLI reads it: a BOM is skipped and bytes that are not UTF-8 are replaced
        content = json.loads(
            data.decode("utf-8", errors="replace").removeprefix("\ufeff"),
            **({"parse_constant": reject} if strict else {}),
        )
    except RecursionError:
        return None  # the CLI takes deeper files than Python
    except ValueError:
        return {}
    servers = content.get("mcpServers") if isinstance(content, dict) else None
    return servers if isinstance(servers, dict) else {}


def _hard_linked(path: Path) -> bool:
    """An existing regular file with more than one name."""
    try:
        info = path.stat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink > 1
