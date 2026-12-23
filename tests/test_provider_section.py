"""Ajustes > Proveedor: la sección, el flujo de la key y el cambio de proveedor en la ventana."""

import json
import os
import threading
import time
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QFrame, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget

from claude_panel import config
from claude_panel.core import chat_providers, providers
from claude_panel.core.history import SessionEntry
from claude_panel.core.key_check import KeyCheck
from claude_panel.system import codex_cli, secrets
from claude_panel.system.codex_auth import ChatGPTAccount, ChatGPTStatus
from claude_panel.theme import fonts, icons, palette, style
from claude_panel.ui import window
from claude_panel.ui.components import provider_section
from claude_panel.ui.components.provider_section import ProviderSection
from claude_panel.ui.provider_flow import ProviderFlow
from conftest import wait_for
from test_memory_window import make_window, notes  # noqa: F401 - the fixture

KEY = "sk-test-0123456789"
RESTORE_LAST_CHAT = window.MainWindow._restore_last_chat  # before the fixture of the other tests turns it off


@pytest.fixture
def section(qapp):
    return ProviderSection("claude")


def pick(section, provider_id):
    if provider_id in ("gpt", "gpt-api"):
        combo = section.openai_access
        combo.setCurrentIndex(combo.findData(provider_id))
        section.radios["gpt"].click()
    else:
        section.radios[provider_id].click()


# ------------------------------------------------------------ the section
def test_the_list_shows_one_entry_per_provider_with_the_active_one_marked(section):
    ids = ["claude", "gpt", "deepseek", "kimi", "glm", "minimax"]
    assert section.radios["gpt"].text() == "OpenAI"
    assert list(section.radios) == ids
    assert section.radios["claude"].text().endswith("activo") and not section.radios["deepseek"].text().endswith(
        "activo"
    )
    section.set_active("deepseek")
    assert section.radios["deepseek"].text().endswith("activo") and not section.radios["claude"].text().endswith(
        "activo"
    )
    assert section.selected() == "deepseek"


def test_claude_is_used_by_subscription_or_by_key(section):
    assert section.selected() == "claude" and not section.key_field.isVisibleTo(section)
    section.access.setCurrentIndex(section.access.findData("claude-api"))
    assert section.selected() == "claude-api" and section.key_field.isVisibleTo(section)
    section.set_active("claude-api")
    assert section.radios["claude"].text().endswith("activo") and section.access.currentData() == "claude-api"


def test_openai_keeps_its_exact_mode_and_only_changes_active_on_request(section):
    selected = []
    section.selected_changed.connect(selected.append)
    pick(section, "gpt-api")
    assert selected == ["gpt-api"] and section.active == "claude"
    section.key_field.setText(KEY)
    pick(section, "deepseek")
    section.radios["gpt"].click()
    assert selected == ["gpt-api", "deepseek", "gpt-api"] and section.key_field.text() == ""

    section.set_active("gpt")
    assert selected[-1] == "gpt-api" and len(selected) == 3
    assert section.active == section.selected() == section.openai_access.currentData() == "gpt"
    assert section.radios["gpt"].text() == "OpenAI  ·  activo"
    assert section.chatgpt.isVisibleTo(section) and not section.key_field.isVisibleTo(section)

    pick(section, "gpt-api")
    assert selected[-1] == "gpt-api" and section.active == "gpt"
    assert section.radios["gpt"].text() == "OpenAI  ·  activo"
    assert not section.chatgpt.isVisibleTo(section) and section.key_field.isVisibleTo(section)


@pytest.fixture
def styled(qapp, dejavu, monkeypatch):
    """The app font (DejaVu Sans, 10 pt) and the stylesheet, as the app has them: the layout depends on both."""
    monkeypatch.setattr(fonts, "_ui", dejavu)
    monkeypatch.setattr(fonts, "_scale", 1.0)
    font = QFont(dejavu)
    font.setPointSizeF(fonts.BASE_PT)
    old_font, old_sheet = qapp.font(), qapp.styleSheet()
    qapp.setFont(font)
    qapp.setStyleSheet(style.stylesheet(Path("x.svg")))
    yield
    qapp.setFont(old_font)
    qapp.setStyleSheet(old_sheet)


def shown_section(width):
    section = ProviderSection("claude")
    section.show()
    section.resize(width, 10)  # no spare height: the layout would spread it between the rows
    for _ in range(6):
        QApplication.processEvents()
    return section


def where(section, widget):
    return widget.mapTo(section, widget.rect().topLeft()), widget.size()


def scrollable_section(width, viewport_height):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    body = QWidget()
    scroll.setWidget(body)
    layout = QVBoxLayout(body)
    layout.setContentsMargins(0, 0, 0, 0)
    section = ProviderSection("claude")
    layout.addWidget(section)
    layout.addStretch()

    scroll.resize(width, viewport_height)
    scroll.show()
    QApplication.processEvents()
    # Keep the content width when the vertical scrollbar takes space beside the viewport.
    scrollbar_width = scroll.width() - scroll.viewport().width()
    scroll.resize(width + scrollbar_width, viewport_height)
    return scroll, section


def assert_button_row(parent, *expected):
    for _ in range(6):
        QApplication.processEvents()
    shown = [button for button in parent.findChildren(QPushButton) if button.isVisible()]
    assert set(shown) == set(expected)
    for button in shown:
        # Offscreen styles may have no native layout margins, so also check the Qt setting that bypasses them.
        assert button.testAttribute(Qt.WA_LayoutUsesWidgetRect), button.text()
        assert parent.rect().contains(button.geometry()), button.text()
    for first, second in combinations(shown, 2):
        assert not first.geometry().intersects(second.geometry()), (first.text(), second.text())


@pytest.mark.parametrize("provider_id", ["gpt-api", "deepseek"])
@pytest.mark.parametrize(("viewport_height", "must_scroll"), [(180, True), (730, False)])
def test_key_buttons_fit_when_wrapping_and_changing_state(styled, provider_id, viewport_height, must_scroll):
    scroll, section = scrollable_section(250, viewport_height)
    pick(section, provider_id)
    assert_button_row(section.buttons_row, section.save)
    assert section.width() == 250

    section.set_key_state(provider_id, True)
    assert_button_row(section.buttons_row, section.delete, section.use, section.save)
    assert section.width() == 250
    assert section.save.y() > section.delete.geometry().bottom()
    if must_scroll:
        assert section.height() > scroll.viewport().height()
        assert scroll.verticalScrollBar().maximum() > 0
        assert scroll.widget().rect().contains(section.geometry())

    section.set_busy(True)
    assert_button_row(section.buttons_row, section.delete, section.use, section.save)
    section.set_busy(False)
    section.set_active(provider_id)
    assert_button_row(section.buttons_row, section.delete, section.save)

    pick(section, "claude")
    assert_button_row(section.buttons_row, section.use)
    scroll.close()


def test_chatgpt_buttons_fit_when_changing_account_state(styled):
    scroll, section = scrollable_section(398, 730)
    pick(section, "gpt")
    assert_button_row(section.buttons_row, section.use)

    section.set_active("gpt")
    assert_button_row(section.buttons_row)
    controls = section.chatgpt
    row = controls.buttons["login"].parentWidget()
    for phase, action, account in (
        ("signed_out", "login", None),
        ("signing_in", "cancel", None),
        ("signed_in", "logout", ChatGPTAccount(email="test@example.invalid", plan="Plus")),
        ("signed_out", "login", None),
    ):
        controls.show_status(ChatGPTStatus(phase, account))
        assert_button_row(row, controls.buttons[action])
    scroll.close()


def test_the_provider_radios_stay_readable_with_a_light_system_palette(qapp, styled):
    original = qapp.palette()
    light = QPalette(QColor("white"))
    for role in (QPalette.WindowText, QPalette.ButtonText):
        light.setColor(role, QColor("black"))
    qapp.setPalette(light)
    section = shown_section(380)
    try:
        assert section.radios["claude"].isChecked() and section.radios["claude"].text().endswith("activo")
        for radio in section.radios.values():
            color = radio.palette().color(QPalette.Active, radio.foregroundRole())
            assert color == QColor(palette.TEXT)
        section.set_busy(True)
        for radio in section.radios.values():
            color = radio.palette().color(QPalette.Disabled, radio.foregroundRole()).name()
            assert color == palette.MUTED
            assert palette.contrast(color, palette.FIELD) >= 4.5
        assert section.radios["claude"].isChecked()
    finally:
        section.close()
        qapp.setPalette(original)


@pytest.mark.parametrize(("provider_id", "attribute"), [("claude", "access"), ("gpt", "openai_access")])
def test_the_access_selector_is_on_the_row_of_its_radio_and_whole(styled, provider_id, attribute):
    section = shown_section(380)  # the width of the section in the window (420 px)
    section.set_active(provider_id)
    QApplication.processEvents()
    radio, access = section.radios[provider_id], getattr(section, attribute)
    (radio_pos, radio_size), (access_pos, access_size) = where(section, radio), where(section, access)
    assert access_pos.x() >= radio_pos.x() + radio_size.width()  # to its right...
    radio_middle, access_middle = radio_pos.y() + radio_size.height() / 2, access_pos.y() + access_size.height() / 2
    assert abs(radio_middle - access_middle) <= 2  # ...on the same line
    assert access_pos.x() + access_size.width() <= section.width()  # inside the card
    for index in range(access.count()):  # «Suscripción» and «API key» without «…»
        access.setCurrentIndex(index)
        assert not access.is_elided(), access.currentText()
    assert access.width() >= access.minimumSizeHint().width()
    section.close()


def test_the_claude_selector_paints_its_text_whole_whatever_the_fraction_of_a_pixel(styled, dejavu):
    # A text is as wide as its fractions say (66.36 px for «Suscripción» on a Mac), not the whole number
    # `horizontalAdvance` gives: measured short, the paint cut it with «…» while `is_elided` said it was whole.
    section = shown_section(380)
    access = section.access
    font = QFont(dejavu)
    font.setHintingPreference(QFont.PreferNoHinting)  # fractional advances, as on a Mac
    for tenths in range(80, 160):
        font.setPointSizeF(tenths / 10)
        access.setStyleSheet(f"font-size: {tenths / 10}pt;")  # over the size of the app's sheet
        access.setFont(font)
        access.resize(access.minimumSizeHint())
        painted = access.fontMetrics().elidedText(access.currentText(), Qt.ElideRight, access._text_room())
        assert painted == access.currentText(), f"{tenths / 10} pt: {painted}"
        assert not access.is_elided()
    section.close()


@pytest.mark.parametrize(("provider_id", "attribute"), [("claude", "access"), ("gpt", "openai_access")])
def test_the_access_selector_goes_under_the_text_of_its_radio_when_it_does_not_fit(styled, provider_id, attribute):
    section = shown_section(300)
    section.set_active(provider_id)
    QApplication.processEvents()
    radio, access = section.radios[provider_id], getattr(section, attribute)
    (radio_pos, radio_size), (access_pos, access_size) = where(section, radio), where(section, access)
    assert access_pos.y() >= radio_pos.y() + radio_size.height()  # the next line
    assert access_pos.x() == radio_pos.x() + section._text_indent(radio)  # at the level of the text of the radio
    assert access_pos.x() + access_size.width() <= section.width() and not access.is_elided()
    section.close()


def test_the_claude_selector_stays_in_its_place_when_another_provider_is_picked(styled):
    section = shown_section(380)
    before = where(section, section.access)
    pick(section, "deepseek")
    for _ in range(6):
        QApplication.processEvents()
    assert section.access.isVisibleTo(section) and where(section, section.access) == before
    section.close()


def test_a_third_party_has_a_hidden_key_field(section):
    pick(section, "deepseek")
    field = section.key_field
    assert field.isVisibleTo(section) and field.echoMode() == QLineEdit.Password  # the key is never on screen
    assert (
        not section.save.isEnabled()
        and not section.use.isVisibleTo(section)
        and not section.delete.isVisibleTo(section)
    )
    field.setText(KEY)
    assert section.save.isEnabled() and section.save.text() == "Guardar y probar"


def test_save_hands_the_key_to_the_window_and_waits(section):
    pick(section, "deepseek")
    got = []
    section.save_requested.connect(lambda *args: got.append(args))
    section.key_field.setText(f"  {KEY} ")
    section.save.click()
    assert got == [("deepseek", KEY)]
    section.set_busy(True)
    assert not section.save.isEnabled() and section.save.text() == "Probando…"
    assert not section.key_field.isEnabled()  # nothing can be typed while the key is tested
    section.set_busy(False)
    assert section.save.isEnabled() and section.key_field.isEnabled()


def test_a_saved_key_can_be_used_or_deleted_in_two_clicks(section):
    pick(section, "deepseek")
    section.set_key_state("deepseek", True)
    used, deleted = [], []
    section.activate_requested.connect(used.append)
    section.delete_key_requested.connect(deleted.append)
    assert "guardada" in section.stored.text()
    section.use.click()
    assert used == ["deepseek"]
    section.delete.click()
    assert deleted == [] and "Seguro" in section.delete.text()  # the first click asks
    section.delete.click()
    assert deleted == ["deepseek"]


def test_the_subscription_needs_no_key(section):
    section.set_active("deepseek")
    pick(section, "claude")
    assert section.selected() == "claude" and section.use.isVisibleTo(section) and not section.save.isVisibleTo(section)


def test_the_active_provider_has_no_use_button(section):
    section.set_active("deepseek")
    section.set_key_state("deepseek", True)
    assert not section.use.isVisibleTo(section)


def test_without_a_keychain_nothing_can_be_saved(section):
    section.set_keychain(False)
    pick(section, "kimi")
    section.key_field.setText(KEY)
    assert not section.save.isEnabled() and "llavero" in section.stored.text()


def test_the_key_field_is_disabled_while_the_key_is_tested(section):
    pick(section, "deepseek")
    section.key_field.setText(KEY)
    section.set_busy(True)
    assert not section.key_field.isEnabled() and not section.save.isEnabled()
    section.set_busy(False)
    assert section.key_field.isEnabled() and section.save.isEnabled()


def test_picking_another_provider_clears_what_was_typed(section):
    pick(section, "deepseek")
    section.key_field.setText(KEY)
    pick(section, "kimi")
    assert section.key_field.text() == ""
    assert section.key_field.placeholderText() == "Pega aquí tu key de Kimi"


# ------------------------------------------------------------ the flow
class FakeStore:
    """A keychain for the flow; it notes the thread of every call (none may be the UI thread)."""

    def __init__(self, available=True):
        self.keys, self.is_available, self.calls, self.threads = {}, available, [], []
        self.asked = []  # provider ids whose key was looked up
        self.gate = None  # an Event: a keychain waiting for the user (a locked KWallet)

    def _enter(self, name):
        self.threads.append((name, threading.current_thread()))
        if self.gate is not None:
            self.gate.wait(5)

    def available(self):
        self._enter("available")
        return self.is_available

    def get_key(self, provider_id):
        self.asked.append(provider_id)
        self._enter("get_key")
        return self.keys.get(provider_id)

    def set_key(self, provider_id, key):
        self._enter("set_key")
        if not self.is_available:
            raise secrets.SecretsError(secrets.NO_KEYCHAIN)
        self.calls.append(("set", provider_id))
        self.keys[provider_id] = key

    def delete_key(self, provider_id):
        self._enter("delete_key")
        self.calls.append(("delete", provider_id))
        self.keys.pop(provider_id, None)


@pytest.fixture
def flow(section):
    store, activated, checks, asked = FakeStore(), [], [], []
    looks = []  # the thread of each look for Codex

    def check(provider, key):
        checks.append((provider.id, key))
        return f.result

    def confirm(provider, parent):
        asked.append(provider.id)
        return f.accept

    def codex_problem():
        looks.append(threading.current_thread())
        if f.codex_gate is not None:
            f.codex_gate.wait(5)
        return f.codex

    f = ProviderFlow(section, activated.append, check=check, store=store, confirm=confirm, codex_problem=codex_problem)
    f.result, f.accept = KeyCheck(True, "La key funciona con DeepSeek."), True
    f.store, f.activated, f.checks, f.asked = store, activated, checks, asked
    f.codex, f.codex_gate, f.looks = "", None, looks  # «»: Codex is there and it is new enough
    return f


def type_key(flow, provider_id="deepseek", key=KEY):
    pick(flow.section, provider_id)
    flow.section.key_field.setText(key)
    flow.section.save.click()


def test_a_key_that_works_is_saved_the_limits_are_shown_and_the_provider_is_used(flow):
    type_key(flow)
    assert flow.section.busy and not flow.activated  # tested in a thread: the UI is not waiting
    assert wait_for(lambda: flow.activated)
    assert flow.checks == [("deepseek", KEY)]
    assert flow.store.keys == {"deepseek": KEY} and flow.activated == ["deepseek"]
    assert flow.asked == ["deepseek"]  # the dialog came before the provider was activated
    assert flow.section.key_field.text() == "" and not flow.section.busy  # the key leaves the widget
    assert "funciona" in flow.section.message.text() and "guardada" in flow.section.stored.text()


def test_cancelling_the_dialog_keeps_the_key_but_does_not_activate(flow):
    flow.accept = False
    type_key(flow)
    assert wait_for(lambda: flow.asked)
    assert wait_for(lambda: "no se activó" in flow.section.message.text())
    assert flow.store.keys == {"deepseek": KEY} and flow.activated == []


def test_every_keychain_call_runs_off_the_ui_thread_and_the_answer_comes_back_to_it(flow):
    steps = []
    flow._check = lambda provider, key: steps.append(("check", threading.current_thread())) or flow.result
    flow._activate = lambda provider_id: steps.append(("activate", threading.current_thread()))
    flow.store.keys["kimi"] = KEY
    type_key(flow)
    assert wait_for(lambda: len(steps) == 2)
    (check_step, checked_in), (activate_step, activated_in) = steps
    assert check_step == "check" and checked_in is not threading.main_thread()
    assert activate_step == "activate" and activated_in is threading.main_thread()  # widgets only in the UI thread
    flow.section.activate_requested.emit("kimi")
    flow.section.delete_key_requested.emit("kimi")
    flow.refresh("glm")
    assert wait_for(lambda: {n for n, _ in flow.store.threads} >= {"set_key", "get_key", "delete_key", "available"})
    assert all(thread is not threading.main_thread() for _, thread in flow.store.threads)


def test_switching_quickly_does_not_pile_lookups_and_asks_the_last_one(flow):
    """A locked keychain blocks its thread: 20 switches must not leave 20 threads waiting for the same lock."""
    flow.store.gate = threading.Event()
    flow.store.keys.update({"deepseek": KEY, "kimi": KEY, "glm": KEY})
    flow.refresh("deepseek")
    assert wait_for(lambda: any(name == "available" for name, _ in flow.store.threads))
    flow.refresh("kimi")
    flow.refresh("glm")  # the last one the user picked: the one that will be answered
    time.sleep(0.1)
    assert [name for name, _ in flow.store.threads].count("available") == 1  # no new thread while one waits
    flow.store.gate.set()
    assert wait_for(lambda: flow.store.asked == ["deepseek", "glm"])
    looked = [thread for name, thread in flow.store.threads if name == "get_key"]
    assert len(set(looked)) == 2  # one thread for the look in flight, one for the last provider: never one per switch


def test_a_keychain_that_waits_for_the_user_does_not_freeze_the_ui(flow):
    import threading as t

    flow.store.gate = t.Event()  # a locked KWallet: every call waits
    began = time.monotonic()
    flow.refresh("deepseek")
    flow.section.activate_requested.emit("deepseek")
    flow.section.delete_key_requested.emit("deepseek")
    assert time.monotonic() - began < 0.5  # they returned at once: the work is in threads
    flow.store.gate.set()
    assert wait_for(lambda: flow.store.calls)


@pytest.mark.parametrize("message", ["La key no es válida.", "La cuenta no tiene saldo.", "Sin conexión con DeepSeek."])
def test_a_key_that_fails_is_not_saved_and_says_why(flow, message):
    flow.result = KeyCheck(False, message)
    type_key(flow)
    assert wait_for(lambda: not flow.section.busy)
    assert flow.section.message.text() == message
    assert flow.store.keys == {} and flow.store.calls == [] and flow.activated == [] and flow.asked == []


def test_a_test_that_blows_up_does_not_leave_the_section_waiting(flow):
    def boom(provider, key):
        raise RuntimeError(KEY)

    flow._check = boom
    type_key(flow)
    assert wait_for(lambda: not flow.section.busy)
    assert "No pude probar" in flow.section.message.text() and KEY not in flow.section.message.text()
    assert flow.activated == []


def test_without_a_keychain_a_working_key_is_not_kept_nor_used(flow):
    flow.store.is_available = False
    flow.section.set_keychain(False)
    type_key(flow)  # the button is off: nothing is even tested
    assert flow.checks == []
    flow.section.set_keychain(True)  # the keychain goes away between the test and the save
    flow.section.key_field.setText(KEY)
    flow.section.save.click()
    assert wait_for(lambda: flow.checks)
    assert wait_for(lambda: not flow.section.busy)
    assert "llavero" in flow.section.message.text() and flow.activated == [] and flow.store.keys == {}
    assert flow.asked == []


def test_any_failure_of_the_keychain_is_a_message_not_a_crash(flow):
    def broken(*args):
        raise RuntimeError("D-Bus is gone " + KEY)

    flow.store.get_key = broken
    pick(flow.section, "deepseek")
    assert wait_for(lambda: "llavero" in flow.section.message.text())
    assert KEY not in flow.section.message.text()


def test_using_a_saved_key_checks_the_keychain_shows_the_limits_and_activates_the_provider(flow):
    flow.store.keys["kimi"] = KEY
    pick(flow.section, "kimi")
    flow.section.activate_requested.emit("kimi")
    assert wait_for(lambda: flow.activated == ["kimi"])
    assert flow.asked == ["kimi"]  # the same dialog, again: never activated without seeing it
    flow.section.activate_requested.emit("claude")
    assert flow.activated[-1] == "claude"  # the subscription has no key


def test_the_flow_never_hands_the_key_to_the_activation(flow):
    type_key(flow)
    assert wait_for(lambda: len(flow.activated) == 1)
    flow.section.activate_requested.emit("deepseek")
    assert wait_for(lambda: len(flow.activated) == 2)
    assert all(isinstance(item, str) and KEY not in item for item in flow.activated)


def test_cancelling_the_limits_keeps_the_key_and_a_later_use_asks_again(flow):
    flow.accept = False
    type_key(flow)
    assert wait_for(lambda: "no se activó" in flow.section.message.text())
    assert (
        flow.store.keys == {"deepseek": KEY} and flow.activated == [] and ("delete", "deepseek") not in flow.store.calls
    )
    flow.section.activate_requested.emit("deepseek")  # «Usar»: the dialog again, and still no
    assert wait_for(lambda: len(flow.asked) == 2)
    assert flow.activated == []
    flow.accept = True
    flow.section.activate_requested.emit("deepseek")
    assert wait_for(lambda: flow.activated == ["deepseek"])
    assert flow.asked == ["deepseek"] * 3


def test_a_result_never_activates_a_provider_other_than_the_selected_one(flow):
    type_key(flow, "deepseek")
    flow.section.set_busy(False)  # (the radios are off while testing; this is the belt and braces)
    pick(flow.section, "kimi")  # the user ends up on another provider before the result arrives
    assert wait_for(lambda: flow.store.keys.get("deepseek") == KEY)
    assert wait_for(lambda: "No se activó" in flow.section.message.text())
    assert flow.activated == [] and flow.asked == []


def test_the_providers_cannot_be_picked_while_a_key_is_tested(section):
    section.set_busy(True)
    assert not any(radio.isEnabled() for radio in section.radios.values())
    assert not section.access.isEnabled() and not section.openai_access.isEnabled()
    section.set_busy(False)
    assert all(radio.isEnabled() for radio in section.radios.values())
    assert section.access.isEnabled() and section.openai_access.isEnabled()


def test_using_a_provider_without_a_key_says_so(flow):
    flow.section.activate_requested.emit("glm")
    assert wait_for(lambda: "Falta la key de GLM" in flow.section.message.text())
    assert flow.activated == []


def test_deleting_the_key_of_the_active_provider_goes_back_to_claude(flow):
    flow.store.keys["deepseek"] = KEY
    flow.section.set_active("deepseek")
    flow.section.delete_key_requested.emit("deepseek")
    assert wait_for(lambda: flow.activated == ["claude"])
    assert flow.store.keys == {}
    flow.store.keys["kimi"] = KEY
    flow.section.delete_key_requested.emit("kimi")  # not the one in use: nothing else changes
    assert wait_for(lambda: "kimi" not in flow.store.keys)
    assert flow.activated == ["claude"]


def test_the_key_state_is_asked_to_the_keychain_for_the_shown_provider(flow):
    flow.store.keys["deepseek"] = KEY
    pick(flow.section, "deepseek")  # selected_changed -> refresh
    assert wait_for(lambda: "guardada" in flow.section.stored.text())
    pick(flow.section, "kimi")
    assert wait_for(lambda: "Sin key" in flow.section.stored.text())


def test_the_subscription_does_not_touch_the_keychain(flow):
    flow.refresh("claude")
    assert flow.store.threads == []  # no KWallet/Keychain call for a subscription


# ------------------------------------------------------------ GPT needs Codex
MISSING = codex_cli.MISSING_MESSAGE
OLD = codex_cli.outdated_message("0.100.0", Path("/usr/local/bin/codex"))


def recheck_shown(flow):
    return flow.section.recheck.isVisibleTo(flow.section)


@pytest.mark.parametrize("problem", [MISSING, OLD])
def test_chatgpt_checks_codex_before_activation_without_accessing_the_api_key(flow, problem):
    flow.codex = problem
    pick(flow.section, "gpt")
    assert "ChatGPT" in flow.section.info.text()
    assert not flow.section.key_field.isVisibleTo(flow.section)
    assert not flow.section.chatgpt.isVisibleTo(flow.section)
    flow.section.use.click()
    assert wait_for(lambda: recheck_shown(flow))
    assert problem in flow.section.message.text() and not flow.activated
    flow.codex = ""
    flow.section.recheck.click()
    assert wait_for(lambda: flow.activated == ["gpt"])
    assert flow.asked == ["gpt"] and not flow.store.threads
    assert flow.looks and all(thread is not threading.main_thread() for thread in flow.looks)


@pytest.mark.parametrize("problem", [MISSING, OLD])
def test_without_a_good_codex_the_key_is_kept_but_gpt_is_not_activated(flow, problem):
    flow.codex = problem
    type_key(flow, "gpt-api")
    assert wait_for(lambda: recheck_shown(flow))
    assert flow.store.keys == {"gpt-api": KEY}  # it worked: it is not typed again
    assert flow.activated == [] and flow.asked == []  # not even the dialog
    assert problem in flow.section.message.text() and "npm install -g @openai/codex" in flow.section.message.text()
    assert flow.section.recheck.text() == "Volver a comprobar"
    assert not flow.section.use.isVisibleTo(flow.section)  # one button for one thing
    assert not flow.section.busy and flow.section.key_field.text() == ""


@pytest.mark.parametrize("problem", [MISSING, OLD])
def test_using_a_saved_key_of_gpt_looks_for_codex_first(flow, problem):
    flow.store.keys["gpt-api"] = KEY
    flow.codex = problem
    pick(flow.section, "gpt-api")
    flow.section.activate_requested.emit("gpt-api")
    assert wait_for(lambda: recheck_shown(flow))
    assert flow.activated == [] and flow.asked == [] and problem in flow.section.message.text()


def test_after_installing_codex_checking_again_activates_gpt(flow):
    flow.store.keys["gpt-api"] = KEY
    flow.codex = MISSING
    pick(flow.section, "gpt-api")
    flow.section.activate_requested.emit("gpt-api")
    assert wait_for(lambda: recheck_shown(flow))
    flow.codex = ""  # installed
    flow.section.recheck.click()
    assert wait_for(lambda: flow.activated == ["gpt-api"])
    assert flow.asked == ["gpt-api"] and not recheck_shown(flow) and flow.section.message.text() == ""


def test_a_good_codex_lets_a_new_key_of_gpt_activate(flow):
    type_key(flow, "gpt-api")
    assert wait_for(lambda: flow.activated == ["gpt-api"])
    assert not recheck_shown(flow)


def test_codex_is_looked_for_off_the_ui_thread_and_only_for_gpt(flow):
    flow.store.keys.update({"gpt-api": KEY, "deepseek": KEY})
    pick(flow.section, "deepseek")
    flow.section.activate_requested.emit("deepseek")
    assert wait_for(lambda: flow.activated == ["deepseek"])
    type_key(flow, "kimi")
    assert wait_for(lambda: flow.activated == ["deepseek", "kimi"])
    assert flow.looks == []
    pick(flow.section, "gpt-api")
    flow.section.activate_requested.emit("gpt-api")
    assert wait_for(lambda: "gpt-api" in flow.activated)
    assert flow.looks and all(thread is not threading.main_thread() for thread in flow.looks)


def test_a_slow_look_for_codex_blocks_nothing_and_cannot_be_started_twice(flow):
    flow.store.keys["gpt-api"] = KEY
    flow.codex_gate = threading.Event()
    pick(flow.section, "gpt-api")
    flow.section.activate_requested.emit("gpt-api")
    assert flow.section.busy and "Comprobando" in flow.section.message.text()
    assert not flow.section.use.isEnabled() and not flow.section.radios["kimi"].isEnabled()
    assert flow.activated == []
    flow.codex_gate.set()
    assert wait_for(lambda: flow.activated == ["gpt-api"]) and not flow.section.busy


@pytest.mark.parametrize(("asked_id", "next_id"), [("gpt", "gpt-api"), ("gpt-api", "gpt")])
def test_a_late_codex_error_stays_out_of_the_other_openai_mode(flow, asked_id, next_id):
    section = flow.section
    flow.codex = MISSING
    flow.store.keys["gpt-api"] = KEY
    flow.codex_gate = threading.Event()
    pick(section, asked_id)
    section.activate_requested.emit(asked_id)
    try:
        assert section.busy and not section.openai_access.isEnabled()
        section.set_active(next_id)
        assert section.selected() == next_id
    finally:
        flow.codex_gate.set()
    assert wait_for(lambda: not section.busy)
    assert section.openai_access.isEnabled()
    assert not recheck_shown(flow) and section.message.text() == ""
    assert flow.activated == [] and flow.asked == []


def test_a_look_for_codex_that_blows_up_does_not_leave_the_section_waiting(flow, monkeypatch):
    flow.store.keys["gpt-api"] = KEY

    def broken():
        raise OSError("disco")

    monkeypatch.setattr(flow, "_codex_problem", broken)
    pick(flow.section, "gpt-api")
    flow.section.activate_requested.emit("gpt-api")
    assert wait_for(lambda: "No pude comprobar Codex" in flow.section.message.text())
    assert not flow.section.busy and flow.activated == []


def test_picking_another_provider_hides_checking_again(flow):
    flow.store.keys["gpt-api"] = KEY
    flow.codex = MISSING
    pick(flow.section, "gpt-api")
    flow.section.activate_requested.emit("gpt-api")
    assert wait_for(lambda: recheck_shown(flow))
    pick(flow.section, "deepseek")
    assert not recheck_shown(flow) and flow.section.message.text() == ""


def test_both_openai_modes_share_the_blossom_logo_and_keep_the_fallback(section, monkeypatch, tmp_path):
    def picture(icon):
        return icon.pixmap(16, 16).toImage()

    path = icons.logo_path("gpt")
    assert path is not None and path.name == "openai.svg"
    assert icons.logo_path("gpt-api") == path
    assert icons.logo_svg(path, "#000000") == path.read_bytes()
    assert picture(section.radios["gpt"].icon()) == picture(icons.provider_icon("gpt-api", 16))
    assert picture(section.radios["gpt"].icon()) != picture(section.radios["claude"].icon())

    monkeypatch.setattr(icons, "ROOT", tmp_path)
    for provider_id in ("gpt", "gpt-api"):
        assert icons.logo_path(provider_id) is None
        assert picture(icons.provider_icon(provider_id, 16)) == picture(icons.icon("info", palette.MUTED, 16))


# ------------------------------------------------------------ the window
@pytest.fixture
def keys(keychain):
    """The keychain of the window (an in-memory backend: conftest). `keys.put(provider, key)` leaves a key."""
    return keychain


def shown(combo):
    return [combo.itemText(i) for i in range(combo.count())]


def settle_keys(win, state):
    """Wait for the answer of the keychain (asked in a thread) about the key of the active provider."""
    assert wait_for(lambda: win._key_state is state or (state is None and win._key_problem))


def test_the_window_starts_with_the_claude_subscription(make_window, keys):  # noqa: F811
    win = make_window()
    assert win._provider is providers.CLAUDE and win.settings._account_section.isVisibleTo(win.settings)
    assert shown(win.composer.model) == ["Opus 5.6", "Sonnet 5.6", "Haiku 5.5", "Fable 5.2"]
    assert win._ensure_bridge().born_with == {"provider": "claude"}  # no key anywhere near the bridge
    assert win.header._title.text() == "Estrela"


def test_the_window_starts_with_the_provider_of_the_preferences(make_window, keys):  # noqa: F811
    keys.put("deepseek", KEY)
    win = make_window(
        {"provider": "deepseek", "provider_model:deepseek": "deepseek-v4-pro", "provider_effort:deepseek": "max"}
    )
    assert shown(win.composer.model) == ["DeepSeek Flash", "DeepSeek V4 Pro"]
    assert shown(win.composer.effort) == ["Esfuerzo bajo", "Esfuerzo alto", "Esfuerzo máximo"]
    assert win.composer.model.currentData() == "deepseek-v4-pro" and win.composer.effort.currentData() == "max"
    assert not win.settings._account_section.isVisibleTo(win.settings)  # the Claude login does not matter here
    assert win.provider_section.active == "deepseek"
    assert win._ensure_bridge().born_with == {"provider": "deepseek"}
    assert win.header._title.text() == "Estrela"  # the same with every provider
    assert win.composer.input.placeholderText() == "Pregúntale a Estrela…"


def test_the_provider_section_is_above_the_account(make_window, keys):  # noqa: F811
    win = make_window()
    sections = win.settings._sections
    kinds = [type(sections.itemAt(i).widget()) for i in range(sections.count()) if sections.itemAt(i).widget()]
    assert kinds[1] is ProviderSection


def test_without_the_key_nothing_is_sent_and_the_text_stays(make_window, keys):  # noqa: F811
    win = make_window({"provider": "deepseek"})
    bridge = win._ensure_bridge()
    settle_keys(win, False)
    win.send("hola", [])
    assert win.composer.input.toPlainText() == "hola" and bridge.sent == []
    assert "Falta la key de DeepSeek. Agrégala en Ajustes › Proveedor." in notes(win)


def test_a_locked_keychain_is_told_instead_of_a_missing_key(make_window, keys):  # noqa: F811
    import keyring
    from keyring.backends import fail

    keyring.set_keyring(fail.Keyring())  # no usable keychain (the fixture puts the old one back)
    win = make_window({"provider": "deepseek"})
    win._ensure_bridge()
    assert wait_for(lambda: win._key_problem)
    win.send("hola", [])
    assert "llavero" in " ".join(notes(win))


def test_the_window_never_reads_the_keychain_in_the_ui_thread(make_window, keys, monkeypatch):  # noqa: F811
    seen = []
    real = secrets.get_key
    monkeypatch.setattr(secrets, "get_key", lambda pid: seen.append(threading.current_thread()) or real(pid))
    keys.put("deepseek", KEY)
    win = make_window({"provider": "deepseek"})
    win._ensure_bridge()
    settle_keys(win, True)
    assert seen and all(thread is not threading.main_thread() for thread in seen)


def test_the_subscription_still_asks_to_log_in(make_window, keys):  # noqa: F811
    win = make_window()
    win.account = NS(logged_in=False)
    win.send("hola", [])
    assert win.composer.input.toPlainText() == "hola" and "Primero inicia sesión en Claude." in notes(win)


def test_another_provider_does_not_need_the_claude_login(make_window, keys):  # noqa: F811
    keys.put("deepseek", KEY)
    win = make_window({"provider": "deepseek"})
    win._ensure_bridge()
    settle_keys(win, True)
    win.account = NS(logged_in=False)
    assert win._credential_problem() == ""


def test_switching_starts_a_new_chat_with_the_new_provider(make_window, keys, monkeypatch):  # noqa: F811
    chat_providers.remember("11111111-aaaa", "claude")
    win = make_window({"permission_mode": "auto"})
    bridge = win._ensure_bridge()
    bridge.session_id = "11111111-aaaa"
    win.chat.add_note("algo del chat anterior")
    win.provider_section.show_message("")
    win._switch_provider("deepseek")
    assert bridge.switches == [("deepseek", "deepseek-flash", "high")] and bridge.session_id is None
    assert bridge.reviews == ["11111111-aaaa"]  # what the user said in the old chat is read, with the old provider
    assert win._provider.id == "deepseek" and win.provider_section.active == "deepseek"
    assert shown(win.composer.model) == ["DeepSeek Flash", "DeepSeek V4 Pro"]
    assert notes(win) == ["Proveedor: DeepSeek · chat nuevo"]  # the old chat is gone from the screen
    assert not win.settings._account_section.isVisibleTo(win.settings)
    assert make_window.disk["provider"] == "deepseek"
    assert win._mode == "default" and win.composer.permission_mode == "default"  # Auto does not work there
    assert not [a for a in win.composer._mode_actions.actions() if a.data() == "auto"][0].isVisible()
    assert win.header._title.text() == "Estrela" and win.composer.input.placeholderText() == "Pregúntale a Estrela…"


def test_switching_back_to_claude_shows_its_models_and_account(make_window, keys):  # noqa: F811
    win = make_window({"provider": "deepseek", "model": "sonnet"})
    keys.put("deepseek", KEY)
    win._ensure_bridge()
    win._switch_provider("claude")
    assert shown(win.composer.model)[0] == "Opus 5.6" and win.composer.model.currentData() == "sonnet"  # the old key
    assert win.settings._account_section.isVisibleTo(win.settings)
    assert win.bridge.switches == [("claude", "sonnet", "medium")]
    assert [a for a in win.composer._mode_actions.actions() if a.data() == "auto"][0].isVisible()
    assert win.header._title.text() == "Estrela" and win.composer.input.placeholderText() == "Pregúntale a Estrela…"


def test_the_result_message_is_not_erased_by_the_switch(make_window, keys):  # noqa: F811
    win = make_window()
    win._ensure_bridge()
    win.provider_section.show_message("La key funciona con DeepSeek.", ok=True)
    win._switch_provider("deepseek")
    assert "funciona" in win.provider_section.message.text()


def test_each_provider_remembers_its_model_and_effort(make_window, keys):  # noqa: F811
    win = make_window()
    win._ensure_bridge()
    win._switch_provider("deepseek")
    win.change_model("deepseek-v4-pro")
    win.change_effort("max")
    disk = make_window.disk
    assert disk["provider_model:deepseek"] == "deepseek-v4-pro" and disk["provider_effort:deepseek"] == "max"
    assert "model" not in disk and "effort" not in disk  # those are Claude's
    win.change_model("deepseek-flash")
    win._switch_provider("claude")
    win.change_model("haiku")
    assert disk["provider_model:claude"] == "haiku" and disk["model"] == "haiku"
    win._switch_provider("deepseek")
    assert win._model == "deepseek-flash"


def test_no_key_ends_up_in_the_preferences_the_environment_or_a_file(make_window, keys, tmp_path):  # noqa: F811
    keys.put("deepseek", KEY)
    win = make_window()
    win._ensure_bridge()
    win._switch_provider("deepseek")
    win.change_model("deepseek-v4-pro")
    win._on_session_changed("11111111-aaaa")
    assert KEY not in json.dumps(make_window.disk)
    assert KEY not in "".join(os.environ.values())
    assert KEY not in json.dumps(win.prefs)
    assert KEY not in config.CHAT_PROVIDERS_FILE.read_text()
    assert KEY not in "".join(notes(win))  # nor in what the chat says
    assert not [v for v in vars(win).values() if v == KEY]  # nor held by the window


def test_each_chat_notes_its_provider(make_window, keys):  # noqa: F811
    win = make_window()
    win._ensure_bridge()
    win._on_session_changed("11111111-aaaa")
    win._switch_provider("deepseek")
    win._on_session_changed("22222222-bbbb")
    assert chat_providers.load() == {"11111111-aaaa": "claude", "22222222-bbbb": "deepseek"}


def test_a_chat_notes_its_provider_only_the_first_time(tmp_path):
    path = tmp_path / "chats.json"
    chat_providers.remember("11111111-aaaa", "claude", path)
    chat_providers.remember("22222222-bbbb", "kimi", path)
    chat_providers.remember("11111111-aaaa", "deepseek", path)  # a chat never changes provider
    assert chat_providers.load(path) == {"11111111-aaaa": "claude", "22222222-bbbb": "kimi"}
    assert list(chat_providers.load(path)) == ["11111111-aaaa", "22222222-bbbb"]  # and keeps its place


def test_a_chat_with_no_record_is_claudes_only_if_it_is_older_than_the_providers(tmp_path):
    from datetime import datetime

    path = tmp_path / "chats.json"
    chat_providers.start(path)
    began = chat_providers.since(path)
    records = chat_providers._read(path)
    old, new = datetime.fromtimestamp(began - 3600), datetime.fromtimestamp(began + 3600)
    assert chat_providers.provider_of("33333333-cccc", old, records) is providers.CLAUDE
    assert chat_providers.provider_of("33333333-cccc", new, records) is None  # nobody can tell
    assert chat_providers.provider_of("33333333-cccc", None, records) is None
    assert chat_providers.label(None) == "proveedor desconocido"


def test_the_history_shows_the_provider_of_each_chat(make_window, keys, monkeypatch):  # noqa: F811
    from datetime import datetime

    chat_providers.remember("11111111-aaaa", "claude")
    chat_providers.remember("22222222-bbbb", "deepseek")
    began = chat_providers.since() or 0
    long_ago = datetime.fromtimestamp(began - 86400)
    recent = datetime.fromtimestamp(began + 86400)
    monkeypatch.setattr(
        window.history,
        "list_entries",
        lambda *_: [
            SessionEntry("11111111-aaaa", "chat 1", recent),
            SessionEntry("22222222-bbbb", "chat 2", recent),
            SessionEntry("33333333-cccc", "viejo", long_ago),
            SessionEntry("44444444-dddd", "raro", recent),
        ],
    )
    win = make_window()
    win.toggle_history(True)
    items = [win.history._list.item(i).text() for i in range(win.history._list.count())]
    assert items[0].endswith("· Claude") and items[1].endswith("· DeepSeek")
    assert items[2].endswith("· Claude")  # from before the providers: it was Claude
    assert items[3].endswith("· proveedor desconocido")  # no record and recent: it is not assumed to be Claude's


def test_a_chat_of_another_provider_is_not_resumed(make_window, keys, monkeypatch):  # noqa: F811
    keys.put("deepseek", KEY)
    chat_providers.remember("22222222-bbbb", "deepseek")
    win = make_window()
    bridge = win._ensure_bridge()
    win.open_session("22222222-bbbb")
    assert bridge.resumed == [] and any("es de DeepSeek" in n for n in notes(win))
    win._switch_provider("deepseek")
    win.open_session("22222222-bbbb")
    assert bridge.resumed == ["22222222-bbbb"]


def test_a_chat_nobody_can_place_is_resumed_with_the_active_provider_and_a_warning(make_window, keys):  # noqa: F811
    win = make_window()
    bridge = win._ensure_bridge()
    win.open_session("11111111-aaaa")  # no record, no date: unknown
    assert bridge.resumed == ["11111111-aaaa"]
    assert any("No sé con qué proveedor" in n and "Claude" in n for n in notes(win))


def test_claude_by_subscription_and_by_key_share_their_chats():
    claude, api, deepseek = providers.CLAUDE, providers.CLAUDE_API, providers.DEEPSEEK
    assert chat_providers.same_family(claude, api) and chat_providers.same_family(api, claude)
    assert not chat_providers.same_family(claude, deepseek) and chat_providers.same_family(deepseek, deepseek)


def test_the_last_chat_of_another_provider_is_not_reopened(make_window, keys, monkeypatch):  # noqa: F811
    keys.put("deepseek", KEY)
    chat_providers.remember("22222222-bbbb", "claude")
    monkeypatch.setattr(window.last_session, "load", lambda: "22222222-bbbb")
    saved = []
    monkeypatch.setattr(window.last_session, "save", saved.append)
    monkeypatch.setattr(window.MainWindow, "_restore_last_chat", RESTORE_LAST_CHAT)
    win = make_window({"provider": "deepseek"})
    win._restore_last_chat()
    assert saved == [None] and win._resume_id is None


def test_the_last_chat_nobody_can_place_is_not_reopened_on_its_own(make_window, keys, monkeypatch):  # noqa: F811
    monkeypatch.setattr(window.last_session, "load", lambda: "55555555-eeee")
    monkeypatch.setattr(window.last_session, "saved_at", lambda: None)
    saved = []
    monkeypatch.setattr(window.last_session, "save", saved.append)
    monkeypatch.setattr(window.MainWindow, "_restore_last_chat", RESTORE_LAST_CHAT)
    win = make_window()
    win._restore_last_chat()
    assert saved == [None] and win._resume_id is None


def test_switching_in_the_window_never_logs_out(make_window, keys, monkeypatch):  # noqa: F811
    def forbidden(*args, **kwargs):
        raise AssertionError("claude auth logout must never run when the provider changes")

    keys.put("deepseek", KEY)
    monkeypatch.setattr(window.ClaudeAuth, "logout", forbidden)
    monkeypatch.setattr(window.ClaudeAuth, "login", forbidden)
    win = make_window()
    win._ensure_bridge()
    win._switch_provider("deepseek")
    win._switch_provider("claude")
    assert keys.items[("claude-panel", "deepseek")] == KEY  # and no key was deleted


def test_provider_section_is_a_normal_settings_section():
    assert provider_section.ProviderSection("deepseek").objectName() == "section"
