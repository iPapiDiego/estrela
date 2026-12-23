"""Settings screen: Claude account and connectors (MCP)."""

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from claude_panel import config
from claude_panel.core import providers, window_size
from claude_panel.core.account import AccountStatus
from claude_panel.core.text import soft_breaks
from claude_panel.system.bundle import APP_NAME
from claude_panel.theme.fonts import pt, ui_family
from claude_panel.theme.palette import ERROR_TEXT, GREEN, MUTED, YELLOW
from claude_panel.ui.components.elided_combo import ElidedCombo
from claude_panel.ui.components.flow_layout import FlowLayout
from claude_panel.ui.components.smooth_scroll import SmoothScroll
from claude_panel.ui.components.wrap_check import WrapCheckBox
from claude_panel.ui.helpers import AccentIcon, SoftLabel

PAUSE_LABELS = ((1, "1 min"), (5, "5 min"), (15, "15 min"), (60, "1 hora"), (0, "Nunca"))

_MCP_STATES = {
    "connected": ("conectado", GREEN),
    "needs-auth": ("falta autorizar", YELLOW),
    "pending": ("conectando", YELLOW),
    "disabled": ("desactivado", MUTED),
}


class SettingsView(QWidget):
    MCP_NOTE_CLAUDE = (
        "Estrela usa los conectores de tu cuenta de claude.ai (Ajustes > Conectores en claude.ai) "
        "y los que agregues en la terminal con «claude mcp add --scope user …». "
        "Los programas de terminal (gh, git, etc.) los usa directamente."
    )
    MCP_NOTE_OTHER = (
        "Los conectores de tu cuenta de claude.ai solo existen con Claude por suscripción: con {name} no se usan. "
        "Sí se usan los que agregues en la terminal con «claude mcp add --scope user …», y los programas de "
        "terminal (gh, git, etc.) directamente."
    )
    MCP_NOTE_CODEX = "Con {name} todavía no se usan conectores MCP."
    NO_MCP = "No hay conectores."
    MCP_IDLE = "Pulsa Actualizar para ver los conectores."
    login_requested = Signal()
    logout_requested = Signal()
    refresh_requested = Signal()
    mcp_refresh_requested = Signal()
    auto_read_only_changed = Signal(bool)
    screen_settings_requested = Signal()  # macOS only
    accessibility_settings_requested = Signal()  # macOS only
    permissions_reset_requested = Signal()  # macOS only
    typing_setup_requested = Signal()  # Linux only
    window_size_changed = Signal(str, str)  # (width key, height mode)
    animate_idle_changed = Signal(bool)
    animation_pause_changed = Signal(int)  # minutes without use before the orbs at rest stop; 0 = never

    def __init__(self):
        super().__init__()
        self._no_mcp = False  # a provider of Codex: there are no connectors to ask about
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)  # content wraps to the width
        self._smooth = SmoothScroll(scroll)
        self._scroll = scroll
        body = QWidget()
        scroll.setWidget(body)
        outer.addWidget(scroll)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(16, 4, 16, 12)
        lay.setSpacing(12)
        title = QLabel("Ajustes")
        title.setStyleSheet(f"font-family:'{ui_family()}'; font-size:{pt(12)}pt; font-weight:600; padding: 4px 6px;")
        lay.addWidget(title)

        section = self._account_section = QFrame()  # only with Claude by subscription (set_account_visible)
        section.setObjectName("section")
        col = QVBoxLayout(section)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(6)
        head = QHBoxLayout()
        pic = AccentIcon("user")
        heading = QLabel("Cuenta de Claude")
        heading.setObjectName("sectionTitle")
        head.addWidget(pic)
        head.addWidget(heading, 1)
        col.addLayout(head)
        self._email = SoftLabel("Comprobando…")
        self._email.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._email.setWordWrap(True)  # a long address wraps (with `soft_breaks`) instead of widening the page
        self._details = QLabel("")
        self._details.setObjectName("muted")
        self._details.setWordWrap(True)
        col.addWidget(self._email)
        col.addWidget(self._details)
        note = QLabel(
            "Este inicio de sesión es solo de Estrela: cerrarlo o cambiarlo aquí no toca el de Claude Code. "
            "La app no guarda contraseñas ni claves."
        )
        note.setObjectName("muted")
        note.setWordWrap(True)
        col.addWidget(note)

        self._status = QLabel("")
        self._status.setObjectName("muted")
        self._status.setWordWrap(True)
        self._status.hide()  # an empty label would still take its line
        col.addWidget(self._status)
        buttons = FlowLayout(spacing=8)  # two buttons do not fit in a line with a wide system font: wrap
        self._logout = QPushButton("Cerrar sesión")
        self._logout.setObjectName("danger")
        self._logout.clicked.connect(self._logout_clicked)
        self._login = QPushButton("Iniciar sesión")
        self._login.setObjectName("allow")
        self._login.clicked.connect(self._login_clicked)
        for b in (self._logout, self._login):
            b.setCursor(Qt.PointingHandCursor)
            buttons.addWidget(b)
        col.addLayout(buttons)
        lay.addWidget(section)
        lay.addWidget(self._build_window())
        lay.addWidget(self._build_permissions())
        lay.addWidget(self._build_screen())
        lay.addWidget(self._build_mcp())
        lay.addStretch()
        self._sections = lay
        self._confirming = False
        self._confirming_reset = False

    def add_section(self, section: QWidget, top: bool = False) -> None:
        """Below the others (the packaged app adds its own); `top`: right under the title, above the account."""
        index = 1 if top else self._sections.count() - 1  # after the title / before the stretch
        self._sections.insertWidget(index, section)

    def set_provider(self, provider: providers.Provider, sees_images: bool = True) -> None:
        """Texts that name who answers (always Estrela) and the provider whose connectors are used.

        The connectors of claude.ai belong to the Claude login, so with a key they are not offered (the user's own
        servers, added in the terminal, still are). A model that does not see images cannot look at the screen, and
        one of Codex has neither the tools of the panel nor connectors yet.
        """
        codex = provider.engine == providers.CODEX_ENGINE
        self._typing_note = self._typing_template.format(name=APP_NAME)
        self._screen_note.setText(self._typing_note)
        self._screen_off.setVisible(codex or not sees_images)
        self._screen_off.setText(
            f"{APP_NAME} con {provider.name} todavía no puede mirar la pantalla ni escribir en otras apps."
            if codex
            else f"{APP_NAME} con este modelo no ve imágenes: no puede mirar la pantalla (sí puede escribir)."
        )
        if codex:
            self._mcp.setText(self.NO_MCP)
        elif self._no_mcp:
            self._mcp.setText(self.MCP_IDLE)
        self._no_mcp = codex
        if codex:
            self._mcp_note.setText(self.MCP_NOTE_CODEX.format(name=provider.name))
        elif provider.claude_login:
            self._mcp_note.setText(self.MCP_NOTE_CLAUDE)
        else:
            self._mcp_note.setText(self.MCP_NOTE_OTHER.format(name=provider.name))

    def set_account_visible(self, visible: bool) -> None:
        """«Cuenta de Claude» is the login of the subscription: it makes no sense with a key of another provider."""
        self._account_section.setVisible(visible)

    def reveal(self, section: QWidget) -> None:
        """Scroll so that section is in sight (once the page has its size)."""
        QTimer.singleShot(0, lambda: self._scroll.ensureWidgetVisible(section))

    def show_status(self, status: AccountStatus) -> None:
        self._confirming = False
        self._logout.setText("Cerrar sesión")
        self._login.setEnabled(True)
        self._logout.setEnabled(True)
        self._status.setText(status.error)
        self._status.setVisible(bool(status.error))
        if status.logged_in:
            self._email.setText(soft_breaks(status.email or "Sesión iniciada"))
            parts = [p for p in (status.organization, f"Plan {status.plan}" if status.plan else "") if p]
            if status.expires_at:
                parts.append(f"sesión válida hasta el {status.expires_at:%d/%m/%Y}")
            self._details.setText(soft_breaks(" · ".join(parts)))
            self._login.setText("Cambiar de cuenta")
            self._logout.show()
        else:
            self._email.setText("Sin sesión")
            self._details.setText("Inicia sesión con tu cuenta de Claude (Pro, Max o Team).")
            self._login.setText("Iniciar sesión")
            self._logout.hide()

    def _build_window(self) -> QFrame:
        section = QFrame()
        section.setObjectName("section")
        col = QVBoxLayout(section)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(6)
        head = QHBoxLayout()
        pic = AccentIcon("window")
        heading = QLabel("Ventana")
        heading.setObjectName("sectionTitle")
        head.addWidget(pic)
        head.addWidget(heading, 1)
        col.addLayout(head)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)  # the combos fill the row on every style
        self.width_combo = ElidedCombo()
        for key, (label, px) in window_size.WIDTHS.items():
            self.width_combo.addItem(f"{label} ({px} px)", key)
        self.height_combo = ElidedCombo()
        for key, label in window_size.HEIGHTS.items():
            self.height_combo.addItem(label, key)
        for combo in (self.width_combo, self.height_combo):
            combo.setObjectName("setting")
            combo.setCursor(Qt.PointingHandCursor)
            combo.currentIndexChanged.connect(self._window_size_changed)
        form.addRow("Ancho", self.width_combo)
        form.addRow("Alto", self.height_combo)
        col.addLayout(form)
        note = QLabel("También puedes estirarla con el mouse desde los bordes.")
        note.setObjectName("muted")
        note.setWordWrap(True)
        col.addWidget(note)
        self.animate_idle = WrapCheckBox("Animar el icono en reposo")
        self.animate_idle.setChecked(True)
        self.animate_idle.toggled.connect(self.animate_idle_changed.emit)
        col.addWidget(self.animate_idle)
        motion = QLabel(
            "Los orbes de la ventana (cabecera, bienvenida y firma de Estrela) giran despacio aunque no pase nada. "
            "Apagado, o con «Reducir movimiento» del sistema, solo se mueven mientras Estrela trabaja. "
            "El icono de la barra de menús (o de la bandeja) nunca se mueve."
        )
        motion.setObjectName("muted")
        motion.setWordWrap(True)
        col.addWidget(motion)
        self.pause_label = QLabel("Pausar animaciones sin uso tras")
        col.addWidget(self.pause_label)
        self.pause_combo = ElidedCombo()
        self.pause_combo.setObjectName("setting")
        self.pause_combo.setCursor(Qt.PointingHandCursor)
        for minutes, label in PAUSE_LABELS:
            self.pause_combo.addItem(label, minutes)
        self.pause_combo.currentIndexChanged.connect(self._pause_changed)
        col.addWidget(self.pause_combo)
        self.pause_note = QLabel(
            "Sin tocar la ventana, los orbes de reposo frenan y se quedan quietos; vuelven al usarla o cuando "
            "Estrela trabaja. Con un turno en curso nunca se pausan."
        )
        self.pause_note.setObjectName("muted")
        self.pause_note.setWordWrap(True)
        col.addWidget(self.pause_note)
        self.animate_idle.toggled.connect(self._update_pause_enabled)
        self._update_pause_enabled(self.animate_idle.isChecked())
        return section

    def set_animation_pause(self, minutes: int) -> None:
        """Show the saved value (without announcing it): one of the list, «Nunca» for 0."""
        self.pause_combo.blockSignals(True)
        self.pause_combo.setCurrentIndex(max(0, self.pause_combo.findData(minutes)))
        self.pause_combo.blockSignals(False)

    def _pause_changed(self) -> None:
        self.animation_pause_changed.emit(self.pause_combo.currentData())

    def _update_pause_enabled(self, animated: bool) -> None:
        """Without the calm motion of the orbs there is nothing to pause."""
        for widget in (self.pause_label, self.pause_combo):
            widget.setEnabled(bool(animated))

    def set_window_size(self, width: str, height: str) -> None:
        for combo, value in ((self.width_combo, width), (self.height_combo, height)):
            combo.blockSignals(True)
            combo.setCurrentIndex(max(0, combo.findData(value)))
            combo.blockSignals(False)

    def _window_size_changed(self) -> None:
        self.window_size_changed.emit(self.width_combo.currentData(), self.height_combo.currentData())

    def _build_permissions(self) -> QFrame:
        section = QFrame()
        section.setObjectName("section")
        col = QVBoxLayout(section)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(6)
        head = QHBoxLayout()
        pic = AccentIcon("lock")
        heading = QLabel("Permisos")
        heading.setObjectName("sectionTitle")
        head.addWidget(pic)
        head.addWidget(heading, 1)
        col.addLayout(head)
        self.auto_read_only = WrapCheckBox("Aprobar solos los comandos de solo lectura")
        self.auto_read_only.setChecked(True)
        self.auto_read_only.toggled.connect(self.auto_read_only_changed.emit)
        col.addWidget(self.auto_read_only)
        note = QLabel(
            f"Por ejemplo {config.READ_ONLY_EXAMPLES}. Lo que cambia algo "
            "(instalar, borrar, escribir archivos, reiniciar servicios) sigue pidiendo permiso. "
            "El modo general se elige con el candado junto a la caja de texto."
        )
        note.setObjectName("muted")
        note.setWordWrap(True)
        col.addWidget(note)
        return section

    def _build_screen(self) -> QFrame:
        """«Ver y actuar»: what the system must allow so that Estrela sees the screen and types in other apps."""
        section = QFrame()
        section.setObjectName("section")
        col = QVBoxLayout(section)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(6)
        head = QHBoxLayout()
        pic = AccentIcon("eye")
        heading = QLabel("Ver y actuar")
        heading.setObjectName("sectionTitle")
        head.addWidget(pic)
        head.addWidget(heading, 1)
        col.addLayout(head)
        if config.PLATFORM == "macos":
            self.screen_status, self.screen_button = self._permission_row(
                col, "Grabación de pantalla:", "Abrir Ajustes", self.screen_settings_requested
            )
            self.accessibility_status, self.accessibility_button = self._permission_row(
                col, "Accesibilidad:", "Abrir Ajustes", self.accessibility_settings_requested
            )
            self.reset_button = QPushButton("Restablecer permisos")
            self.reset_button.setObjectName("secondary")
            self.reset_button.setCursor(Qt.PointingHandCursor)
            self.reset_button.clicked.connect(self._reset_clicked)
            col.addWidget(self.reset_button)
            text = (
                "Sin Grabación de pantalla {name} no ve los títulos de las ventanas ni puede mirar la pantalla; "
                "sin Accesibilidad no puede escribir ni pulsar teclas en otras apps. Después de concederlos, "
                "vuelve a abrir la app. Como no está firmada por Apple, tras actualizarla macOS puede volver a "
                "pedirlos: «Restablecer permisos» los borra y los pide de nuevo."
            )
        else:
            self.typing_status, self.typing_button = self._permission_row(
                col, "Escribir en otras apps:", "Activar", self.typing_setup_requested
            )
            self.typing_button.setObjectName("allow")
            text = (
                "Para escribir y pulsar teclas en otras apps {name} usa ydotool y wl-clipboard. «Activar» los "
                "instala si faltan y deja listo el servicio ydotoold; pide tu contraseña una sola vez."
            )
        self._typing_template = text
        self._typing_note = text.format(name=APP_NAME)
        self._screen_note = QLabel(self._typing_note)
        self._screen_note.setObjectName("muted")
        self._screen_note.setWordWrap(True)
        col.addWidget(self._screen_note)
        self._screen_off = QLabel("")
        self._screen_off.setObjectName("muted")
        self._screen_off.setWordWrap(True)
        self._screen_off.hide()
        col.addWidget(self._screen_off)
        self._desktop_limits = QLabel("")  # Linux: what this desktop cannot do with windows
        self._desktop_limits.setObjectName("muted")
        self._desktop_limits.setWordWrap(True)
        self._desktop_limits.hide()
        col.addWidget(self._desktop_limits)
        return section

    @staticmethod
    def _permission_row(col: QVBoxLayout, label: str, button_text: str, signal) -> tuple[QLabel, QPushButton]:
        row = QHBoxLayout()
        status = QLabel("")
        status.setWordWrap(True)  # «falta permiso» goes to a second line instead of widening the page
        button = QPushButton(button_text)
        button.setObjectName("secondary")
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(signal)
        name = QLabel(label)
        name.setWordWrap(True)  # at a large system font the row wraps instead of widening the page
        text = (
            QVBoxLayout()
        )  # what it is and how it stands, one over the other: with a large font they do not fit in a line
        text.setSpacing(0)
        text.addWidget(name)
        text.addWidget(status)
        row.addLayout(text, 1)
        row.addWidget(button, 0, Qt.AlignVCenter)
        col.addLayout(row)
        return status, button

    @staticmethod
    def _show_state(label: QLabel, ok: bool, yes: str, no: str) -> None:
        label.setText(yes if ok else no)
        label.setStyleSheet(f"color:{GREEN if ok else YELLOW};")

    def show_desktop_limits(self, missing: tuple[str, ...]) -> None:
        self._desktop_limits.setText(soft_breaks("\n".join(missing)))
        self._desktop_limits.setVisible(bool(missing))

    def show_login_unavailable(self, message: str) -> None:
        """The login could not be opened: say why, and the button can be pressed again."""
        self._login.setEnabled(True)
        self._status.setText(soft_breaks(message))
        self._status.show()

    def show_screen_access(self, granted: bool) -> None:
        self._show_state(self.screen_status, granted, "concedido", "falta permiso")

    def show_accessibility(self, granted: bool) -> None:
        self._show_state(self.accessibility_status, granted, "concedido", "falta permiso")

    def show_typing(self, ready: bool, busy: bool = False, error: str = "") -> None:
        """Linux: whether ydotool answers; while the setup runs (busy) the button waits."""
        self._show_state(self.typing_status, ready, "listo", "activando…" if busy else "sin activar")
        self.typing_button.setEnabled(not busy)
        self.typing_button.setText("Reactivar" if ready else "Activar")
        self._screen_note.setText(error or self._typing_note)

    def _reset_clicked(self) -> None:
        if not self._confirming_reset:  # two clicks: it forgets the answers to both permissions
            self._confirming_reset = True
            self.reset_button.setText("¿Seguro? Confirmar")
            QTimer.singleShot(4000, self._cancel_reset_confirm)
            return
        self._cancel_reset_confirm()
        self.permissions_reset_requested.emit()

    def _cancel_reset_confirm(self) -> None:
        if self._confirming_reset:
            self._confirming_reset = False
        self.reset_button.setText("Restablecer permisos")

    def _build_mcp(self) -> QFrame:
        section = QFrame()
        section.setObjectName("section")
        col = QVBoxLayout(section)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(6)
        head = QHBoxLayout()
        pic = AccentIcon("tool")
        heading = QLabel("Conectores (MCP)")
        heading.setObjectName("sectionTitle")
        heading.setWordWrap(True)  # next to the button: with a large font the title goes to a second line, not out
        refresh = QPushButton("Actualizar")
        refresh.setObjectName("secondary")
        refresh.setCursor(Qt.PointingHandCursor)
        refresh.clicked.connect(self.request_mcp)
        head.addWidget(pic)
        head.addWidget(heading, 1)
        head.addWidget(refresh)
        col.addLayout(head)
        self._mcp = QLabel(self.MCP_IDLE)
        self._mcp.setWordWrap(True)
        self._mcp.setTextFormat(Qt.RichText)
        col.addWidget(self._mcp)
        self._mcp_note = QLabel(self.MCP_NOTE_CLAUDE)
        self._mcp_note.setObjectName("muted")
        self._mcp_note.setWordWrap(True)
        col.addWidget(self._mcp_note)
        return section

    def request_mcp(self) -> None:
        self._mcp.setText("Consultando…")
        self.mcp_refresh_requested.emit()

    def show_mcp(self, servers: list[tuple[str, str]] | None) -> None:
        if self._no_mcp:  # CodexBridge answers None: there is nothing that failed
            self._mcp.setText(self.NO_MCP)
            return
        if servers is None:
            self._mcp.setText("No pude consultar los conectores (¿la sesión está conectada?).")
            return
        if not servers:
            self._mcp.setText(self.NO_MCP)
            return
        rows = []
        for name, status in sorted(servers, key=lambda s: (s[1] != "connected", s[0].lower())):
            text, color = _MCP_STATES.get(status, ("error", ERROR_TEXT))
            rows.append(f'{name.removeprefix("claude.ai ")} <span style="color:{color}">· {text}</span>')
        self._mcp.setText("<br>".join(rows))

    def _login_clicked(self) -> None:
        self._login.setEnabled(False)
        self._status.setText(config.LOGIN_WAITING)
        self._status.show()
        self.login_requested.emit()

    def _logout_clicked(self) -> None:
        if not self._confirming:  # two clicks: avoid logging out by accident
            self._confirming = True
            self._logout.setText("¿Seguro? Confirmar")
            QTimer.singleShot(4000, self._cancel_confirm)
            return
        self._logout.setEnabled(False)
        self._status.setText("Cerrando sesión…")
        self._status.show()
        self.logout_requested.emit()

    def _cancel_confirm(self) -> None:
        if self._confirming:
            self._confirming = False
            self._logout.setText("Cerrar sesión")
