"""The skills of the assistant: the built-in ones (templates/skills, read-only) and the user's own.

The user's skills live in `config.USER_SKILLS_DIR`, one folder with a `SKILL.md` each, and are linked
into the session by `workspace.link_skills`. Each declares its system in the frontmatter
(`sistemas: linux, macos`; `platforms` also works): without that field it is for both.
No SDK and no Qt here. The folder name is the identity of a skill.
"""

import re
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from claude_panel import config
from claude_panel.core.workspace import builtin_skill_folders, skill_tags

SYSTEMS = ("linux", "macos")
NAME_MAX = 40
_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
_SYSTEM_ALIASES = {"mac": "macos", "darwin": "macos", "fedora": "linux"}
_WORD = re.compile(r"\w{3,}")
SIMILAR_ABOVE = 0.5  # Jaccard of the words of two descriptions


class SkillError(ValueError):
    """The skill cannot be added; the message says why, in Spanish."""


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    systems: tuple[str, ...]
    path: Path
    builtin: bool
    has_scripts: bool

    def applies_to(self, platform: str) -> bool:
        return platform in self.systems


def parse_frontmatter(text: str) -> dict[str, str]:
    """The `key: value` lines between the first two `---` lines (no yaml: only single-line values)."""
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        if sep and not line.startswith((" ", "\t")):
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            fields[key.strip().lower()] = value
    return {}  # never closed: not a frontmatter


def parse_systems(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """`linux, macos` -> ("linux", "macos"); nothing (or nothing known) means both systems."""
    words = re.split(r"[,\s]+", value) if isinstance(value, str) else list(value or ())
    found = []
    for word in words:
        word = _SYSTEM_ALIASES.get(word.strip().lower(), word.strip().lower())
        if word in SYSTEMS and word not in found:
            found.append(word)
    return tuple(found) or SYSTEMS


def _has_scripts(folder: Path) -> bool:
    """Anything in the folder that is not a Markdown file (hidden files do not count)."""
    return any(
        item.is_file() and item.suffix.lower() != ".md" and not item.name.startswith(".") for item in folder.rglob("*")
    )


def read_skill(folder: Path, builtin: bool = False) -> Skill | None:
    """The skill in this folder, or None if it has no readable SKILL.md."""
    try:
        meta = parse_frontmatter((folder / "SKILL.md").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    systems = parse_systems(meta.get("sistemas") or meta.get("platforms"))
    return Skill(folder.name, meta.get("description", ""), systems, folder, builtin, _has_scripts(folder))


def _builtin_root(builtin_root: Path | None) -> Path:
    return config.SKILLS_DIR if builtin_root is None else builtin_root


def _user_root(user_root: Path | None) -> Path:
    return config.USER_SKILLS_DIR if user_root is None else user_root


def builtin_names(builtin_root: Path | None = None) -> set[str]:
    """Every built-in name, of any system: the user's skills cannot take them."""
    root = _builtin_root(builtin_root)
    return {skill.parent.name for skill in root.glob("*/*/SKILL.md")}


def _user_folders(user_root: Path) -> list[Path]:
    return sorted(skill.parent for skill in user_root.glob("*/SKILL.md"))


def user_skill_count(user_root: Path | None = None) -> int:
    """How many own skills there are, for any system and turned on or off: the limit counts all of them."""
    return len(_user_folders(_user_root(user_root)))


def user_skill_folders(user_root: Path, platform: str, disabled: Iterable[str] = ()) -> dict[str, Path]:
    """name -> folder of the user's skills that are for `platform` and not turned off."""
    off = set(disabled)
    found = {}
    for folder in _user_folders(user_root):
        skill = read_skill(folder)
        if skill and skill.applies_to(platform) and folder.name not in off:
            found[folder.name] = folder
    return found


def list_skills(
    platform: str,
    disabled: Iterable[str] = (),
    *,
    builtin_root: Path | None = None,
    user_root: Path | None = None,
) -> list[Skill]:
    """The built-in skills linked here for `platform`, then the user's (those not in `disabled` and for this system)."""
    skills = []
    for folder in builtin_skill_folders(_builtin_root(builtin_root), platform, skill_tags(platform)).values():
        if skill := read_skill(folder, builtin=True):
            skills.append(skill)
    for folder in user_skill_folders(_user_root(user_root), platform, disabled).values():
        if skill := read_skill(folder):
            skills.append(skill)
    return skills


def list_user_skills(*, user_root: Path | None = None) -> list[Skill]:
    """All the user's own skills, for any system, turned on or off: what Ajustes shows and counts."""
    return [skill for folder in _user_folders(_user_root(user_root)) if (skill := read_skill(folder))]


def validate(
    name: str,
    description: str,
    *,
    builtin_root: Path | None = None,
    user_root: Path | None = None,
) -> list[str]:
    """What is wrong with a new skill, in Spanish; an empty list means it can be added."""
    problems = []
    if not isinstance(name, str) or not _NAME.fullmatch(name) or len(name) > NAME_MAX:
        problems.append(
            f"El nombre debe tener solo letras minúsculas, números y guiones, y {NAME_MAX} caracteres como máximo."
        )
    elif name in builtin_names(builtin_root):
        problems.append(f"«{name}» es el nombre de una skill de serie: elige otro.")
    elif (_user_root(user_root) / name).exists():
        problems.append(f"Ya tienes una skill llamada «{name}».")
    description = description.strip() if isinstance(description, str) else ""
    if not description:
        problems.append("Falta la descripción: dice cuándo debe usarse la skill.")
    elif len(description) > config.SKILL_DESCRIPTION_MAX:
        problems.append(f"La descripción pasa de {config.SKILL_DESCRIPTION_MAX} caracteres.")
    if user_skill_count(user_root) >= config.USER_SKILLS_MAX:
        problems.append(f"Ya tienes {config.USER_SKILLS_MAX} skills propias, el máximo.")
    return problems


def _raise_if_invalid(problems: list[str]) -> None:
    if problems:
        raise SkillError(" ".join(problems))


def create_skill(
    name: str,
    description: str,
    body: str,
    systems: str | Iterable[str] | None,
    *,
    builtin_root: Path | None = None,
    user_root: Path | None = None,
) -> Skill:
    """Write `<user skills>/<name>/SKILL.md` (only that file: scripts come in through `import_skill`)."""
    description = " ".join(description.split()) if isinstance(description, str) else ""
    _raise_if_invalid(validate(name, description, builtin_root=builtin_root, user_root=user_root))
    folder = _user_root(user_root) / name
    folder.mkdir(parents=True)
    text = (
        f"---\nname: {name}\ndescription: {description}\nsistemas: {', '.join(parse_systems(systems))}\n---\n\n"
        f"{body.strip()}\n"
    )
    (folder / "SKILL.md").write_text(text, encoding="utf-8")
    skill = read_skill(folder)
    assert skill is not None
    return skill


def import_skill(src_dir: Path, *, builtin_root: Path | None = None, user_root: Path | None = None) -> Skill:
    """Copy a folder with a SKILL.md into the user's skills (a copy: it does not follow the original)."""
    src_dir = Path(src_dir)
    source = read_skill(src_dir)
    if source is None:
        raise SkillError("La carpeta no tiene un SKILL.md legible.")
    meta = parse_frontmatter((src_dir / "SKILL.md").read_text(encoding="utf-8"))
    name = meta.get("name") or src_dir.name
    _raise_if_invalid(validate(name, source.description, builtin_root=builtin_root, user_root=user_root))
    destination = _user_root(user_root) / name
    shutil.copytree(src_dir, destination, ignore=shutil.ignore_patterns(".git", ".DS_Store"))
    skill = read_skill(destination)
    assert skill is not None
    return skill


def delete_skill(name: str, *, user_root: Path | None = None) -> bool:
    """Delete one of the user's skills; False if there is none with that name. Built-in ones are never here."""
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        return False
    folder = _user_root(user_root) / name
    if folder.is_symlink():
        folder.unlink()
        return True
    if not (folder / "SKILL.md").is_file():
        return False
    shutil.rmtree(folder)
    return True


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.lower()))


def similar_to(
    description: str,
    platform: str | None = None,
    *,
    exclude: str = "",
    builtin_root: Path | None = None,
    user_root: Path | None = None,
) -> list[str]:
    """Names of the skills whose description shares most of its words with this one (they would step on each other)."""
    mine = _words(description)
    if not mine:
        return []
    found = []
    for system in (platform,) if platform else SYSTEMS:
        for skill in list_skills(system, builtin_root=builtin_root, user_root=user_root):
            if skill.name == exclude or skill.name in found:
                continue
            theirs = _words(skill.description)
            if theirs and len(mine & theirs) / len(mine | theirs) > SIMILAR_ABOVE:
                found.append(skill.name)
    return found
