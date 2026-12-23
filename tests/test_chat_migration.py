"""Estrela separada de Claude Code (parte 2): los chats que ya había pasan a la carpeta propia (C4).

Contrato: `core/claude_home.py:migrate_chats(old_projects, new_projects, session_dir)` copia `<id>.jsonl` y
`<id>/` de la carpeta de la sesión, cada uno a un temporal y renombrado. No sobrescribe, no copia `memory/`, no sigue
enlaces y nunca borra ni cambia los originales. Deja la marca `.migrated` (bajo la carpeta nueva) solo si todo salió
bien.

Todo es falso y vive en carpetas temporales. El módulo se importa dentro de cada prueba: mientras no exista, fallan una
a una.
"""

import contextlib
import importlib
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
from claude_agent_sdk import get_session_messages, list_sessions, project_key_for_directory

CHAT = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
THIRD = "33333333-3333-4333-8333-333333333333"
OLD_TIME = 1_700_000_000  # the originals are old: their dates must survive
SECRET = "SECRETO-FUERA-DE-LA-CARPETA"

not_root = pytest.mark.skipif(os.geteuid() == 0, reason="root reads and writes anyway")


def migrate(old: Path, new: Path, session: Path):
    return importlib.import_module("claude_panel.core.claude_home").migrate_chats(old, new, session)


def chat_lines(session_id: str, cwd: Path, text: str) -> str:
    """A fake transcript with one question and one answer, as the CLI writes them."""
    common = {"sessionId": session_id, "cwd": str(cwd), "timestamp": "2026-12-01T10:00:00.000Z"}
    first, second = session_id[:-1] + "a", session_id[:-1] + "b"
    lines = [
        {**common, "type": "user", "uuid": first, "parentUuid": None, "message": {"role": "user", "content": text}},
        {
            **common,
            "type": "assistant",
            "uuid": second,
            "parentUuid": first,
            "message": {"role": "assistant", "content": [{"type": "text", "text": "respuesta falsa"}]},
        },
    ]
    return "".join(json.dumps(line) + "\n" for line in lines)


def write_chat(projects: Path, session: Path, session_id: str, text: str = "pregunta falsa") -> Path:
    folder = projects / project_key_for_directory(session)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{session_id}.jsonl"
    path.write_text(chat_lines(session_id, session, text))
    return path


def snapshot(root: Path) -> dict:
    """Everything under `root`: what it is, its content, its date and its permissions (links are not followed)."""
    found = {}
    for folder, dirs, files in os.walk(root):
        for name in (*dirs, *files):
            path = Path(folder) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                content = os.readlink(path)
            elif stat.S_ISREG(info.st_mode):
                content = path.read_bytes() if info.st_mode & 0o400 else b"(sin permiso)"
            else:
                content = None
            found[str(path.relative_to(root))] = (info.st_mode, content, info.st_mtime_ns)
    return found


def files_of(root: Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and p.name != ".migrated"}


def set_dates(root: Path) -> None:
    for path in sorted(root.rglob("*"), reverse=True):
        os.utime(path, (OLD_TIME, OLD_TIME), follow_symlinks=False)


def make_folders(tmp_path: Path) -> SimpleNamespace:
    session = tmp_path / "home/.local/state/claude-panel/session"
    session.mkdir(parents=True)
    old, new = tmp_path / "home/.claude/projects", tmp_path / "home/.local/state/claude-panel/claude/projects"
    key = project_key_for_directory(session)
    return SimpleNamespace(session=session, old=old, new=new, old_chats=old / key, new_chats=new / key)


def fill(folders) -> None:
    """What an Estrela 1.8.0 left in ~/.claude, next to the chats of Claude Code."""
    write_chat(folders.old, folders.session, CHAT, "primer chat de Estrela")
    write_chat(folders.old, folders.session, OTHER, "segundo chat de Estrela")
    results = folders.old_chats / CHAT / "tool-results"
    results.mkdir(parents=True)
    (results / "salida.txt").write_text("salida falsa de una herramienta")
    (folders.old_chats / "memory").mkdir()
    (folders.old_chats / "memory/MEMORY.md").write_text("memoria automática de Claude Code")
    other = folders.session.parent / "otro-proyecto"
    other.mkdir()
    write_chat(folders.old, other, THIRD, "chat de Claude Code en otra carpeta")
    set_dates(folders.old.parent)


WANTED = {f"{CHAT}.jsonl", f"{CHAT}/tool-results/salida.txt", f"{OTHER}.jsonl"}


def marks(folders) -> list[Path]:
    return list(folders.new.parent.rglob(".migrated")) if folders.new.parent.exists() else []


@pytest.fixture
def folders(tmp_path):
    made = make_folders(tmp_path)
    yield made
    for folder, dirs, files in os.walk(tmp_path):  # whatever a test locked, pytest must be able to delete it
        for name in (*dirs, *files):
            path = Path(folder) / name
            if not path.is_symlink():
                path.chmod(path.stat().st_mode | 0o600 | (0o100 if path.is_dir() else 0))


# ------------------------------------------------------------ the whole thing
def test_every_chat_of_the_session_is_copied_and_nothing_else(folders):
    fill(folders)
    migrate(folders.old, folders.new, folders.session)
    assert files_of(folders.new) == {f"{folders.new_chats.name}/{name}" for name in WANTED}  # no temporary left
    for name in WANTED:
        assert (folders.new_chats / name).read_bytes() == (folders.old_chats / name).read_bytes()
    assert not (folders.new_chats / "memory").exists()
    assert marks(folders)


def test_the_originals_keep_their_content_and_their_dates(folders):
    fill(folders)
    before = snapshot(folders.old.parent)
    migrate(folders.old, folders.new, folders.session)
    assert snapshot(folders.old.parent) == before


def test_the_copies_keep_the_date_of_the_chat(folders):
    """The history is ordered and dated by the date of the file."""
    fill(folders)
    migrate(folders.old, folders.new, folders.session)
    for name in WANTED:
        assert int((folders.new_chats / name).stat().st_mtime) == OLD_TIME, name


def test_the_copied_chats_are_listed_and_read_from_the_new_folder(folders, monkeypatch):
    fill(folders)
    migrate(folders.old, folders.new, folders.session)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folders.new.parent))
    listed = list_sessions(directory=str(folders.session))
    assert {s.session_id for s in listed} == {CHAT, OTHER}
    assert [m.type for m in get_session_messages(CHAT, directory=str(folders.session))] == ["user", "assistant"]


def test_a_session_folder_with_spaces_dots_and_accents(tmp_path, monkeypatch):
    """The name of the folder of the chats is the one the SDK and the CLI compute for that session."""
    folders = make_folders(tmp_path / "José Peña.d")
    write_chat(folders.old, folders.session, CHAT)
    migrate(folders.old, folders.new, folders.session)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folders.new.parent))
    assert [s.session_id for s in list_sessions(directory=str(folders.session))] == [CHAT]


# ------------------------------------------------------------ again, and half done
def test_a_second_run_neither_overwrites_nor_brings_back(folders):
    fill(folders)
    migrate(folders.old, folders.new, folders.session)
    (folders.new_chats / f"{CHAT}.jsonl").write_text("el chat siguió en Estrela")
    (folders.new_chats / f"{OTHER}.jsonl").unlink()  # deleted in the new folder
    before = snapshot(folders.old.parent)
    migrate(folders.old, folders.new, folders.session)
    assert (folders.new_chats / f"{CHAT}.jsonl").read_text() == "el chat siguió en Estrela"
    assert not (folders.new_chats / f"{OTHER}.jsonl").exists()
    assert snapshot(folders.old.parent) == before


def test_a_half_done_migration_is_finished(folders):
    """A run that was cut: one chat is already there, there is no mark."""
    fill(folders)
    folders.new_chats.mkdir(parents=True)
    (folders.new_chats / f"{CHAT}.jsonl").write_text("ya estaba, y distinto")
    migrate(folders.old, folders.new, folders.session)
    assert (folders.new_chats / f"{CHAT}.jsonl").read_text() == "ya estaba, y distinto"
    assert (folders.new_chats / f"{OTHER}.jsonl").read_bytes() == (folders.old_chats / f"{OTHER}.jsonl").read_bytes()
    assert (folders.new_chats / CHAT / "tool-results/salida.txt").is_file()
    assert marks(folders)


def test_what_already_exists_in_the_destination_is_not_overwritten(folders):
    fill(folders)
    (folders.new_chats / CHAT / "tool-results").mkdir(parents=True)
    (folders.new_chats / CHAT / "tool-results/salida.txt").write_text("la de la carpeta nueva")
    (folders.new_chats / f"{OTHER}.jsonl").write_text("el de la carpeta nueva")
    migrate(folders.old, folders.new, folders.session)
    assert (folders.new_chats / CHAT / "tool-results/salida.txt").read_text() == "la de la carpeta nueva"
    assert (folders.new_chats / f"{OTHER}.jsonl").read_text() == "el de la carpeta nueva"


@pytest.mark.parametrize("exists", [False, True], ids=["sin-carpeta", "carpeta-vacia"])
def test_with_nothing_to_copy_nothing_happens(folders, exists):
    if exists:
        folders.old_chats.mkdir(parents=True)
    migrate(folders.old, folders.new, folders.session)
    assert not folders.new.exists() or files_of(folders.new) == set()
    assert folders.old.exists() is exists


# ------------------------------------------------------------ without permission
@not_root
def test_a_chat_that_cannot_be_read_leaves_no_half_copy_and_is_retried(folders):
    fill(folders)
    locked = folders.old_chats / CHAT / "tool-results/salida.txt"
    locked.chmod(0)
    with contextlib.suppress(OSError):
        migrate(folders.old, folders.new, folders.session)
    assert not marks(folders)
    assert not (folders.new_chats / CHAT).exists()  # the folder of a chat arrives whole or not at all
    locked.chmod(0o600)
    migrate(folders.old, folders.new, folders.session)
    assert files_of(folders.new) == {f"{folders.new_chats.name}/{name}" for name in WANTED}
    assert marks(folders)


@not_root
@pytest.mark.parametrize("locked", ["origen", "destino"])
def test_a_folder_without_permission_leaves_no_mark_and_touches_no_original(folders, locked):
    fill(folders)
    folder, mode = (folders.old_chats, 0) if locked == "origen" else (folders.new, 0o500)
    folder.mkdir(parents=True, exist_ok=True)
    before = snapshot(folders.old.parent)
    normal = folder.stat().st_mode
    folder.chmod(mode)
    try:
        with contextlib.suppress(OSError):
            migrate(folders.old, folders.new, folders.session)
        assert not marks(folders)
    finally:
        folder.chmod(normal)
    assert snapshot(folders.old.parent) == before
    migrate(folders.old, folders.new, folders.session)
    assert files_of(folders.new) == {f"{folders.new_chats.name}/{name}" for name in WANTED}


# ------------------------------------------------------------ links
def test_links_are_not_followed(folders, tmp_path):
    fill(folders)
    outside = tmp_path / "fuera"
    (outside / "carpeta").mkdir(parents=True)
    (outside / "secreto.jsonl").write_text(SECRET)
    (outside / "carpeta/dentro.txt").write_text(SECRET)
    (folders.old_chats / f"{THIRD}.jsonl").symlink_to(outside / "secreto.jsonl")
    (folders.old_chats / THIRD).symlink_to(outside / "carpeta", target_is_directory=True)
    (folders.old_chats / CHAT / "tool-results/enlace.txt").symlink_to(outside / "secreto.jsonl")
    (folders.old_chats / CHAT / "enlace-a-carpeta").symlink_to(outside / "carpeta", target_is_directory=True)
    before = snapshot(folders.old.parent)
    migrate(folders.old, folders.new, folders.session)
    copied = [Path(f) / n for f, _dirs, names in os.walk(folders.new) for n in names]
    assert [p for p in copied if not p.is_symlink() and SECRET.encode() in p.read_bytes()] == []
    assert (folders.new_chats / f"{CHAT}.jsonl").is_file() and (folders.new_chats / f"{OTHER}.jsonl").is_file()
    assert snapshot(folders.old.parent) == before
    assert (outside / "secreto.jsonl").read_text() == SECRET
