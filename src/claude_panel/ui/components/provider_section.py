"""Ajustes > Proveedor: which AI the chat talks to, and the key it needs.

One provider is active at a time. The list picks one to look at (its key, its state); «Usar este proveedor»
makes it the active one. For Claude and OpenAI the user also picks subscription or API key. The section hands the
entered key to the window (`save_requested`) and clears the field when it is saved or the selection changes.
See ui/provider_flow.py for testing and storing the key.
"""

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from claude_panel.core import providers
from claude_panel.theme.icons import provider_icon
from claude_panel.theme.palette import GREEN, MUTED, RED
from claude_panel.ui.components.chatgpt_account import ChatGPTControls
from claude_panel.ui.components.elided_combo import ElidedCombo
from claude_panel.ui.components.flow_layout import FlowLayout
from claude_panel.ui.helpers import AccentIcon

CONFIRM_MS = 4000  # the second click of «Borrar key» must come within this time
ACTIVE_MARK = "  ·  activo"
ACCESS_GROUPS = {
    providers.CLAUDE.id: (providers.CLAUDE.id, providers.CLAUDE_API.id),
    providers.GPT.id: (providers.GPT.id, providers.GPT_API.id),
}
ACCESS_LABELS = ("Suscripción", "API key")


def groups() -> list[providers.Provider]:
    """The subscription represents each pair in the list."""
    grouped_api_ids = {api_id for _, api_id in ACCESS_GROUPS.values()}
    return [provider for provider in providers.PROVIDERS if provider.id not in grouped_api_ids]


class ProviderSection(QFrame):
    activate_requested = Signal(str)  # provider id: make it the active one
    save_requested = Signal(str, str)  # provider id, key typed: test it and, if it works, save it and use it
    delete_key_requested = Signal(str)  # provider id
    selected_changed = Signal(str)  # provider id: the one the section shows now (to look up its key)

    def __init__(self, active: str = providers.DEFAULT_PROVIDER):
        super().__init__()
        self.setObjectName("section")
        self.active = providers.get(active).id
        self.has_key: dict[str, bool] = {}
        self.keychain = True
        self.busy = False
        col = QVBoxLayout(self)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(6)
        head = QHBoxLayout()
        pic = AccentIcon("key")
        heading = QLabel("Proveedor")
        heading.setObjectName("sectionTitle")
        head.addWidget(pic)
        head.addWidget(heading, 1)
        col.addLayout(head)
        col.addWidget(
            self._muted(
                "Con qué IA habla el chat. Solo uno a la vez: al cambiar de proveedor empieza un chat nuevo. "
                "Las keys se guardan en el llavero del sistema, nunca en un archivo."
            )
        )

        self.radios: dict[str, QRadioButton] = {}
        self._access_combos: dict[str, ElidedCombo] = {}
        self._group = QButtonGroup(self)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(2)
        for provider in groups():
            radio = QRadioButton(self._group_name(provider))
            radio.setIcon(provider_icon(provider.id, 16))
            radio.setIconSize(QSize(16, 16))
            radio.setCursor(Qt.PointingHandCursor)
            self._group.addButton(radio)
            self.radios[provider.id] = radio
            if provider.id in ACCESS_GROUPS:
                self._add_access_row(provider.id, radio)
            else:
                row = QHBoxLayout()
                row.addWidget(radio)
                row.addStretch()
                self.rows.addLayout(row)
            radio.toggled.connect(lambda on: on and self._picked())
        self.access = self._access_combos[providers.CLAUDE.id]
        self.openai_access = self._access_combos[providers.GPT.id]
        col.addLayout(self.rows)

        self.info = self._muted("")
        col.addWidget(self.info)
        self.key_field = QLineEdit()
        self.key_field.setEchoMode(QLineEdit.Password)  # the key is never on screen
        self.key_field.setClearButtonEnabled(False)
        self.key_field.returnPressed.connect(self._save_clicked)
        self.key_field.textChanged.connect(lambda _text: self._refresh_buttons())
        col.addWidget(self.key_field)
        self.stored = QLabel("")
        col.addWidget(self.stored)
        self.message = self._muted("")
        self.message.setTextInteractionFlags(Qt.TextSelectableByMouse)  # a command to install may be in it
        self.message.hide()  # an empty label would still take its line and its spacing
        col.addWidget(self.message)
        self.chatgpt = ChatGPTControls()
        col.addWidget(self.chatgpt)

        self.buttons_row = QWidget()  # hidden when no button is shown (the subscription): it would leave a gap
        buttons = FlowLayout(self.buttons_row, spacing=8)  # three buttons do not fit in a line with a large font: wrap
        self.delete = QPushButton("Borrar key")
        self.delete.setObjectName("danger")
        self.save = QPushButton("Guardar y probar")
        self.save.setObjectName("allow")
        self.use = QPushButton("Usar este proveedor")
        self.use.setObjectName("secondary")
        self.recheck = QPushButton("Volver a comprobar")  # after installing what the provider needs (Codex)
        self.recheck.setObjectName("secondary")
        self.recheck.hide()
        self._retry = False
        for button in (self.delete, self.save, self.use, self.recheck):
            button.setCursor(Qt.PointingHandCursor)
        self.delete.clicked.connect(self._delete_clicked)
        self.save.clicked.connect(self._save_clicked)
        self.use.clicked.connect(lambda: self.activate_requested.emit(self.selected()))
        self.recheck.clicked.connect(lambda: self.activate_requested.emit(self.selected()))
        buttons.addWidget(self.delete)
        buttons.addWidget(self.use)
        buttons.addWidget(self.recheck)
        buttons.addWidget(self.save)
        col.addWidget(self.buttons_row)

        self._confirming = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(CONFIRM_MS)
        self._timer.timeout.connect(self._cancel_confirm)
        self.set_active(self.active, announce=False)

    def _add_access_row(self, group_id: str, radio: QRadioButton) -> None:
        combo = ElidedCombo(fit_items=True)
        combo.setObjectName("setting")
        combo.setAccessibleName(f"Modo de acceso de {radio.text()}")
        for label, provider_id in zip(ACCESS_LABELS, ACCESS_GROUPS[group_id], strict=True):
            combo.addItem(label, provider_id)
        combo.setCursor(Qt.PointingHandCursor)
        combo.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        combo.currentIndexChanged.connect(lambda: self._access_changed(group_id))
        self._access_combos[group_id] = combo

        # Keep the choices whole and align a wrapped combo with the radio's text.
        row = QWidget()
        flow = FlowLayout(row, spacing=6, wrap_indent=self._text_indent(radio), center=True)
        flow.addWidget(radio)
        flow.addWidget(combo)
        self.rows.addWidget(row)

    @staticmethod
    def _group_name(provider: providers.Provider) -> str:
        return "OpenAI" if provider.id == providers.GPT.id else provider.name

    @staticmethod
    def _text_indent(radio: QRadioButton) -> int:
        """Where the text of a radio starts (its circle, the gap, the icon and the gap again)."""
        style = radio.style()
        circle = style.pixelMetric(QStyle.PM_ExclusiveIndicatorWidth, None, radio)
        gap = style.pixelMetric(QStyle.PM_RadioButtonLabelSpacing, None, radio)
        return circle + gap + radio.iconSize().width() + gap

    @staticmethod
    def _muted(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("muted")
        label.setWordWrap(True)
        return label

    # ------------------------------------------------------------ what the window tells it
    def selected(self) -> str:
        """The exact id shown, including the access mode for grouped providers."""
        for provider_id, radio in self.radios.items():
            if radio.isChecked():
                combo = self._access_combos.get(provider_id)
                return combo.currentData() if combo is not None else provider_id
        return self.active

    def set_active(self, provider_id: str, announce: bool = True) -> None:
        """Mark the provider that is in use and show it."""
        self.active = providers.get(provider_id).id
        self._show(self.active)
        if announce:
            self.show_message("")

    def set_key_state(self, provider_id: str, has_key: bool) -> None:
        self.has_key[provider_id] = has_key
        self._refresh()

    def set_keychain(self, available: bool) -> None:
        """Without a system keychain no key can be kept: the field is off and says why."""
        self.keychain = available
        self._refresh()

    def set_busy(self, busy: bool) -> None:
        """While a key is tested nothing can be typed, pressed or picked: the result belongs to the provider shown."""
        self.busy = busy
        self.key_field.setEnabled(not busy)
        self.chatgpt.setEnabled(not busy)
        for widget in (*self.radios.values(), *self._access_combos.values()):
            widget.setEnabled(not busy)
        self._refresh_buttons()

    def show_message(self, text: str, ok: bool | None = None, retry: bool = False) -> None:
        """A result under the field: green if it worked, red if not, plain if neutral (ok is None). `retry`: with
        «Volver a comprobar», which asks to use the shown provider again."""
        color = MUTED if ok is None else (GREEN if ok else RED)
        self.message.setStyleSheet(f"color:{color};")
        self.message.setText(text)
        self.message.setVisible(bool(text))
        self._retry = retry
        self._refresh_buttons()

    def clear_key_field(self) -> None:
        self.key_field.clear()

    # ------------------------------------------------------------ inside
    def _show(self, provider_id: str) -> None:
        """Pick the radio and access mode without emitting a selection change."""
        previous = self.selected()
        group_id = next((group for group, ids in ACCESS_GROUPS.items() if provider_id in ids), provider_id)
        radio = self.radios[group_id]
        combo = self._access_combos.get(group_id)
        # Checking one radio also toggles the previously checked radio.
        widgets = (*self.radios.values(), *self._access_combos.values())
        for widget in widgets:
            widget.blockSignals(True)
        radio.setChecked(True)
        if combo is not None:
            combo.setCurrentIndex(combo.findData(provider_id))
        for widget in widgets:
            widget.blockSignals(False)
        if previous != provider_id:
            self.key_field.clear()
            self._cancel_confirm()
        self._refresh()

    def _picked(self) -> None:
        self.show_message("")
        self.key_field.clear()
        self._cancel_confirm()
        self._refresh()
        self.selected_changed.emit(self.selected())

    def _access_changed(self, group_id: str) -> None:
        if self.radios[group_id].isChecked():
            self._picked()

    def _refresh(self) -> None:
        """Names (the active one is marked), the explanation, the key field and the buttons."""
        for provider in groups():
            mark = ACTIVE_MARK if self.active in ACCESS_GROUPS.get(provider.id, (provider.id,)) else ""
            self.radios[provider.id].setText(self._group_name(provider) + mark)
            font = self.radios[provider.id].font()
            font.setBold(bool(mark))
            self.radios[provider.id].setFont(font)
        provider = providers.get(self.selected())
        if provider.uses_key:
            if provider.engine == providers.CODEX_ENGINE:
                self.info.setText(
                    "Usa una key de la API de OpenAI con Codex. Tus mensajes, imágenes y notas de memoria "
                    "van a OpenAI y el consumo se carga al saldo de esa API."
                )
            else:
                self.info.setText(
                    f"Usa tu key de {provider.name}: tus mensajes, capturas y notas de memoria van a ese proveedor, "
                    "y gasta de su saldo." + (f" {provider.key_note}" if provider.key_note else "")
                )
            self.key_field.setPlaceholderText(
                "Para cambiarla, pega la nueva key"
                if self.has_key.get(provider.id)
                else f"Pega aquí tu key de {provider.name}"
            )
        elif provider.chatgpt_login:
            self.info.setText(
                "Usa tu cuenta de ChatGPT con Codex. El inicio de sesión se completa en el navegador "
                "y Estrela lo guarda en el llavero del sistema."
            )
        else:
            self.info.setText("Usa tu suscripción de Claude, con la sesión de Estrela. No hace falta ninguna key.")
        self.chatgpt.setVisible(provider.chatgpt_login and provider.id == self.active)
        self.key_field.setVisible(provider.uses_key)
        self.stored.setVisible(provider.uses_key)
        if provider.uses_key:
            if not self.keychain:
                self.stored.setText("Sin llavero del sistema: no se pueden guardar keys.")
                self.stored.setStyleSheet(f"color:{RED};")
            elif self.has_key.get(provider.id):
                self.stored.setText("Key guardada en el llavero.")
                self.stored.setStyleSheet(f"color:{GREEN};")
            else:
                self.stored.setText("Sin key guardada.")
                self.stored.setStyleSheet(f"color:{MUTED};")
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        provider = providers.get(self.selected())
        uses_key = provider.uses_key
        stored = bool(self.has_key.get(provider.id))
        typing = bool(self.key_field.text().strip())
        self.save.setVisible(uses_key)
        self.save.setEnabled(uses_key and typing and self.keychain and not self.busy)
        self.save.setText("Probando…" if self.busy else "Guardar y probar")
        self.delete.setVisible(uses_key and stored)
        self.delete.setEnabled(not self.busy)
        self.use.setVisible(provider.id != self.active and (not uses_key or stored) and not self._retry)
        self.use.setEnabled(not self.busy)
        self.recheck.setVisible(self._retry)
        self.recheck.setEnabled(not self.busy)
        shown = (self.delete, self.save, self.use, self.recheck)
        self.buttons_row.setVisible(any(not b.isHidden() for b in shown))

    def _save_clicked(self) -> None:
        provider_id = self.selected()
        key = self.key_field.text().strip()
        if not providers.get(provider_id).uses_key or not key or not self.keychain or self.busy:
            return
        self.show_message("")
        self.save_requested.emit(provider_id, key)

    def _delete_clicked(self) -> None:
        if not self._confirming:  # two clicks: a key cannot be recovered from here
            self._confirming = True
            self.delete.setText("¿Seguro? Confirmar")
            self._timer.start()
            return
        self._cancel_confirm()
        self.delete_key_requested.emit(self.selected())

    def _cancel_confirm(self) -> None:
        self._timer.stop()
        self._confirming = False
        self.delete.setText("Borrar key")
