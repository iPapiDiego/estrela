"""Card that asks the user to allow or deny a tool call."""

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QVBoxLayout

from claude_panel.core.text import soft_breaks
from claude_panel.theme import fonts, palette
from claude_panel.theme.icons import icon
from claude_panel.theme.palette import CODE_BG, CODE_TEXT, MUTED
from claude_panel.ui.helpers import SoftLabel, copy_text

DETAIL_MAX_HEIGHT = 240  # px: a longer text scrolls inside the card instead of pushing the buttons away


class _Detail(QScrollArea):
    """The text a card asks about, whole, as tall as it needs up to DETAIL_MAX_HEIGHT and then scrolling."""

    def __init__(self, label: QLabel):
        super().__init__()
        self._label = label
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.setStyleSheet(f"QScrollArea {{ background:{CODE_BG}; border-radius:8px; }}")
        self.viewport().setAutoFillBackground(False)
        self.setWidget(label)
        label.setStyleSheet(f"background:transparent; color:{CODE_TEXT}; padding:7px 9px;")

    def _fit(self) -> None:
        width = self.viewport().width()
        if width > 0:
            self.setFixedHeight(min(self._label.heightForWidth(width), DETAIL_MAX_HEIGHT))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit()


class PermissionCard(QFrame):
    """Calls `on_answer(True/False)` once; then the buttons are replaced by the result."""

    def __init__(self, title: str, detail: str, on_answer: Callable[[bool], None]):
        super().__init__()
        self.setObjectName("permission")
        self._on_answer = on_answer
        self.answered = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        lock = QLabel()
        lock.setPixmap(icon("lock", palette.ACCENT, 16).pixmap(16, 16))
        heading = QLabel(title)
        heading.setTextFormat(Qt.PlainText)  # text from Claude: never rich text, it could hide part of it
        heading.setWordWrap(True)
        heading.setFont(fonts.ui(10, QFont.DemiBold))
        head.addWidget(lock, 0, Qt.AlignTop)
        head.addWidget(heading, 1)
        lay.addLayout(head)

        self.detail_label = None
        if detail:
            d = self.detail_label = SoftLabel(soft_breaks(detail))  # long paths wrap instead of widening the chat
            d.setTextFormat(Qt.PlainText)  # `<a title='…'>` would hide part of the command
            d.setWordWrap(True)
            d.setTextInteractionFlags(Qt.TextSelectableByMouse)
            d.setContextMenuPolicy(Qt.CustomContextMenu)  # copy without the invisible break points
            d.customContextMenuRequested.connect(lambda pos: self._menu(d, detail, pos))
            d.setFont(fonts.mono(9))
            lay.addWidget(_Detail(d))  # all of it: the user approves what will really run, write or be sent

        row = QHBoxLayout()
        self.result = QLabel("")
        self.result.setStyleSheet(f"color:{MUTED}; font-size:{fonts.pt(9)}pt;")
        row.addWidget(self.result)
        row.addStretch()
        self.deny = QPushButton("Denegar")
        self.deny.setObjectName("deny")
        self.allow = QPushButton("Permitir")
        self.allow.setObjectName("allow")
        for b in (self.deny, self.allow):
            b.setCursor(Qt.PointingHandCursor)
            row.addWidget(b)
        lay.addLayout(row)
        self.allow.clicked.connect(lambda: self._answer(True))
        self.deny.clicked.connect(lambda: self._answer(False))

    def _menu(self, label: QLabel, detail: str, pos) -> None:
        menu = QMenu(self)
        if label.hasSelectedText():
            menu.addAction(icon("copy"), "Copiar selección", lambda: copy_text(label.selectedText()))
        menu.addAction(icon("copy"), "Copiar todo", lambda: copy_text(detail))
        menu.exec(label.mapToGlobal(pos))

    def _answer(self, allowed: bool) -> None:
        if self.answered:
            return
        self.answered = True
        self.allow.hide()
        self.deny.hide()
        self.result.setText("✓ Permitido" if allowed else "✕ Denegado")
        self._on_answer(allowed)
