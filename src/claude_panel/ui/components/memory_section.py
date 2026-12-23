"""Ajustes > «Lo que el panel sabe de ti»: the switch of the automatic memory and what it learned."""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from claude_panel.core.codex_review import REVIEW_MIN_VERSION
from claude_panel.core.memory import CATEGORIES, PROFILE_CATEGORIES, Fact
from claude_panel.theme.fonts import pt
from claude_panel.ui.components.memory_dialog import MemoryEditDialog
from claude_panel.ui.helpers import AccentIcon, clear_layout

CONFIRM_MS = 4000  # the second click of «Borrar todo» must come within this time
EMPTY = "Todavía no sé nada de ti. Lo voy aprendiendo de tus chats, sin guardar contraseñas."
OBSERVING = "en observación"  # seen once: it goes up to the profile when it is repeated (or corrected)
CODEX_NEEDED = (
    "Para aprender de tus chats, actualiza Codex (el programa que usa GPT) a la versión "
    f"{'.'.join(map(str, REVIEW_MIN_VERSION))} o más nueva."
)


class _FactRow(QWidget):
    edit_requested = Signal(str)  # key
    forget_requested = Signal(str)

    def __init__(self, fact: Fact):
        super().__init__()
        self.key = fact.key
        # The text on top and the buttons under it, to the right: beside each other they do not fit with a wide
        # system font at 420 px (the text would be cut, or the card would grow a horizontal scroll).
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        self.label = QLabel(fact.text)
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.PlainText)  # it comes from what the user wrote
        self.correct = QPushButton("Corregir")
        self.forget = QPushButton("Olvidar")
        for button in (self.correct, self.forget):
            button.setObjectName("secondary")
            button.setCursor(Qt.PointingHandCursor)
        self.correct.clicked.connect(lambda: self.edit_requested.emit(self.key))
        self.forget.clicked.connect(lambda: self.forget_requested.emit(self.key))
        col.addWidget(self.label)
        # a fact of the profile that was seen only once: it still has to be repeated (notes never go up)
        self.observing = fact.category in PROFILE_CATEGORIES and not fact.in_profile
        if self.observing:
            tag = QLabel(OBSERVING)
            tag.setObjectName("muted")
            tag.setStyleSheet(f"font-size: {pt(8.5)}pt;")  # smaller than the text; the colour is the muted one
            col.addWidget(tag)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addStretch()
        buttons.addWidget(self.correct)
        buttons.addWidget(self.forget)
        col.addLayout(buttons)


class MemorySection(QFrame):
    """The window connects the signals: it saves the switch and changes the memory (core/memory.py)."""

    enabled_changed = Signal(bool)
    edit_requested = Signal(str, str)  # key, new text
    forget_requested = Signal(str)
    clear_requested = Signal()

    def __init__(self, enabled: bool = True):
        super().__init__()
        self.setObjectName("section")
        self.col = QVBoxLayout(self)
        self.col.setContentsMargins(14, 12, 14, 12)
        self.col.setSpacing(6)
        head = QHBoxLayout()
        pic = AccentIcon("memory")
        heading = QLabel("Lo que el panel sabe de ti")
        heading.setObjectName("sectionTitle")
        heading.setWordWrap(True)  # a long title goes to a second line with a large font, not out of the card
        head.addWidget(pic)
        head.addWidget(heading, 1)
        self.col.addLayout(head)
        self.enabled = QCheckBox("Memoria automática")
        self.enabled.setChecked(enabled)
        self.enabled.toggled.connect(self.enabled_changed.emit)
        self.col.addWidget(self.enabled)
        self._intro = self._muted("")
        self.col.addWidget(self._intro)
        self._codex_needed = self._muted(CODEX_NEEDED)
        self.col.addWidget(self._codex_needed)
        self.set_provider_name("Claude")  # once both are in the card: showing a loose widget would open a window
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        self.col.addLayout(self.rows)
        self.empty = self._muted(EMPTY)  # in the layout from the start; only seen when there is nothing
        self.col.addWidget(self.empty)
        buttons = QHBoxLayout()
        self.clear_button = QPushButton("Borrar todo")
        self.clear_button.setObjectName("danger")
        self.clear_button.setCursor(Qt.PointingHandCursor)
        self.clear_button.clicked.connect(self._clear_clicked)
        buttons.addStretch()
        buttons.addWidget(self.clear_button)
        self.col.addLayout(buttons)
        self._confirming = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(CONFIRM_MS)
        self._timer.timeout.connect(self._cancel_confirm)
        self.fact_rows: dict[str, _FactRow] = {}
        self.texts: dict[str, str] = {}
        self.set_facts([])

    def set_provider_name(self, name: str, codex: bool = False) -> None:
        """Whoever reads the chats is the provider in use: its name, and the data goes to it. With one of Codex
        (GPT) it also says which Codex that takes."""
        self._codex_needed.setVisible(codex)
        self._intro.setText(
            f"Al terminar un chat, {name} lee solo lo que tú escribiste y apunta a qué te dedicas, qué "
            "programas usas y tu rutina. Nunca guarda contraseñas ni claves. Apágala y deja de aprender."
        )

    @staticmethod
    def _muted(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    def set_enabled(self, enabled: bool) -> None:
        blocked = self.enabled.blockSignals(True)  # the window set it: it is not a click
        self.enabled.setChecked(enabled)
        self.enabled.blockSignals(blocked)

    def set_facts(self, facts: list[Fact]) -> None:
        """Everything it remembers, by category."""
        clear_layout(self.rows)
        self.fact_rows, self.texts = {}, {fact.key: fact.text for fact in facts}
        for category in CATEGORIES:
            group = [fact for fact in facts if fact.category == category]
            if not group:
                continue
            title = QLabel(category.capitalize())
            title.setObjectName("muted")
            self.rows.addWidget(title)
            for fact in group:
                row = _FactRow(fact)
                row.edit_requested.connect(self._correct)
                row.forget_requested.connect(self.forget_requested.emit)
                self.fact_rows[fact.key] = row
                self.rows.addWidget(row)
        self.empty.setVisible(not facts)
        self.clear_button.setEnabled(bool(facts))
        self._cancel_confirm()

    def _correct(self, key: str) -> None:
        dialog = MemoryEditDialog(self.texts.get(key, ""), self)
        if dialog.exec() == MemoryEditDialog.Accepted and dialog.text():
            self.edit_requested.emit(key, dialog.text())

    def _clear_clicked(self) -> None:
        if not self._confirming:  # two clicks: it forgets everything
            self._confirming = True
            self.clear_button.setText("¿Seguro? Confirmar")
            self._timer.start()
            return
        self._cancel_confirm()
        self.clear_requested.emit()

    def _cancel_confirm(self) -> None:
        self._timer.stop()
        self._confirming = False
        self.clear_button.setText("Borrar todo")
