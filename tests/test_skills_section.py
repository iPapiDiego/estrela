"""Ajustes > Skills: lista, «Agregar…», activar y borrar (ui/components/skills_section.py)."""

import pytest
import shiboken6
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QLabel, QMessageBox

from claude_panel import config
from claude_panel.core import skills
from claude_panel.ui import app_updates, window
from claude_panel.ui.components import skills_section
from claude_panel.ui.components.about_section import AboutSection
from conftest import settle


@pytest.fixture
def make_window(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(window.prefs, "load", dict)
    monkeypatch.setattr(window.prefs, "save", lambda *_: None)
    monkeypatch.setattr(window.ClaudeAuth, "check", lambda _: None)  # no CLI
    monkeypatch.setattr(window.MainWindow, "_restore_last_chat", lambda _: None)
    monkeypatch.setattr(window.active_window, "screen_access", lambda: True)
    monkeypatch.setattr(window.desktop_actions, "accessibility_access", lambda: True)
    monkeypatch.setattr(window.desktop_actions, "typing_ready", lambda: True)
    monkeypatch.setattr(config, "USER_SKILLS_DIR", tmp_path / "config/skills")
    monkeypatch.setattr(config, "PLATFORM", "macos")
    monkeypatch.setattr(config, "APP_BUNDLE", None)
    monkeypatch.setattr(window.Tray, "available", staticmethod(lambda: False))
    monkeypatch.setattr(window.macos, "own_the_edges", lambda _: None)
    monkeypatch.setattr(app_updates.UpdateFlow, "check_if_due", lambda self: None)
    made = []

    def make():
        made.append(window.MainWindow())
        return made[-1]

    yield make
    for main in made:
        shiboken6.delete(main)


def folder_with_skill(root, name, description="Ordenar las fotos por fecha", extra=None, systems=""):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n{systems}---\nPasos\n")
    if extra:
        (folder / extra).write_text("print(1)")
    return folder


@pytest.fixture
def pick(monkeypatch):
    """The folder the user chooses in the dialog, and what they answer to the warning."""
    chosen = {"folder": None, "answer": True, "asked": []}

    def confirm(parent, title, text):
        chosen["asked"].append(text)
        return chosen["answer"]

    monkeypatch.setattr(
        skills_section.QFileDialog, "getExistingDirectory", staticmethod(lambda *_: str(chosen["folder"] or ""))
    )
    monkeypatch.setattr(skills_section, "confirm", confirm)
    return chosen


def test_the_section_comes_before_about_and_lists_the_built_in_skills(make_window):
    win = make_window()
    sections = win.settings._sections
    widgets = [sections.itemAt(i).widget() for i in range(sections.count()) if sections.itemAt(i).widget()]
    assert widgets.index(win.skills_section) == [type(w) for w in widgets].index(AboutSection) - 1
    assert win.skills_section.own_rows == {}
    assert win.skills_section.counter.text() == "0/15"
    assert win.skills_section.rows.count() == len(skills.list_skills("macos"))  # the built-in ones of the Mac


def test_add_imports_a_skill_and_the_checkbox_turns_it_off(make_window, pick, tmp_path):
    win = make_window()
    pick["folder"] = folder_with_skill(tmp_path / "descargas", "ordenar-fotos")
    win.skills_section.add_button.click()
    assert (config.USER_SKILLS_DIR / "ordenar-fotos/SKILL.md").is_file()
    assert pick["asked"] == []  # nothing to warn about
    row = win.skills_section.own_rows["ordenar-fotos"]
    assert row.check.isChecked() and win.skills_section.counter.text() == "1/15"
    assert "ordenar-fotos" in win.skills_section.message.text() and not win.skills_section.message.isHidden()

    row.check.setChecked(False)
    assert win.prefs["skills_disabled"] == ["ordenar-fotos"]
    win.skills_section.own_rows["ordenar-fotos"].check.setChecked(True)
    assert win.prefs["skills_disabled"] == []


def test_a_skill_that_was_turned_off_shows_unchecked_when_the_app_opens(make_window, tmp_path):
    folder_with_skill(config.USER_SKILLS_DIR, "recetas")
    win = make_window()
    assert win.skills_section.own_rows["recetas"].check.isChecked()
    win.prefs["skills_disabled"] = ["recetas"]
    win.toggle_settings(True)  # opening Ajustes reads the folder again
    assert not win.skills_section.own_rows["recetas"].check.isChecked()


def test_a_skill_of_another_system_is_listed_off_with_a_note_and_can_be_deleted(make_window):
    folder_with_skill(config.USER_SKILLS_DIR, "de-mac", systems="sistemas: macos\n")
    folder_with_skill(config.USER_SKILLS_DIR, "de-linux", systems="sistemas: linux\n")
    win = make_window()  # a Mac
    assert set(win.skills_section.own_rows) == {"de-mac", "de-linux"}
    assert win.skills_section.counter.text() == "2/15"  # the list and the counter agree
    here, there = win.skills_section.own_rows["de-mac"], win.skills_section.own_rows["de-linux"]
    assert here.check.isEnabled() and here.check.isChecked() and here.note is None
    assert not there.check.isEnabled() and not there.check.isChecked()
    assert there.note.text() == "Solo Linux: aquí no se usa"
    assert there.delete.isEnabled()
    there.delete.click()
    there.delete.click()
    assert not (config.USER_SKILLS_DIR / "de-linux").exists()
    assert set(win.skills_section.own_rows) == {"de-mac"}


def test_a_skill_of_another_system_is_not_linked_into_the_session(make_window, tmp_path):
    from claude_panel.core.workspace import link_skills

    folder_with_skill(config.USER_SKILLS_DIR, "de-linux", systems="sistemas: linux\n")
    make_window()
    link_skills(tmp_path / "s", config.SKILLS_DIR, "macos", config.USER_SKILLS_DIR)
    assert not (tmp_path / "s/.claude/skills/de-linux").exists()


def test_a_skill_of_another_system_does_not_change_skills_disabled(make_window):
    folder_with_skill(config.USER_SKILLS_DIR, "de-linux", systems="sistemas: linux\n")
    win = make_window()
    win.skills_section.own_rows["de-linux"].check.setChecked(True)  # disabled: nothing happens
    assert "skills_disabled" not in win.prefs or win.prefs["skills_disabled"] == []


def test_a_built_in_skill_is_one_line_with_its_description_as_a_tooltip(make_window):
    win = make_window()
    built_in = [s for s in skills.list_skills("macos") if s.builtin]
    assert built_in
    labels = {}
    for index in range(win.skills_section.rows.count()):
        row = win.skills_section.rows.itemAt(index).widget()
        labels[row.findChildren(QLabel)[1].text()] = row
    for skill in built_in:
        row = labels[skill.name]
        assert skill.description in row.toolTip()
        assert [label.text() for label in row.findChildren(QLabel)][1:] == [skill.name]  # no description label


def test_the_own_skills_keep_their_description_and_the_section_has_its_own_icon(make_window):
    from claude_panel.theme import icons

    folder_with_skill(config.USER_SKILLS_DIR, "recetas", description="Recetas de cocina")
    win = make_window()
    texts = [label.text() for label in win.skills_section.own_rows["recetas"].findChildren(QLabel)]
    assert "Recetas de cocina" in texts
    assert "book" in icons.PATHS and icons.PATHS["book"] != icons.PATHS["tool"]
    assert icons.svg_markup("book", "#fff").startswith("<svg")


def test_the_warning_comes_out_above_the_panel(qapp, monkeypatch):
    seen = {}

    def exec_(box):
        seen["flags"], seen["default"], seen["text"] = box.windowFlags(), box.defaultButton().text(), box.text()
        return QMessageBox.Yes

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    assert skills_section.confirm(None, "Título", "¿Seguro?") is True
    assert seen["flags"] & Qt.WindowStaysOnTopHint
    assert seen["default"].replace("&", "") == "No" and seen["text"] == "¿Seguro?"
    monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.No)
    assert skills_section.confirm(None, "Título", "¿Seguro?") is False


def test_a_skill_with_scripts_asks_before_it_is_added(make_window, pick, tmp_path):
    win = make_window()
    pick["folder"] = folder_with_skill(tmp_path / "d", "con-script", extra="run.py")
    pick["answer"] = False
    win.skills_section.add_button.click()
    assert "scripts" in pick["asked"][0] and "con-script" in pick["asked"][0]
    assert not (config.USER_SKILLS_DIR / "con-script").exists()
    pick["answer"] = True
    win.skills_section.add_button.click()
    assert (config.USER_SKILLS_DIR / "con-script/run.py").is_file() and "con-script" in win.skills_section.own_rows


def test_a_skill_that_looks_like_another_asks_before_it_is_added(make_window, pick, tmp_path):
    folder_with_skill(config.USER_SKILLS_DIR, "fotos")
    win = make_window()
    pick["folder"] = folder_with_skill(tmp_path / "d", "fotos-2")
    pick["answer"] = False
    win.skills_section.add_button.click()
    assert "fotos" in pick["asked"][0] and "pisarse" in pick["asked"][0]
    assert set(win.skills_section.own_rows) == {"fotos"}


def test_a_bad_folder_is_explained_and_not_added(make_window, pick, tmp_path):
    win = make_window()
    pick["folder"] = tmp_path  # no SKILL.md
    win.skills_section.add_button.click()
    assert "SKILL.md" in win.skills_section.message.text()
    pick["folder"] = folder_with_skill(tmp_path / "d", "diagnostico")  # a built-in name
    win.skills_section.add_button.click()
    assert "No pude agregarla" in win.skills_section.message.text()
    assert win.skills_section.own_rows == {} and not config.USER_SKILLS_DIR.exists()


def test_cancelling_the_dialog_does_nothing(make_window, pick):
    win = make_window()
    pick["folder"] = None
    win.skills_section.add_button.click()
    assert win.skills_section.own_rows == {} and win.skills_section.message.isHidden()


def test_delete_needs_two_clicks(make_window):
    folder_with_skill(config.USER_SKILLS_DIR, "recetas")
    win = make_window()
    win.prefs["skills_disabled"] = ["recetas"]
    row = win.skills_section.own_rows["recetas"]
    row.delete.click()
    assert (config.USER_SKILLS_DIR / "recetas").exists() and row.delete.text() == "¿Seguro? Confirmar"
    row._cancel_confirm()  # the time ran out
    assert row.delete.text() == "Borrar"
    row.delete.click()
    row.delete.click()
    assert not (config.USER_SKILLS_DIR / "recetas").exists()
    settle()
    assert win.skills_section.own_rows == {} and win.prefs["skills_disabled"] == []
    assert win.skills_section.counter.text() == "0/15"


def test_the_bridge_is_told_what_is_turned_off_and_relinks(make_window, tmp_path):
    folder_with_skill(config.USER_SKILLS_DIR, "recetas")

    class Bridge:
        skills_disabled = []
        relinked = 0

        def relink_skills(self):
            self.relinked += 1

    win = make_window()
    win._bridge = bridge = Bridge()
    win.skills_section.own_rows["recetas"].check.setChecked(False)
    assert bridge.skills_disabled == ["recetas"] and bridge.relinked == 1
    win._bridge = None  # without a bridge yet (it is created lazily) nothing breaks
    win.skills_section.own_rows["recetas"].check.setChecked(True)


def test_the_bridge_starts_with_the_list_of_the_prefs(make_window, monkeypatch):
    from claude_panel.core import bridge as bridge_mod

    class FakeBridge(QObject):
        models_changed = Signal(str, object)

        def __init__(self, *args, **kwargs):
            super().__init__()
            self.skills_disabled = []
            self.auto_read_only = True
            self.companion = False

        def update_provider(self, provider):
            pass

    monkeypatch.setattr(bridge_mod, "ClaudeBridge", FakeBridge)
    monkeypatch.setattr(window.MainWindow, "_connect_bridge", lambda self: None)
    win = make_window()
    win.prefs["skills_disabled"] = ["recetas"]
    assert win._ensure_bridge().skills_disabled == ["recetas"]
