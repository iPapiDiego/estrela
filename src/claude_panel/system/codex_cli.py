"""Finding the Codex CLI the user installed (the engine of GPT, core/codex_bridge.py). No Qt.

An app opened from Finder or launchd has not the PATH of the terminal (see config.mac_path), and npm installs
`codex` where only the shell of the user looks, so the usual folders are searched too.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

MIN_VERSION = "0.177.4"  # its config and approvals are the ones that were checked (core/codex_config.py)
SYSTEM_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
VERSION_TIMEOUT_S = 10
_VERSION = re.compile(r"\d+\.\d+\.\d+")
MISSING_MESSAGE = (
    "No encuentro Codex, el programa que usa GPT. Instálalo con «npm install -g @openai/codex» o "
    "«brew install --cask codex»."
)


def version_numbers(version: str) -> tuple[int, ...]:
    """The numbers of the version inside this text; () when there is none (older than any)."""
    return tuple(int(part) for part in _VERSION.search(version).group().split(".")) if _VERSION.search(version) else ()


def _runs(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def find_codex() -> Path | None:
    """The `codex` to use: the one in the PATH, else the first of the usual folders; with nvm, the newest node."""
    found = shutil.which("codex")
    if found:
        return Path(found)
    home = Path.home()
    folders = [*(Path(folder) for folder in SYSTEM_DIRS), home / ".local/bin", home / ".npm-global/bin"]
    nvm = sorted(
        (home / ".nvm/versions/node").glob("v*/bin"), key=lambda p: version_numbers(p.parent.name), reverse=True
    )
    return next((folder / "codex" for folder in (*folders, *nvm) if _runs(folder / "codex")), None)


def path_with(codex: Path, path: str) -> str:
    """`path` with the folder of `codex` first: the `codex` of npm is a Node script, and with nvm `node` is
    next to it (not resolving the link: the real script lives elsewhere)."""
    folder = str(codex.parent)
    return os.pathsep.join([folder, *(p for p in path.split(os.pathsep) if p and p != folder)])


def version(codex: Path) -> str:
    """What `codex --version` says («0.177.4»); "" if it cannot run or does not say. Blocks: not for the UI."""
    env = {**os.environ, "PATH": path_with(codex, os.environ.get("PATH", ""))}
    try:
        with tempfile.TemporaryDirectory() as home:  # even `--version` writes in CODEX_HOME: not in ~/.codex
            done = subprocess.run(
                [str(codex), "--version"],
                env={**env, "CODEX_HOME": home},
                capture_output=True,
                text=True,
                errors="replace",
                timeout=VERSION_TIMEOUT_S,
                stdin=subprocess.DEVNULL,
            )
    except (OSError, subprocess.SubprocessError):
        return ""
    found = _VERSION.search(done.stdout)
    return found.group() if done.returncode == 0 and found else ""


_versions: dict[tuple[Path, int], str] = {}  # (codex, its date) -> what it said


def cached_version(codex: Path) -> str:
    """`version()`, asked once per file (its path and date): it starts Node. One that does not say is asked again.
    Blocks: not for the UI."""
    stamp = (codex, codex.stat().st_mtime_ns)
    found = _versions.get(stamp) or version(codex)
    if found:
        _versions[stamp] = found
    return found


def is_supported(found: str) -> bool:
    return version_numbers(found) >= version_numbers(MIN_VERSION)


def outdated_message(found: str, codex: Path) -> str:
    """What to tell the user about a Codex that is older than the one checked, or that does not say its version."""
    have = f"Tienes Codex {found}" if found else f"No pude leer la versión de {codex}"
    return (
        f"{have} y hace falta la {MIN_VERSION} o una más nueva. Actualízalo con «npm install -g @openai/codex» o "
        "«brew upgrade --cask codex»."
    )


def problem() -> str:
    """Why GPT cannot run with what is installed (for the user), or «». Blocks: not for the UI."""
    codex = find_codex()
    if codex is None:
        return MISSING_MESSAGE
    found = version(codex)
    return "" if is_supported(found) else outdated_message(found, codex)
