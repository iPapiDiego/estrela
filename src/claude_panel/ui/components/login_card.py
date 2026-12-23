"""Card shown in the chat when Estrela has no Claude login of its own."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from claude_panel import config
from claude_panel.core.text import soft_breaks
from claude_panel.theme import fonts
from claude_panel.ui.helpers import AccentIcon

FIRST_TIME = (
    "Estrela ahora guarda sus chats aparte de Claude Code. Inicia sesión una vez aquí; "
    "tu sesión de Claude Code no cambia."
)


class LoginCard(QFrame):
    login_requested = Signal()

    def __init__(self, detail: str = "", first_time: bool = False):
        super().__init__()
        self.setObjectName("permission")  # same look as the permission card
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        pic = AccentIcon("user")
        title = QLabel("No has iniciado sesión en Claude")
        title.setFont(fonts.ui(10, QFont.DemiBold))
        title.setWordWrap(True)  # at a large system font it does not fit in one line
        head.addWidget(pic, 0, Qt.AlignTop)
        head.addWidget(title, 1)
        lay.addLayout(head)
        if first_time:
            why = QLabel(FIRST_TIME)
            why.setWordWrap(True)
            lay.addWidget(why)
        text = QLabel(soft_breaks(detail or config.LOGIN_HELP))  # an error may carry a long path
        text.setWordWrap(True)
        text.setObjectName("muted")
        lay.addWidget(text)
        self.status = QLabel("")  # on its own line: beside the button neither would fit
        self.status.setObjectName("muted")
        self.status.setWordWrap(True)
        self.status.hide()
        lay.addWidget(self.status)
        row = QHBoxLayout()
        row.addStretch()
        self.button = QPushButton("Iniciar sesión")
        self.button.setObjectName("allow")
        self.button.setCursor(Qt.PointingHandCursor)
        self.button.clicked.connect(self._clicked)
        row.addWidget(self.button)
        lay.addLayout(row)

    def _clicked(self) -> None:
        self.button.setEnabled(False)
        self._say(config.LOGIN_WAITING)
        self.login_requested.emit()

    def reset(self, message: str) -> None:
        self.button.setEnabled(True)
        self._say(message)

    def _say(self, message: str) -> None:
        self.status.setText(soft_breaks(message))
        self.status.setVisible(bool(message))
