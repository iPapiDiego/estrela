"""Hyprland (C6, decisión 12): la regla de ventana y Super+C en un archivo propio, incluido con una sola línea.

Tres formas de configuración: Lua (0.55+), hyprlang nueva (0.53 y 0.54, o 0.55/0.56 sin Lua) e hyprlang antigua
(0.52 o anterior). El `hyprctl` es falso (tests/test_installer_distros.py).
"""

import json
import re
from pathlib import Path

import pytest

from test_installer_distros import Machine, bind, command_words

pytestmark = pytest.mark.slow

# kind -> Hyprland version, configProvider, main config, our file
KINDS = {
    "lua": ("0.57.2", "lua", "hyprland.lua", "estrela.lua"),
    "lua-055": ("0.55.4", "lua", "hyprland.lua", "estrela.lua"),
    "hyprlang-056": ("0.56.0", "hyprlang", "hyprland.conf", "estrela.conf"),
    "hyprlang": ("0.54.3", "hyprlang", "hyprland.conf", "estrela.conf"),
    "antigua": ("0.52.2", "hyprlang", "hyprland.conf", "estrela.conf"),
}
USER_LUA = '-- mi configuración\nlocal mod = "SUPER"\nhl.bind(mod .. " + Q", hl.dsp.exec_cmd("kitty"))\n'
USER_CONF = "# mi configuración\n$mod = SUPER\nbind = $mod, Q, exec, kitty\n"


class Hypr(Machine):
    def __init__(self, tmp: Path, kind: str = "lua", *, text: str | None = None, **options):
        version, provider, main, own = KINDS[kind]
        super().__init__(
            tmp, options.pop("distro", "arch"), "hyprland", hypr_version=version, hypr_provider=provider, **options
        )
        self.kind = kind
        self.folder = self.home / ".config" / "hypr"
        self.main, self.own = self.folder / main, self.folder / own
        self.original = (USER_LUA if main.endswith(".lua") else USER_CONF) if text is None else text
        self.folder.mkdir(parents=True)
        self.main.write_text(self.original)

    def includes(self) -> list[str]:
        """The lines of the main config that load our file (comments do not count)."""
        comment = "--" if self.main.suffix == ".lua" else "#"
        return [
            line.strip()
            for line in self.main.read_text().splitlines()
            if "estrela" in line and not line.strip().startswith(comment)
        ]

    def own_lines(self) -> list[str]:
        comment = "--" if self.own.suffix == ".lua" else "#"
        return [x.strip() for x in self.own.read_text().splitlines() if x.strip() and not x.strip().startswith(comment)]

    def our_binds(self) -> list[str]:
        if self.own.suffix == ".lua":
            return [x for x in self.own_lines() if x.startswith("hl.bind(")]
        return [x for x in self.own_lines() if re.match(r"bind[a-z]*\s*=", x)]

    def bound_command(self, key: str = "C", *, shift: bool = False) -> list[str]:
        """What Super+C (or Super+Shift+C) runs, as a shell would split it."""
        (line,) = self.our_binds()
        lua = self.own.suffix == ".lua"
        if lua:
            match = re.match(rf'hl\.bind\(\s*"([A-Z +_]+?)\s*\+\s*{key}"\s*,', line)
        else:
            match = re.match(rf"bind\s*=\s*([^,]*),\s*{key}\s*,\s*exec\s*,\s*(.*)$", line)
        assert match, line
        modifiers = sorted(re.findall(r"SUPER|SHIFT|CTRL|ALT", match.group(1)))
        assert modifiers == (["SHIFT", "SUPER"] if shift else ["SUPER"]), line
        if lua:
            return command_words(lua_string(line[line.index("exec_cmd(") + len("exec_cmd(") :]))
        return command_words(match.group(2).replace("##", "#"))


def lua_string(source: str) -> str:
    """The quoted Lua string at the start of `source`. A long bracket is refused: a path could close it."""
    quote = source[0]
    assert quote in "\"'", f"not a quoted string: {source!r}"
    out, i = bytearray(), 1
    escapes = {"n": "\n", "t": "\t", "\\": "\\", '"': '"', "'": "'"}
    while source[i] != quote:
        if source[i] != "\\":
            out += source[i].encode()
            i += 1
            continue
        digits = re.match(r"\d{1,3}", source[i + 1 :])
        if digits:
            out.append(int(digits.group()))
            i += 1 + len(digits.group())
        else:
            out += escapes[source[i + 1]].encode()
            i += 2
    return out.decode()


def autostart_lines(hypr: Hypr) -> list[str]:
    """The lines of our file that run something when Hyprland starts."""
    if hypr.own.suffix == ".lua":
        return [x for x in hypr.own_lines() if "hyprland.start" in x]
    return [x for x in hypr.own_lines() if re.match(r"exec(-once|r|r-once)?\s*=", x)]


def autostart_command(hypr: Hypr) -> list[str]:
    """What that single line runs, as a shell would split it (wiki.hypr.land/configuring/core/autostart)."""
    (line,) = autostart_lines(hypr)
    if hypr.own.suffix == ".lua":
        opening = r'hl\.on\(\s*"hyprland\.start"\s*,\s*function\s*\(\)\s*hl\.exec_cmd\('  # not hl.dsp: it would not run
        found = re.match(opening, line)
        assert found and re.search(r"\)\s*end\s*\)$", line), line
        return command_words(lua_string(line[found.end() :]))
    found = re.match(r"exec-once\s*=\s*(.*)$", line)
    assert found, line
    return command_words(found.group(1).replace("##", "#"))


def include_target(hypr: Hypr) -> Path:
    (line,) = hypr.includes()
    if hypr.main.suffix == ".lua":
        assert re.fullmatch(r"""pcall\(\s*require\s*,\s*["']estrela["']\s*\)""", line), line
        return hypr.folder / "estrela.lua"
    match = re.fullmatch(r"source\s*=\s*(.+)", line)
    assert match, line
    return Path(match.group(1).replace("~", str(hypr.home), 1))


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_our_file_is_written_and_included_once(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    assert include_target(hypr) == hypr.own and hypr.own.is_file()
    assert hypr.main.read_text().startswith(hypr.original)  # the user's lines, untouched
    copies = [p for p in hypr.folder.iterdir() if p not in (hypr.main, hypr.own) and p.is_file()]
    assert [p.read_text() for p in copies] == [hypr.original]  # a copy of before, and only one
    assert hypr.bound_command() == [hypr.toggle()]
    other = "hyprland.conf" if hypr.main.suffix == ".lua" else "hyprland.lua"
    assert not (hypr.folder / other).exists()  # creating the other one would change which file Hyprland reads


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_the_window_rule_uses_the_syntax_of_that_version(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    text = "\n".join(hypr.own_lines())
    assert "claude-panel" in text
    if kind.startswith("lua"):
        assert re.search(r"hl\.window_rule\(", text) and re.search(r"float\s*=\s*true", text), text
        assert "windowrule" not in text and "bind =" not in text
    elif kind == "antigua":
        assert re.search(r"windowrule(v2)?\s*=\s*float\s*,\s*class:\^\(claude-panel\)\$", text), text
        assert "match:" not in text and "hl." not in text
    else:
        assert re.search(r"match:class\s*=?\s*\^\(claude-panel\)\$", text) and "float" in text, text
        assert "class:^" not in text.replace("match:class:^", "") and "hl." not in text


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_installing_twice_duplicates_nothing(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    first = {p.name: p.read_text() for p in hypr.folder.iterdir()}
    # as the running compositor answers once our bind is loaded: our own shortcut is not «occupied»
    hypr.hypr_set(binds=[bind("C", "exec", hypr.toggle())])
    out = hypr.installed()
    assert len(hypr.includes()) == 1 and hypr.bound_command() == [hypr.toggle()]
    assert {p.name: p.read_text() for p in hypr.folder.iterdir()} == first
    assert not re.search(r"(?i)Super\+C.*(ocupad|en uso)", out), out


@pytest.mark.parametrize("kind", ["lua", "hyprlang"])
def test_a_config_without_a_last_newline_is_not_glued_to(tmp_path, kind):
    last = 'hl.bind("SUPER + Q", hl.dsp.window.close())' if kind == "lua" else "bind = SUPER, Q, killactive"
    hypr = Hypr(tmp_path, kind, text=last)
    hypr.installed()
    assert hypr.main.read_text().splitlines()[0] == last and include_target(hypr) == hypr.own


@pytest.mark.parametrize("kind", ["lua", "hyprlang"])
def test_a_config_that_is_a_link_to_dotfiles_stays_a_link(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    real = hypr.home / "dotfiles" / "hypr" / hypr.main.name
    real.parent.mkdir(parents=True)
    hypr.main.rename(real)
    hypr.main.symlink_to(real)
    hypr.installed()
    assert hypr.main.is_symlink() and hypr.main.resolve() == real.resolve()
    assert real.read_text().startswith(hypr.original) and include_target(hypr) == hypr.own
    copies = [p for folder in (hypr.folder, real.parent) for p in folder.iterdir() if not p.is_symlink()]
    assert hypr.original in [p.read_text() for p in copies if p.is_file()]


def test_a_hypr_folder_that_is_a_link_stays_a_link(tmp_path):
    hypr = Hypr(tmp_path, "lua")
    real = hypr.home / "dotfiles" / "hypr"
    real.parent.mkdir(parents=True)
    hypr.folder.rename(real)
    hypr.folder.symlink_to(real, target_is_directory=True)
    hypr.installed()
    assert hypr.folder.is_symlink() and "estrela" in (real / "hyprland.lua").read_text()


@pytest.mark.parametrize("name", ["mis cosas/repo", "José's apps/repo", 'repo "v2"', "año (x) [y]"])
@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_super_c_works_with_any_path(tmp_path, kind, name):
    hypr = Hypr(tmp_path, kind, repo_name=name)
    hypr.installed()
    assert hypr.bound_command() == [hypr.toggle()], hypr.own.read_text()


def test_a_path_that_looks_like_lua_stays_text(tmp_path):
    hypr = Hypr(tmp_path, "lua", repo_name='x"), os.exit(), ("')
    hypr.installed()
    assert hypr.bound_command() == [hypr.toggle()], hypr.own.read_text()


TAKEN = {
    "lua": 'hl.bind("SUPER + C", hl.dsp.exec_cmd("kitty --clase calculadora"))\n',
    "hyprlang": "bind = SUPER, C, exec, kitty --clase calculadora\n",
    "antigua": "bind = SUPER, C, exec, kitty --clase calculadora\n",
}


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_a_super_c_in_use_is_not_taken_and_it_is_said(tmp_path, kind):
    original = (USER_LUA if kind == "lua" else USER_CONF) + TAKEN[kind]
    hypr = Hypr(tmp_path, kind, text=original)
    # the running compositor says it too; Lua binds show up as «__lua» with a number
    occupant = bind("C", "__lua", "3") if kind == "lua" else bind("C", "exec", "kitty --clase calculadora")
    hypr.hypr_set(binds=[occupant])
    out = hypr.installed()
    assert hypr.bound_command(shift=True) == [hypr.toggle()]  # the next key over (G8)
    assert "claude-panel" in hypr.own.read_text()  # the window rule is still ours to add
    assert hypr.main.read_text().startswith(original)
    assert "Super+C" in out and re.search(r"(?i)ocupad|ya (lo )?(está|usa)|en uso", out), out
    assert re.search(r"Super\+(Shift|Mayús)\+C", out), out
    if kind != "lua":
        assert "kitty" in out, out  # says who has it


# Super+Shift+C in use too
SHIFT_TAKEN = {
    "lua": 'hl.bind("SUPER + SHIFT + C", hl.dsp.exec_cmd("kitty"))\n',
    "hyprlang": "bind = SUPER SHIFT, C, exec, kitty\n",
    "antigua": "bind = SUPER SHIFT, C, exec, kitty\n",
}


@pytest.mark.parametrize("where", ["config", "running"])
@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_with_both_keys_taken_nothing_is_taken(tmp_path, kind, where):
    text = (USER_LUA if kind == "lua" else USER_CONF) + TAKEN[kind]
    hypr = Hypr(tmp_path, kind, text=text + (SHIFT_TAKEN[kind] if where == "config" else ""))
    if where == "running":
        hypr.hypr_set(binds=[bind("C", "exec", "kitty", modmask=65)])  # bound in a file sourced by the main one
    out = hypr.installed()
    assert hypr.our_binds() == [], hypr.own.read_text()
    assert "Super+C" in out and re.search(r"(?i)ocupad|ya (lo )?(está|usa)|en uso", out), out


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_installing_again_keeps_the_shifted_key(tmp_path, kind):
    hypr = Hypr(tmp_path, kind, text=(USER_LUA if kind == "lua" else USER_CONF) + TAKEN[kind])
    hypr.installed()
    first = hypr.own.read_text()
    occupant = bind("C", "__lua", "3") if kind == "lua" else bind("C", "exec", "kitty")
    hypr.hypr_set(binds=[occupant, bind("C", "exec", hypr.toggle(), modmask=65)])  # ours is loaded now
    hypr.installed()
    assert hypr.own.read_text() == first and hypr.bound_command(shift=True) == [hypr.toggle()]


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_the_key_the_user_changed_is_kept_when_installing_again(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    (line,) = hypr.our_binds()
    changed = line.replace("SUPER + C", "SUPER + X") if kind == "lua" else line.replace("SUPER, C,", "SUPER, X,")
    assert changed != line
    hypr.own.write_text(hypr.own.read_text().replace(line, changed))
    hypr.installed()
    assert hypr.bound_command("X") == [hypr.toggle()], hypr.own.read_text()


@pytest.mark.parametrize("other", [bind("C", "exec", "kitty", modmask=65), bind("V", "exec", "kitty")])
def test_a_near_miss_does_not_count_as_in_use(tmp_path, other):
    """Super+Shift+C or Super+V are not Super+C."""
    hypr = Hypr(tmp_path, "hyprlang")
    hypr.hypr_set(binds=[other])
    hypr.installed()
    assert hypr.bound_command() == [hypr.toggle()]


# ------------------------------------------------------------ the start at login (F1): Hyprland skips XDG autostart
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_hyprland_starts_it_once_through_toggle_sh(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    assert autostart_command(hypr) == [hypr.toggle(), "autostart"]
    # the line is always there and does nothing by itself: only the box of the app turns the start at login on
    assert not (hypr.home / ".config/autostart/claude-panel.desktop").exists()


@pytest.mark.parametrize("name", ["mis cosas/repo", "José's apps/repo", 'repo "v2"', "a #b (x) [y]"])
@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_the_start_line_works_with_any_path(tmp_path, kind, name):
    hypr = Hypr(tmp_path, kind, repo_name=name)
    hypr.installed()
    assert autostart_command(hypr) == [hypr.toggle(), "autostart"], hypr.own.read_text()


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_installing_again_keeps_a_single_start_line(tmp_path, kind):
    hypr = Hypr(tmp_path, kind)
    hypr.installed()
    hypr.installed()
    assert autostart_command(hypr) == [hypr.toggle(), "autostart"] and len(hypr.includes()) == 1
    assert "toggle.sh" not in hypr.main.read_text()  # it lives in our file, not in the user's


@pytest.mark.parametrize("kind", ["lua", "hyprlang", "antigua"])
def test_the_start_line_does_not_depend_on_the_shortcut(tmp_path, kind):
    hypr = Hypr(tmp_path, kind, text=(USER_LUA if kind == "lua" else USER_CONF) + TAKEN[kind] + SHIFT_TAKEN[kind])
    hypr.installed()
    assert hypr.our_binds() == [] and autostart_command(hypr) == [hypr.toggle(), "autostart"]


def test_the_installer_never_runs_what_the_config_holds(tmp_path):
    mark = tmp_path / "ran"
    hypr = Hypr(tmp_path, "hyprlang", text=f"bind = SUPER, C, exec, $(touch {mark})\n")
    hypr.hypr_set(binds=[bind("C", "exec", f"$(touch {mark}); `touch {mark}`")])
    hypr.installed()
    assert not mark.exists()
    assert not [c for c in hypr.calls("hyprctl") if "dispatch" in c or " eval " in c], json.dumps(hypr.calls("hyprctl"))
