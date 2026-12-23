"""Main window: frameless card that wires the bridge to the views.

It owns no business logic: it reacts to ClaudeBridge signals and to the
components' signals, and decides what to show.
"""

import os
import time
from datetime import date
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QCursor,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QImage,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from claude_panel import config
from claude_panel.core import (
    about,
    chat_providers,
    claude_home,
    history,
    last_session,
    model_catalog,
    prefs,
    providers,
    skills,
    updates,
    window_size,
)
from claude_panel.core.account import AccountStatus
from claude_panel.core.memory import MemoryStore
from claude_panel.core.usage import Tokens
from claude_panel.system import (
    active_window,
    bundle,
    codex_auth,
    desktop,
    desktop_actions,
    kwin_watch,  # noqa: F401 - the KDE backend uses it; the tests of KDE patch it here
    login_item,
    macos,
    window_backend,
)
from claude_panel.system.capture import RegionCapture
from claude_panel.system.claude_auth import ClaudeAuth
from claude_panel.system.notify import notify
from claude_panel.system.window_dbus import WindowDBus
from claude_panel.theme import palette
from claude_panel.theme.palette import ERROR_TEXT, GREEN, MUTED, RED, SHADOW, YELLOW
from claude_panel.ui import help_actions
from claude_panel.ui.capture_cover import CaptureCover
from claude_panel.ui.components import card_shadow
from claude_panel.ui.components.about_section import AboutSection
from claude_panel.ui.components.activity import ActivityIndicator, QueueBar, elapsed_text
from claude_panel.ui.components.app_section import AppSection
from claude_panel.ui.components.bypass_dialog import BypassDialog
from claude_panel.ui.components.chatgpt_account import ChatGPTControls
from claude_panel.ui.components.composer import Composer
from claude_panel.ui.components.edge_stretch import EdgeStretch
from claude_panel.ui.components.fly_away import FlyAway, anchor_point
from claude_panel.ui.components.header import Header
from claude_panel.ui.components.idle_pause import IdlePause
from claude_panel.ui.components.login_card import LoginCard
from claude_panel.ui.components.login_section import LoginSection
from claude_panel.ui.components.memory_section import MemorySection
from claude_panel.ui.components.permission_card import PermissionCard
from claude_panel.ui.components.provider_section import ProviderSection
from claude_panel.ui.components.skills_section import SkillsSection
from claude_panel.ui.components.tray import Tray
from claude_panel.ui.components.usage import UsageStrip
from claude_panel.ui.helpers import no_window_drag
from claude_panel.ui.provider_flow import ProviderFlow
from claude_panel.ui.views.chat_view import ChatView
from claude_panel.ui.views.history_view import HistoryView
from claude_panel.ui.views.settings_view import SettingsView

CHAT_PAGE, HISTORY_PAGE, SETTINGS_PAGE = 0, 1, 2
IDLE_SUSPEND_MS = 5 * 60 * 1000  # stop the claude CLI after 5 min without use
SHOW_ELAPSED_AFTER_S = 5  # long steps show "trabajando · 42 s" so the app does not look frozen
SAVE_DELAY_MS = 800  # save a drag or a stretch once it ends, not every pixel
MEMORY_IDLE_MS = 10 * 60 * 1000  # 10 min without use: the chat is over for the memory (it is reviewed)
CHECKING_KEY = "Comprobando la key… prueba otra vez en un momento."
PENDING_REVIEW_MS = 5000  # chats left pending when the app closed are reviewed once the start is over
FIRST_PAINT_MS = 150  # let the window paint before restoring the last chat
NOTICE_CHECK_MS = 2000  # macOS: by then a notification it is going to show is on screen
JUST_ACTIVATED_S = 0.4  # macOS: an activation this recent came from opening the app, not from the user's focus
CLICK_TAKES_FOCUS_S = 0.4  # macOS: a focus lost this recently was taken by the click on the menu bar icon
FIRST_CHECK_MS = 5000  # packaged app: look for a new version once the start is over
NOTICE_DELAY_MS = 1500  # packaged app: say it was updated once the menu bar icon is there
MOVE_TITLE = "Mueve Estrela a Aplicaciones"


_RESIZE_CURSORS = {
    Qt.LeftEdge: Qt.SizeHorCursor,
    Qt.RightEdge: Qt.SizeHorCursor,
    Qt.TopEdge: Qt.SizeVerCursor,
    Qt.BottomEdge: Qt.SizeVerCursor,
    Qt.LeftEdge | Qt.TopEdge: Qt.SizeFDiagCursor,
    Qt.RightEdge | Qt.BottomEdge: Qt.SizeFDiagCursor,
    Qt.RightEdge | Qt.TopEdge: Qt.SizeBDiagCursor,
    Qt.LeftEdge | Qt.BottomEdge: Qt.SizeBDiagCursor,
}


class MainWindow(QWidget):
    _typing_setup = None  # Linux: the pkexec process that sets ydotool up while it runs
    _codex_event = Signal(object, int, object, object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(about.APP_NAME)
        self.setWindowIcon(QIcon(str(config.APP_ICON)))
        self.setWindowFlag(Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        if config.PLATFORM == "macos":  # on Linux the KWin rule keeps it above
            self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.setMouseTracking(True)
        self.setMinimumSize(window_size.MIN_WIDTH + 2 * SHADOW, window_size.SMALLEST_HEIGHT + 2 * SHADOW)
        self.prefs = prefs.load()
        # After a while without use the orbs at rest stop (ui/components/idle_pause.py); one timer for the whole window
        self.idle_pause = IdlePause(self, self._pause_orbs, lambda: self.composer.busy)
        # The app picks its size (Ajustes > Ventana). It is docked top-right by scripts/toggle.sh
        # (KWin) on Linux and by `_place` on macOS.
        self._width_key = self.prefs.get("window_width", window_size.DEFAULT_WIDTH)
        self._height_mode = self.prefs.get("window_height", window_size.DEFAULT_HEIGHT)
        self._fixed_height = int(self.prefs.get("window_fixed_height", window_size.MIN_HEIGHT))
        self._custom_width = self.prefs.get("window_custom_width")  # None = use the preset
        self._requested_size = (0, 0)
        self._placed: tuple[int, int] | None = None  # macOS: where the app itself put the window
        self._docked = False  # macOS: that is the default top-right, not a spot the user chose
        self._save_pos_timer = QTimer(self)
        self._save_pos_timer.setSingleShot(True)
        self._save_pos_timer.setInterval(SAVE_DELAY_MS)
        self._save_pos_timer.timeout.connect(self._remember_position)
        self.capture_cover = CaptureCover(self, self._saved_position)  # out of the way of the captures Claude takes
        self._closed = False  # the CLI was already stopped
        self._claude_started = False  # no CLI until the window is first shown (see showEvent)
        self._resizing: tuple | None = None  # macOS: (edges, geometry, pointer) while stretching
        self._by_hand = False  # the user pressed an edge: the sizes that follow are theirs, not KWin's
        self.stretcher = EdgeStretch(self, self._stretch)  # macOS: one new size per frame while stretching
        self._hand_sizing = False  # sizes are coming from their hand: the app does not choose one meanwhile
        self._fit_owed = False  # ...and it has to once they are done (`_hand_done`)
        self._activated_at = float("-inf")  # when the window last got the focus
        self._lost_focus_at = float("-inf")  # and when it last lost it
        self._hidden_by_us = False  # Linux: we minimized it (on Wayland `isMinimized()` does not say so)
        self.tray: Tray | None = None  # menu bar icon (macOS)
        self._unseen: tuple[str, str] | None = None  # notification posted, not yet known to be on screen
        self.move_notice: QMessageBox | None = None  # packaged app run from the .dmg
        self.update_flow = None  # app_updates.UpdateFlow of the packaged app, well placed (imported only there)
        self._app_section: AppSection | None = None
        self._login_section: LoginSection | None = None  # where there is no packaged app: Linux, macOS from the repo
        # One provider at a time (core/providers.py). The window never holds its key: the CLI asks the keychain for
        # it through the key helper. It only knows, from a thread, whether the key is there (`_key_state`).
        # with the last list of models seen: before the preferences are read, so a model only listed there is kept
        self._provider = model_catalog.load(providers.get(self.prefs.get("provider")))
        self._key_state: bool | None = None  # None: not asked yet (the keychain answers from a thread)
        self._known_keys: dict[str, bool] = {}  # provider id -> its key is in the keychain (as last answered)
        self._key_problem = ""  # why the keychain could not be read
        choice = providers.choice_from_prefs(self._provider, self.prefs)
        model, effort = choice.model, choice.effort
        mode = prefs.startup_mode(self.prefs)
        if mode == "auto" and not self._provider.auto_mode:
            mode = config.DEFAULT_PERMISSION_MODE  # its classifier only works with Claude
        self._mode = mode
        self._bypass_remembered = mode == config.BYPASS_MODE  # said in the chat when it first shows
        self._last_limits_event = 0.0
        self._queue: list[tuple[str, list]] = []  # (text, prepared images) written while busy
        self._chatgpt_pending: list[tuple[str, list]] = []  # kept until the subscription turn finishes
        self._chatgpt_pending_shown = False
        self._chatgpt_card: ChatGPTControls | None = None
        self._chatgpt_browser_generation: int | None = None
        self._codex_event.connect(self._deliver_codex_event, Qt.QueuedConnection)
        self.account: AccountStatus | None = None  # None = not checked yet
        self._login_card: LoginCard | None = None
        self._reconnect_after_check = False

        self._model, self._effort = model, effort
        self._retired_said: set[tuple[str, str]] = set()  # (provider, model) whose «ya no ofrece» is already said
        self.memory = MemoryStore()  # what the panel learned about the user (core/memory.py)
        self.memory.enabled = self._memory_on()  # every review asks it, whatever bridge runs it
        self._learned: list[str] = []  # «Aprendí…» notes waiting for the answer in progress to end
        self._bridge = None  # created right after the window shows (see _ensure_bridge)
        self._retired: list = []  # bridges of the other engine that are still stopping: kept until they end
        self._resume_id: str | None = None  # chat the bridge resumes when it is created
        self._modified: dict[str, object] = {}  # chat id -> when it was last used (the history list gave it)
        chat_providers.start()  # the day the providers began: older chats without a record were Claude's

        self._build(model, effort)
        no_window_drag(self)  # move only from the header (header.py), resize from the edges
        self.fly_away = FlyAway(self, self._card)  # closing on macOS: the window flies to its icon
        if config.PLATFORM == "macos":  # AppKit keeps the outline of the whole window in its shadow
            self.fly_away.flying.connect(lambda flying: macos.set_window_shadow(int(self.winId()), not flying))
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(30)  # many messages at once: resize only once
        self._fit_timer.timeout.connect(self._fit_size)
        self._save_size_timer = QTimer(self)
        self._save_size_timer.setSingleShot(True)
        self._save_size_timer.setInterval(SAVE_DELAY_MS)
        self._save_size_timer.timeout.connect(self._save_manual_size)
        self.chat.verticalScrollBar().rangeChanged.connect(self._fit_timer.start)
        self.pages.currentChanged.connect(self._fit_timer.start)
        self.settings.set_window_size(self._width_key, self._height_mode)
        self.settings.window_size_changed.connect(self._set_window_size)
        self._fit_size()
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(IDLE_SUSPEND_MS)
        self._idle.timeout.connect(self._on_idle)
        self._memory_idle = QTimer(self)
        self._memory_idle.setSingleShot(True)
        self._memory_idle.setInterval(MEMORY_IDLE_MS)
        self._memory_idle.timeout.connect(self._on_memory_idle)
        self.capture = RegionCapture(self)
        self.capture.done.connect(self._capture_done)
        if config.PLATFORM == "linux":  # KWin tells us where the user left the window
            self.window_dbus = WindowDBus(self)
            self.window_dbus.position_changed.connect(self._save_position)
            self.window_dbus.command_requested.connect(self._run_command)
        self.auth = ClaudeAuth(self)
        self.auth.status_ready.connect(self._on_account)
        self.auth.login_finished.connect(self._after_login)
        self.auth.login_unavailable.connect(self._login_unavailable)
        self.auth.logout_finished.connect(self.auth.check)
        activate = macos.activate_app if config.PLATFORM == "macos" else lambda: None
        self.help = help_actions.Help(self, self.auth, QDesktopServices.openUrl, activate)
        if Tray.available():  # macOS menu bar, Plasma system tray
            self._build_menu_bar()
        if config.PLATFORM == "macos" and config.APP_BUNDLE:
            self._build_app_section()
        else:
            self._build_login_section()
        self._build_provider_section()
        self._build_memory_section()
        self._build_skills_section()
        self._provider_texts()  # the sections are built after the composer: their texts name the provider
        self._build_about_section()

        self._show_usage_for_provider()
        self._status_text, self._status_color, self._status_since = "", MUTED, time.monotonic()
        self._clock = QTimer(self)  # the «42 s» of a long step: only while something is being answered
        self._clock.setInterval(1000)
        self._clock.timeout.connect(self._tick_status)
        self.set_status("conectando", YELLOW)
        self._show_welcome()
        self.composer.focus()
        self._idle.start()

    # ------------------------------------------------------------ layout
    def _build(self, model: str, effort: str) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        card = self._card = QFrame()
        card.setObjectName("card")
        outer.addWidget(card)  # its shadow is painted by `paintEvent` from a picture made once per size
        card.installEventFilter(self)  # drop the resize cursor when the pointer enters the card
        root = QVBoxLayout(card)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)

        self.header = Header()
        # Only a real True: with the eye on, Claude looks at the screen without asking.
        self.header.companion.setChecked(self.prefs.get("companion") is True)
        self.header.companion_toggled.connect(self._set_companion)
        self.header.history_toggled.connect(self.toggle_history)
        self.header.settings_toggled.connect(self.toggle_settings)
        self.header.new_chat.connect(self.new_chat)
        self.header.close_requested.connect(self.dismiss)
        self.usage = UsageStrip()
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{palette.SEPARATOR};")

        self.pages = QStackedWidget()
        self.chat = ChatView()
        self.chat.sized_by_hand = self._sized_by_hand
        self.history = HistoryView()
        self.history.session_chosen.connect(self.open_session)
        self.settings = SettingsView()
        self.settings.login_requested.connect(self.auth_login)
        self.settings.logout_requested.connect(self.auth_logout)
        self.settings.mcp_refresh_requested.connect(lambda: self.bridge.request_mcp_status())
        self.settings.auto_read_only.setChecked(self.prefs.get("auto_read_only", True))
        self.settings.auto_read_only_changed.connect(self._set_auto_read_only)
        self.settings.animate_idle.setChecked(self.prefs.get("animate_idle", True) is not False)
        self.settings.animate_idle_changed.connect(self._set_animate_idle)
        self.settings.set_animation_pause(prefs.animation_pause_min(self.prefs))
        self.settings.animation_pause_changed.connect(self._set_animation_pause)
        self._apply_motion()
        self.settings.screen_settings_requested.connect(self._open_screen_settings)
        if config.PLATFORM == "macos":
            self.settings.accessibility_settings_requested.connect(self._open_accessibility_settings)
            self.settings.permissions_reset_requested.connect(self._reset_permissions)
        else:
            self.settings.typing_setup_requested.connect(self._enable_typing)
        self.pages.addWidget(self.chat)
        self.pages.addWidget(self.history)
        self.pages.addWidget(self.settings)
        self.pages.currentChanged.connect(lambda _index: self.chat.end_stretch())

        self.activity = ActivityIndicator()
        self.queued = QueueBar()
        self.queued.cancel_requested.connect(self._cancel_queue)
        self.composer = Composer(model, effort, self._mode, self._provider)
        self.composer.missing = self._missing_model(self._provider)
        self.composer.submitted.connect(self.send)
        self.composer.stop_requested.connect(self.stop)
        self.composer.capture_requested.connect(self.start_capture)
        self.composer.model_changed.connect(self.change_model)
        self.composer.models_refreshed.connect(self._on_models_refreshed)
        self.composer.model_retired.connect(self._on_model_retired)
        self.composer.model_recovered.connect(self._on_model_recovered)
        self.composer.vision_changed.connect(self._on_vision_changed)
        self.composer.image_blocked.connect(self.show_error)
        self._on_vision_changed(*self.composer.vision_state())
        self.composer.effort_changed.connect(self.change_effort)
        self.composer.mode_changed.connect(self.change_mode)

        for w in (self.header, self.usage, line):
            root.addWidget(w)
        root.addWidget(self.pages, 1)
        root.addWidget(self.activity)
        root.addWidget(self.queued)
        root.addWidget(self.composer)

    # ------------------------------------------------------------ menu bar (macOS) or system tray (Linux)
    def _build_menu_bar(self) -> None:
        """With the icon, the app stays running when the window is closed."""
        mac = config.PLATFORM == "macos"
        click, popup = (macos.secondary_click, macos.popup_menu) if mac else (lambda: False, None)
        self.tray = Tray(config.APP_ICON, click, popup, bool(config.APP_BUNDLE), self, login=True)
        self.tray.toggle_requested.connect(self.toggle_window)
        self.tray.open_requested.connect(self.show_window)
        self.tray.new_chat_requested.connect(self._new_chat_from_menu)
        self.tray.settings_requested.connect(self.show_settings)
        self.tray.check_updates_requested.connect(self._check_updates_from_menu)
        self.tray.start_at_login_toggled.connect(self._set_start_at_login)
        self._connect_help(
            self.tray.about_requested,
            self.tray.release_notes_requested,
            self.tray.report_requested,
            self.tray.logs_requested,
        )
        self.tray.quit_requested.connect(self.quit_app)
        self.tray.message_clicked.connect(self._notification_clicked)
        self._apply_motion()
        if not mac:
            self.header.set_close_hint("Ocultar (sigue en la bandeja del sistema)")
            return
        self.header.set_close_hint("Ocultar (sigue en la barra de menús)")
        QShortcut(QKeySequence(QKeySequence.Close), self, self.dismiss)  # Cmd+W
        QShortcut(QKeySequence(QKeySequence.Quit), self, self.quit_app)  # Cmd+Q

    # ------------------------------------------------------------ provider (core/providers.py)
    def _build_provider_section(self) -> None:
        """Ajustes > Proveedor, above everything: which AI the chat talks to and its key."""
        section = self.provider_section = ProviderSection(self._provider.id)
        self.provider_flow = ProviderFlow(section, self._switch_provider, parent=self)
        self.provider_flow.key_known.connect(self._on_key_known)
        section.chatgpt.requested.connect(self._chatgpt_action)
        self.settings.add_section(section, top=True)
        self.settings.set_account_visible(self._provider.claude_login)

    def _on_key_known(self, provider_id: str, has_key, problem: str) -> None:
        """The answer of the keychain (asked in a thread) about the key of a provider."""
        if has_key is not None:
            self._known_keys[provider_id] = has_key
        if provider_id == self._provider.id:
            self._key_state = has_key if self._provider.uses_key else True
            self._key_problem = problem

    def _credential_problem(self) -> str:
        """Why the active provider cannot be used now (nothing to send with); empty if it can.

        While the keychain (asked in a thread) has not answered, nothing is sent: `send` keeps the draft and says so.
        The bridge looks for the key itself too, so nothing reaches a provider without one.
        """
        if self._provider.chatgpt_login:
            bridge = self.bridge
            status = bridge.chatgpt_status
            if status.phase == "suspended":
                bridge.chatgpt_action("check")
            return "" if status.signed_in else status.message or codex_auth.SIGN_IN
        if not self._provider.uses_key:
            if self._provider.claude_login and self.account is not None and not self.account.logged_in:
                return "Primero inicia sesión en Claude."
            return ""
        if self._key_state is False or self._key_problem:
            return self._key_problem or providers.missing_key_message(self._provider)
        if self._key_state is None:
            return CHECKING_KEY
        return ""

    def _switch_provider(self, provider_id: str) -> None:
        """Use another provider: the CLI of the previous one stops and a NEW chat starts with the new one.

        Claude and GPT run on different engines, each with its own bridge: changing between them lets the current one
        go and makes the other. Nothing is logged out of Claude and no key is deleted (the bridge never calls
        `claude auth logout`).
        """
        provider = model_catalog.load(providers.get(provider_id))
        previous_engine = self._provider.engine
        other_engine = provider.engine != previous_engine
        previous_chat = self._current_chat_id()
        self._review_memory(previous_chat)  # with the provider that held that chat
        known = self._known_keys.get(provider.id)  # what the keychain said before (it is asked again anyway)
        self._provider, self._key_state, self._key_problem = provider, (known if provider.uses_key else True), ""
        self._save_pref("provider", provider.id)
        choice = providers.choice_from_prefs(provider, self.prefs)
        self._model, self._effort = choice.model, choice.effort
        preferred = providers.preferred_model(provider, self.prefs)
        self.composer.set_provider(provider, choice.model, choice.effort, preferred)
        self._provider_texts()
        self._show_usage_for_provider()
        if self._mode == "auto" and not provider.auto_mode:
            self._mode = config.DEFAULT_PERMISSION_MODE
            self.composer.set_mode(self._mode)
        self.provider_section.set_active(provider.id, announce=False)  # keep «La key funciona…» / «Key borrada…»
        self.provider_section.chatgpt.show_status(codex_auth.ChatGPTStatus())
        self.settings.set_account_visible(provider.claude_login)
        self._resume_id = None
        if other_engine and self._bridge is not None:
            self._retire_bridge(codex=previous_engine == providers.CODEX_ENGINE)
        self._reset_chat(keep_page=self.header.settings.isChecked())  # from Ajustes: stay in Ajustes
        if self._bridge is None:
            self._ensure_bridge()  # it is born with the new provider
        else:
            self._bridge.set_provider(provider.id, choice.model, choice.effort)
        if provider.uses_key:
            self.provider_flow.refresh(provider.id)  # in a thread: is its key in the keychain?
        self._show_welcome()
        self.chat.add_note(f"Proveedor: {provider.name} · chat nuevo", "check")
        self._say_missing_model()
        if provider.claude_login:
            self.auth.check()  # the login card shows if the subscription has no session

    def _check_account(self) -> None:
        if self._provider.claude_login:  # the login of Claude Code: only its subscription uses it
            self.auth.check()
        elif self._provider.chatgpt_login and self._bridge is not None and self._bridge.suspended:
            self._bridge.wake()

    # ------------------------------------------------------------ about and help
    def _build_memory_section(self) -> None:
        """Ajustes > «Lo que el panel sabe de ti»: the switch and what was learned (core/memory.py)."""
        section = self.memory_section = MemorySection(self._memory_on())
        section.enabled_changed.connect(self._set_memory_enabled)
        section.edit_requested.connect(self._edit_memory)
        section.forget_requested.connect(self._forget_memory)
        section.clear_requested.connect(self._clear_memory)
        self.settings.add_section(section)
        self._refresh_memory()

    def _refresh_memory(self) -> None:
        self.memory_section.set_facts(list(self.memory.facts))

    def _edit_memory(self, key: str, text: str) -> None:
        self.memory.edit(key, text)
        self._refresh_memory()

    def _forget_memory(self, key: str) -> None:
        self.memory.forget(key)
        self._refresh_memory()

    def _clear_memory(self) -> None:
        self.memory.clear()
        self._refresh_memory()

    def _build_skills_section(self) -> None:
        """Ajustes > Skills: the built-in ones and the user's own (core/skills.py), before «Acerca de»."""
        section = self.skills_section = SkillsSection(config.PLATFORM)
        section.skill_toggled.connect(self._set_skill_enabled)
        section.import_requested.connect(self._import_skill)
        section.delete_requested.connect(self._delete_skill)
        self.settings.add_section(section)
        self._refresh_skills()

    def _refresh_skills(self) -> None:
        built_in = [s for s in skills.list_skills(config.PLATFORM) if s.builtin]
        self.skills_section.set_skills(built_in + skills.list_user_skills(), set(self.prefs.get("skills_disabled", [])))

    def _apply_skills_to_bridge(self) -> None:
        """The session links are rebuilt now; Claude picks the skills up from the next chat."""
        if self._bridge is not None:
            self._bridge.skills_disabled = list(self.prefs.get("skills_disabled", []))
            self._bridge.relink_skills()

    def _set_skill_enabled(self, name: str, enabled: bool) -> None:
        disabled = [n for n in self.prefs.get("skills_disabled", []) if n != name]
        if not enabled:
            disabled.append(name)
        self._save_pref("skills_disabled", disabled)
        self._apply_skills_to_bridge()

    def _import_skill(self, folder: str) -> None:
        try:
            skill = skills.import_skill(Path(folder))
        except (skills.SkillError, OSError) as error:
            self.skills_section.show_message(f"No pude agregarla: {error}")
            return
        self.skills_section.show_message(f"«{skill.name}» agregada. La verá {about.APP_NAME} desde el próximo chat.")
        self._refresh_skills()
        self._apply_skills_to_bridge()

    def _delete_skill(self, name: str) -> None:
        skills.delete_skill(name)
        if name in self.prefs.get("skills_disabled", []):
            self._save_pref("skills_disabled", [n for n in self.prefs["skills_disabled"] if n != name])
        self.skills_section.show_message(f"«{name}» borrada.")
        self._refresh_skills()
        self._apply_skills_to_bridge()

    def _build_about_section(self) -> None:
        section = AboutSection(config.VERSION, packaged=config.APP_BUNDLE is not None)
        self.settings.add_section(section)
        self._connect_help(
            section.about_requested,
            section.release_notes_requested,
            section.report_requested,
            section.logs_requested,
        )

    def _connect_help(self, about, release_notes, report, logs) -> None:
        about.connect(lambda: self.help.show_about())
        release_notes.connect(lambda: self.help.release_notes())
        report.connect(lambda: self.help.report())
        logs.connect(lambda: self.help.open_logs())

    def show_settings(self) -> None:
        self.show_window()
        self.header.settings.setEnabled(True)  # also while Claude works: the same button leads back
        self.header.settings.setChecked(True)

    def _check_updates_from_menu(self) -> None:
        self.show_settings()
        if self.update_flow:  # not from the .dmg: the section says why
            self.update_flow.check_now()
        if self._app_section:
            self.settings.reveal(self._app_section)

    # ------------------------------------------------------------ the packaged app (macOS)
    def _build_app_section(self) -> None:
        """What the install script did by hand: start at login, and updates."""
        section = self._app_section = AppSection(config.VERSION)
        self.settings.add_section(section)
        if bundle.is_misplaced(config.APP_BUNDLE):
            section.disable(f"{MOVE_TITLE} para recibir actualizaciones.")
            if self.tray:
                self.tray.disable_app_options()
            return
        self._show_login_state(login_item.is_enabled())  # what is on disk, not what a preference remembers
        section.login_toggled.connect(self._set_start_at_login)
        from claude_panel.system.updater import Updater  # only the packaged app updates itself
        from claude_panel.ui import app_updates  # only the packaged app: not imported on Linux or from the repo

        source = updates.source(os.environ)
        self.update_flow = app_updates.UpdateFlow(
            Updater(config.VERSION, source, config.CACHE_DIR, config.APP_BUNDLE),
            section,
            self.header,
            current=config.VERSION,
            prefs=self.prefs,
            save_pref=self._save_pref,
            is_busy=lambda: self.composer.busy,
            quit_app=self.quit_app,  # aboutToQuit runs shutdown(), which stops the CLI
            is_writable=lambda: bundle.is_writable(config.APP_BUNDLE),
            open_url=lambda url: QDesktopServices.openUrl(QUrl(url)),
            can_restart_hidden=self._can_restart_hidden,
            parent=self,
        )
        QTimer.singleShot(FIRST_CHECK_MS, self.update_flow.check_if_due)
        if self.prefs.get("updated_from"):
            QTimer.singleShot(NOTICE_DELAY_MS, self._announce_update)

    def _can_restart_hidden(self) -> bool:
        """Nobody would notice, and nothing would be lost: out of sight, Claude idle, no draft."""
        about = self.help.dialog
        shown = self.isVisible() or (about is not None and about.isVisible())
        return not (shown or self.composer.busy or self.composer.has_draft())

    def _announce_update(self) -> None:
        before = self.prefs.get("updated_from")
        self._save_pref("updated_from", None)
        if before and updates.is_newer(config.VERSION, before):  # not if it had to go back
            self._post_notification("Estrela", f"Estrela se actualizó a {config.VERSION}")

    def _build_login_section(self) -> None:
        """Ajustes > Inicio: the box «Abrir al iniciar sesión» of Linux and of macOS run from the repo."""
        section = self._login_section = LoginSection()
        self.settings.add_section(section)
        reason = login_item.unavailable_reason(self._login_app())
        if reason:
            section.disable(reason)
            if self.tray:
                self.tray.disable_login(reason)
            return
        self._show_login_state(login_item.is_enabled())
        section.login_toggled.connect(self._set_start_at_login)

    def _login_app(self) -> Path | None:
        """The .app a LaunchAgent opens (macOS: the packaged one, or the one the install script made); None on Linux."""
        if config.PLATFORM != "macos":
            return None
        return login_item.find_app(packaged=config.APP_BUNDLE)

    def _show_login_state(self, enabled: bool) -> None:
        """Every box shows the same thing: the box of Ajustes and the item of the menu."""
        for section in (self._app_section, self._login_section):
            if section:
                section.set_start_at_login(enabled)
        if self.tray:
            self.tray.set_start_at_login(enabled)

    def _set_start_at_login(self, enabled: bool) -> None:
        """From Ajustes or the menu: write or remove the login item. If it fails, the boxes show how it really is."""
        try:
            login_item.set_enabled(enabled, self._login_app())
        except OSError as error:
            self._show_login_state(login_item.is_enabled())
            self.show_error(f"No pude cambiar el arranque al iniciar sesión: {error}")
            return
        self._save_pref("start_at_login", enabled)  # the intent: the packaged app does not turn it on again
        self._show_login_state(login_item.is_enabled())

    def show_move_notice(self) -> None:
        self.move_notice = QMessageBox(QMessageBox.Information, "Estrela", MOVE_TITLE, QMessageBox.Ok, self)
        self.move_notice.setInformativeText(
            "Arrástrala a la carpeta Aplicaciones y ábrela desde allí. Mientras tanto no se actualiza "
            "ni se abre al iniciar sesión."
        )
        self.move_notice.open()

    def show_window(self) -> None:
        self.fly_away.cancel()  # it was leaving: it stays
        was_hidden = not self.isVisible()
        if was_hidden and config.PLATFORM == "macos":
            self._place()
        self._hidden_by_us = False
        if config.PLATFORM == "macos":
            self.showNormal()
        else:  # what it takes to show and focus a window is the desktop's business (system/window_backend.py)
            desk = window_backend.backend()
            desk.show_own(self)
            if was_hidden:  # one already on screen stays where the user has it
                desk.place_own(self, self._saved_position())
        self._bring_to_front()
        self.composer.focus()

    def _bring_to_front(self) -> None:
        self.raise_()
        self.activateWindow()
        if config.PLATFORM == "macos":
            macos.activate_app()

    def toggle_window(self) -> None:
        """Like scripts/toggle.sh: hide it if it is in front, else bring it there."""
        if self.fly_away.running:  # asked again while it was leaving
            self.show_window()
            return
        in_front = self.isVisible() and not self.isMinimized() and not self._hidden_by_us
        if config.PLATFORM != "macos":
            in_front = in_front and not window_backend.backend().is_own_hidden(self)
        if config.PLATFORM == "macos":
            # Shown without the keyboard: focus it, do not hide it. But macOS 27 takes the keyboard
            # away on the click on the icon, before telling us: one lost just now still counts.
            had_it = self.isActiveWindow() and macos.app_is_active()
            in_front = in_front and (had_it or time.monotonic() - self._lost_focus_at < CLICK_TAKES_FOCUS_S)
        else:  # clicking the tray icon may take the focus too
            in_front = in_front and (
                self.isActiveWindow() or time.monotonic() - self._lost_focus_at < CLICK_TAKES_FOCUS_S
            )
        if in_front:
            self._put_away()
        else:
            self.show_window()

    def reopen(self) -> None:
        """macOS: the .app was opened again (a shortcut, Spotlight): show or hide.

        The system activates the app before telling us, so a window that was behind
        already looks focused: only one that had the focus before that is hidden.
        """
        if time.monotonic() - self._activated_at < JUST_ACTIVATED_S:
            self.show_window()
        else:
            self.toggle_window()

    def dismiss(self) -> None:
        """The ✕ and Cmd+W: with a menu bar icon the window only hides."""
        if self.tray:
            self._put_away()
        else:
            self.close()

    def _put_away(self) -> None:
        """The user hides the window: on macOS the keyboard goes back to the app they came from.

        On macOS it flies to its icon first (ui/components/fly_away.py), if it is on screen, there is an icon to fly
        to and «Reducir movimiento» is off; asked twice, it leaves once. On Linux KDE animates the minimize.
        """
        if self.fly_away.running:
            return
        self._end_stretch()  # before its picture is taken: no new size under the flight
        if not self._can_fly() or not self.fly_away.start(self._icon_anchor(), self._hide_now):
            self._hide_now()

    def _can_fly(self) -> bool:
        if config.PLATFORM != "macos" or not self.tray or not self.isVisible() or self.isMinimized():
            return False
        return not macos.reduce_motion()

    def _icon_anchor(self) -> QPointF:
        """Toward the icon of the menu bar."""
        return anchor_point(self.frameGeometry(), self.tray.icon.geometry())

    def _hide_now(self) -> None:
        """On KDE it is minimized (the KWin rule keeps it off the taskbar): hidden, scripts/toggle.sh (Meta+C)
        would not find it. The other desktops hide it, and toggle.sh asks the app to bring it back."""
        if config.PLATFORM == "macos":
            self.hide()
            macos.hide_app()
        else:
            self._hidden_by_us = True
            self._remember_own_position()
            window_backend.backend().hide_own(self)

    def _remember_own_position(self) -> None:
        """Linux: keep where the window is, on the desktops that only say it when asked (KDE's script tells)."""
        position = window_backend.backend().own_position()
        if position is not None and list(position) != self.prefs.get("window_pos"):
            self._save_pref("window_pos", list(position))

    def quit_app(self) -> None:
        """«Salir» and Cmd+Q. A downloaded update goes in now, if the user chose that."""
        if self.update_flow:
            self.update_flow.install_on_quit()
        QApplication.quit()

    def _run_command(self, name: str) -> None:
        """Linux: what scripts/toggle.sh asks: the menu of the icon in the KDE top bar, and Super+C elsewhere."""
        if name == "toggle":
            self.toggle_window()
        elif name == "new-chat":
            self._new_chat_from_menu()
        elif name == "settings":
            self.show_settings()
        elif name == "quit":
            self.quit_app()

    def _new_chat_from_menu(self) -> None:
        self.show_window()
        self.new_chat()

    def _place(self) -> None:
        screens = QGuiApplication.screens()
        areas = [screen.availableGeometry().getRect() for screen in screens]
        pointer = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        saved = self._saved_position()
        size, current = (self.width(), self.height()), screens.index(pointer) if pointer in screens else 0
        self._placed = window_size.place(saved, size, areas, current)
        self._docked = self._placed == window_size.place(None, size, areas, current)
        self.move(*self._placed)

    def _saved_position(self) -> tuple[int, int] | None:
        saved = self.prefs.get("window_pos")
        return window_size.parse_position(",".join(map(str, saved))) if isinstance(saved, list) else None

    def _remember_position(self) -> None:
        """macOS: keep where the user dragged the window (not where the app put it)."""
        position = (self.x(), self.y())
        if position != self._placed:
            self._placed = None
            self._save_position(f"{position[0]},{position[1]}")

    def moveEvent(self, e):
        if config.PLATFORM == "macos" and self.isVisible():
            self._save_pos_timer.start()
        super().moveEvent(e)

    @property
    def bridge(self):
        return self._ensure_bridge()

    def _ensure_bridge(self):
        """Import the engine of the provider and start its CLI lazily: the window appears ~0.5 s sooner."""
        if self._bridge is None:
            if self._provider.engine == providers.CODEX_ENGINE:
                from claude_panel.core.codex_bridge import CodexBridge as Bridge
            else:
                from claude_panel.core.bridge import ClaudeBridge as Bridge

            self._bridge = Bridge(
                self._model, self._effort, self._mode, session_id=self._resume_id, provider=self._provider.id
            )
            if self._provider.uses_key and self._key_state is None:
                self.provider_flow.refresh(self._provider.id)
            self._bridge.auto_read_only = self.prefs.get("auto_read_only", True)
            self._bridge.companion = self.header.companion.isChecked() and self.composer.capabilities().screen
            self._bridge.skills_disabled = list(self.prefs.get("skills_disabled", []))
            self._bridge.memory = self.memory
            self._bridge.memory_enabled = self._memory_on()
            self._connect_bridge()
            if self._provider.engine == providers.CODEX_ENGINE:
                self._bridge.wake()  # even an immediate startup error now reaches the window
            QTimer.singleShot(PENDING_REVIEW_MS, self._review_pending)
        return self._bridge

    def _connect_bridge(self) -> None:
        b = self._bridge
        codex = self._provider.engine == providers.CODEX_ENGINE

        def live(handler):
            """Drop what a bridge that was let go had already queued: `disconnect()` does not take it back."""
            return lambda *args: handler(*args) if b is self._bridge else None

        def connect(signal, handler):
            if codex:
                # The bridge can be reused for a different provider before Qt delivers the event.
                signal.connect(
                    lambda *args: self._codex_event.emit(b, b.usage_generation, handler, args), Qt.DirectConnection
                )
            else:
                signal.connect(live(handler))

        def ready():
            if not self.composer.busy and not self._provider.chatgpt_login:
                self.set_status("listo", GREEN)

        connect(b.ready, ready)
        connect(b.turn_started, self._on_turn_started)
        for signal in (b.text_delta, b.activity, b.tool_used, b.permission_requested, b.finished, b.warning):
            signal.connect(self.idle_pause.note)  # something from the agent is use: the orbs at rest start again
        connect(b.text_delta, self._on_delta)
        connect(b.activity, self._on_activity)
        connect(b.tool_used, self._on_tool)
        connect(b.permission_requested, self._on_permission)
        connect(b.finished, self._on_finished)
        b.context_usage.connect(self._on_context_usage)  # these two look at who sent them
        b.token_usage.connect(self._on_token_usage)
        b.rate_limits.connect(live(self._on_rate_limits))
        if codex:
            b.chatgpt_status_changed.connect(live(self._on_chatgpt_status), Qt.QueuedConnection)
            b.chatgpt_limits.connect(live(self._on_chatgpt_limits), Qt.QueuedConnection)
            b.chatgpt_browser.connect(live(self._open_chatgpt_browser), Qt.QueuedConnection)
            b.chatgpt_reset.connect(live(self._reset_chatgpt_chat), Qt.QueuedConnection)
            b.chatgpt_rejected.connect(live(self._restore_chatgpt_draft), Qt.QueuedConnection)
        connect(b.warning, self.show_error)
        connect(b.model_failed, self._on_model_failed)
        connect(b.mode_changed, self._on_mode_changed)
        connect(b.mode_failed, self._on_mode_failed)
        connect(b.mcp_status, self.settings.show_mcp)
        connect(b.session_changed, self._on_session_changed)
        connect(b.context_attached, self._on_context)
        b.memory_learned.connect(self._on_learned)  # also of a bridge that was let go: what it read is kept
        # a list is of its provider (the signal says which one), whatever the chat or the bridge; to the method itself,
        # so Qt drops one still queued if the window is gone
        b.models_changed.connect(self._on_models_changed, Qt.QueuedConnection)
        # The signals come from the asyncio thread: queued, so the window is touched from its own.
        b.capture_privacy.connect(self.capture_cover.handle, Qt.QueuedConnection)
        self.capture_cover.hidden.connect(b.panel_hidden)

    def _deliver_codex_event(self, bridge, generation: int, handler, args: tuple) -> None:
        if not self._closed and bridge is self._bridge and bridge.usage_generation == generation:
            handler(*args)

    def _retire_bridge(self, *, codex: bool) -> None:
        """The next provider runs on the other engine: the window lets go of this bridge, and its CLI stops."""
        old, self._bridge = self._bridge, None
        for signal in (
            old.ready,
            old.turn_started,
            old.text_delta,
            old.activity,
            old.tool_used,
            old.permission_requested,
            old.finished,
            old.context_usage,
            old.token_usage,
            old.rate_limits,
            old.warning,
            old.model_failed,
            old.mode_changed,
            old.mode_failed,
            old.mcp_status,
            old.session_changed,
            old.context_attached,
            old.capture_privacy,
            old.models_changed,
        ):
            signal.disconnect()
        self.capture_cover.hidden.disconnect(old.panel_hidden)
        if codex:
            for signal in (
                old.chatgpt_status_changed,
                old.chatgpt_limits,
                old.chatgpt_browser,
                old.chatgpt_reset,
                old.chatgpt_rejected,
            ):
                signal.disconnect()
        self.capture_cover.restore()  # it was not going to hear that a capture of the old one had ended
        self._retired = [bridge for bridge in self._retired if not bridge.stopped] + [old]
        old.retire()

    def set_status(self, text: str, color: str) -> None:
        if text != self._status_text:
            self._status_since = time.monotonic()
        self._status_text, self._status_color = text, color
        self.header.set_status(text, color)

    def _tick_status(self) -> None:
        elapsed = time.monotonic() - self._status_since
        if self.composer.busy and elapsed >= SHOW_ELAPSED_AFTER_S:
            self.header.set_status(f"{self._status_text} · {elapsed_text(elapsed)}", self._status_color)

    def _on_tool(self, summary: str) -> None:
        self.chat.finish_reply()  # the text that comes after the tool is another answer
        self._status_text = ""  # restart the clock for each tool
        self.set_status("trabajando", palette.ACCENT)
        if self.composer.busy:
            self.activity.show_activity(summary)

    def set_busy(self, busy: bool) -> None:
        self.composer.set_busy(busy)
        self.header.set_working(busy)  # the orbs of the window turn quickly while the AI works (the tray one is still)
        self.idle_pause.turn(busy)  # working, the orbs do not stop; the count of the rest starts when it ends
        self.header.history.setEnabled(not busy)
        self.header.settings.setEnabled(not busy or self.header.settings.isChecked())  # never trapped there
        if self._provider.chatgpt_login and self._bridge is not None:
            self.provider_section.chatgpt.show_status(self._bridge.chatgpt_status, chat_busy=busy)
        if busy:  # the elapsed time of a long step is only shown while something is being answered
            self._clock.start()
        else:
            self._clock.stop()

    def show_error(self, text: str) -> None:
        self.chat.add_note(text, "warning", ERROR_TEXT)

    # ------------------------------------------------------------ conversation
    def send(self, text: str, images: list) -> None:
        if problem := self._credential_problem():
            self.composer.restore(text, images)  # keep what the user wrote, images included
            self.show_error(problem)
            return
        if self.composer.busy:  # Claude is working: send it when the turn ends
            self._queue.append((text, images))
            self.queued.show_queue([t for t, _ in self._queue], sum(len(images) for _, images in self._queue))
            return
        self.header.show_chat()
        self.chat.hide_welcome()
        self._send_messages([(text, images)])

    def _show_user_messages(self, messages: list[tuple[str, list]]) -> None:
        for text, images in messages:
            self.chat.add_user_message(text, [QPixmap.fromImage(image.thumbnail) for image in images])

    def _send_messages(self, messages: list[tuple[str, list]]) -> None:
        if self._provider.chatgpt_login:
            self._chatgpt_pending = messages  # render when Codex accepts the turn
            self._chatgpt_pending_shown = False
        else:
            self._show_user_messages(messages)
        text = "\n\n".join(text for text, _ in messages if text)
        self._dispatch(text, [image.as_payload() for _, images in messages for image in images])

    def _on_turn_started(self) -> None:
        self.chat.finish_reply()
        # Codex also signals the start of each reply block.
        if self._provider.chatgpt_login and self._chatgpt_pending and not self._chatgpt_pending_shown:
            self._chatgpt_pending_shown = True
            self._show_user_messages(self._chatgpt_pending)
        if self.composer.busy:
            self.activity.show_activity("Pensando")

    def _dispatch(self, text: str, payload: list) -> None:
        self.set_busy(True)
        self._idle.start()
        self._memory_idle.start()
        self.set_status("pensando", palette.ACCENT)
        self.activity.show_activity("Pensando")
        self.chat.finish_reply()
        self.bridge.send(text, payload)

    def _send_queued(self) -> bool:
        """Send everything queued as one message (like Claude Code does)."""
        if not self._queue:
            return False
        if self._provider.chatgpt_login and self._credential_problem():
            self._restore_chatgpt_draft(self._bridge.chatgpt_generation)
            return False
        messages = self._queue.copy()
        self._cancel_queue()
        self._send_messages(messages)
        return True

    def _cancel_queue(self) -> None:
        self._queue.clear()
        self.queued.hide()

    def stop(self) -> None:
        if self.composer.busy:
            self.bridge.stop()
            self.set_status("deteniendo", YELLOW)

    def _on_context(self, context: str) -> None:
        if self.composer.busy:  # not after «Nuevo chat»: that message is gone from the screen
            self.chat.add_context(context)

    def _on_activity(self, text: str) -> None:
        if self.composer.busy:
            self.activity.show_activity(text)

    def _on_delta(self, text: str) -> None:
        self.activity.show_activity("Escribiendo")  # stays visible all turn: no layout jumps
        if self.chat.append_delta(text):
            self.set_status("escribiendo", palette.ACCENT)

    def _on_permission(self, request_id: str, title: str, detail: str) -> None:
        if self._provider.engine == providers.CODEX_ENGINE and not self._bridge.permission_current(request_id):
            return
        self.set_status("esperando tu permiso", YELLOW)
        self.activity.show_activity("Esperando tu permiso")
        self.chat.finish_reply()

        def answer(allowed: bool):
            self.bridge.answer_permission(request_id, allowed)
            self.set_status("trabajando", palette.ACCENT)
            self.activity.show_activity("Trabajando")

        self.chat.add(PermissionCard(title, detail, answer))
        self._notify(f"{about.APP_NAME} necesita tu permiso", title)

    def _on_finished(self, error: str) -> None:
        last = self.chat.finish_reply()
        self.activity.stop()
        if error:
            self.show_error(error)
        self.set_busy(False)
        self._chatgpt_pending = []
        self._chatgpt_pending_shown = False
        self._flush_learned()  # the notes that waited for the answer to end
        if self._send_queued():
            return
        if last and not error:
            self.chat.show_signature()  # Estrela signs the answer; not after an error or without text
        self._idle.start()
        self._memory_idle.start()
        if self._provider.chatgpt_login and self._bridge is not None:
            self._set_chatgpt_header(self._bridge.chatgpt_status)
        else:
            self.set_status("listo", GREEN)
        self.composer.focus()
        self._notify(f"{about.APP_NAME} terminó", (last or error or "Respuesta lista").replace("\n", " ")[:120])

    def _restore_last_chat(self) -> None:
        """What the window does once it is first shown: the last chat, and what has to be said about this start."""
        self._reopen_last_chat()
        if claude_home.copy_pending():
            self.chat.add_note(
                "No pude traer todos tus chats anteriores a Estrela. No se ha borrado nada: "
                "lo intentaré otra vez cuando vuelvas a abrir la app.",
                "warning",
            )
        self._say_missing_model()

    def _reopen_last_chat(self) -> None:
        """Reopen the last chat of this app, if it still exists in its session folder.

        Looking it up in SESSION_DIR keeps chats from other Claude CLIs (other folders) out.
        """
        session_id = last_session.load()
        if session_id:
            chat_provider = chat_providers.provider_of(session_id, last_session.saved_at())
            if chat_provider is None or not chat_providers.same_family(chat_provider, self._provider):
                last_session.save(None)  # of another provider, or of one nobody knows: not resumed on its own
                session_id = None
        if session_id and self._provider.chatgpt_login:
            # The saved thread has no verified ChatGPT owner across launches.
            last_session.save(None)
            session_id = None
        if session_id and self._bridge is None and self._provider.engine == providers.CODEX_ENGINE:
            # Codex keeps its own transcripts, not read here yet: the chat goes on (thread/resume) without showing it
            self.set_status("retomando", YELLOW)
            self._resume_id = session_id
            self._ensure_bridge()
            self.chat.add_note(
                f"Sigues en tu último chat con {self._provider.name}: los mensajes anteriores todavía no se muestran.",
                "check",
            )
            return
        items = []
        if session_id and self._bridge is None:
            try:
                items = history.load_transcript(session_id, config.SESSION_DIR)
            except Exception:  # noqa: BLE001 - a broken or missing transcript: start a new chat
                items = []
        if items:
            self.chat.clear()
            self.chat.load_transcript(items)
            self.set_status("retomando", YELLOW)
            self._resume_id = session_id
        elif session_id and not claude_home.copy_pending():  # it may still be on its way: not forgotten
            last_session.save(None)
        self._ensure_bridge()

    def new_chat(self) -> None:
        previous = self._current_chat_id()
        self._reset_chat()
        self._review_memory(previous)  # the chat that ends: what the user said in it is read
        self.bridge.new_session()
        self._show_welcome()

    def _reset_chat(self, keep_page: bool = False) -> None:
        """The screen of an empty chat (new chat, or a new provider).

        `keep_page`: do not leave the page that is shown (Ajustes: switching provider there must leave the section
        under the pointer where it is, not drop the user to the chat)."""
        if not claude_home.copy_pending():  # also after the first login of an update: the last chat is on its way
            last_session.save(None)
        if not keep_page:
            self.header.show_chat()
        self.chat.clear()
        self._login_card = None
        self._chatgpt_card = None
        self._chatgpt_pending = []
        self._chatgpt_pending_shown = False
        self._cancel_queue()
        self.activity.stop()
        self.set_busy(False)
        self.set_status("conectando", YELLOW)
        self.usage.context.clear()
        self.usage.set_tokens(Tokens())

    def _on_session_changed(self, session_id: str) -> None:
        if self._provider.engine == providers.CODEX_ENGINE and self._bridge.session_id != session_id:
            return
        last_session.save(session_id)
        chat_providers.remember(session_id, self._provider.id)  # the history says which provider each chat is with

    # ------------------------------------------------------------ settings
    def change_model(self, model: str) -> None:
        self._model = model
        self._save_pref(f"provider_model:{self._provider.id}", model)
        if self._provider.native_models:  # what the app saved before there were providers
            self._save_pref("model", model)
        self.bridge.set_model(model)
        if not self.chat.is_empty:
            self.chat.add_note(f"Modelo: {self.composer.model.currentText()}", "check")

    def _on_models_changed(self, provider_id: str, infos: list) -> None:
        """A newer list of models from the bridge; a late one of a provider that was left is dropped."""
        if provider_id == self._provider.id:
            provider = model_catalog.merge(providers.get(provider_id), infos)
            self.composer.refresh_models(provider)
            missing = self.composer.missing
            if missing and missing not in provider.model_ids() and not self.composer.busy:
                self._say_retired(missing)  # first seen now: there was no saved list to know it by

    def _on_models_refreshed(self, provider: providers.Provider) -> None:
        """The selector shows a newer list: the window and the bridge go by it (images, efforts)."""
        self._provider = provider
        if self._bridge is not None:
            self._bridge.update_provider(provider)

    def _on_model_retired(self, label: str, model: str) -> None:
        """The chosen model is no longer offered: the default one. The preference stays, in case it comes back."""
        retired, self._model = self._model, model
        if self._bridge is not None:
            self._bridge.set_model(model)
        self._say_retired(retired, label)

    def _on_model_recovered(self, model: str) -> None:
        """The model the user had chosen is offered again. No preference is written: the user changed nothing."""
        if model != self._model:
            self._model = model
            if self._bridge is not None:
                self._bridge.set_model(model)
        said = (self._provider.id, model)
        if said in self._retired_said:  # only after having said it was gone
            self._retired_said.discard(said)
            self.chat.add_note(
                f"{self._provider.name} vuelve a ofrecer {self.composer.model.currentText()}: lo uso otra vez.", "check"
            )

    def _missing_model(self, provider: providers.Provider) -> str | None:
        """The model the user chose with this provider, if its list does not have it."""
        model = providers.preferred_model(provider, self.prefs)
        return model if model and model not in provider.model_ids() else None

    def _say_missing_model(self) -> None:
        """At a start or a change of provider. Only if the list is one the provider gave (saved from before), or it
        gives none: the factory list alone may lack a newer model, and the live one is still to come."""
        missing = self.composer.missing
        if missing and model_catalog.is_known(self._provider):
            self._say_retired(missing)

    def _say_retired(self, model: str, label: str = "") -> None:
        """Once per provider and model, whoever notices it first."""
        said = (self._provider.id, model)
        if said in self._retired_said:
            return
        self._retired_said.add(said)
        if not label:
            names = {value: name for name, value in providers.get(self._provider.id).models}
            label = names.get(model, model)
        self.chat.add_note(
            f"{self._provider.name} ya no ofrece {label}: uso {self.composer.model.currentText()}.", "check"
        )

    def _on_model_failed(self, message: str) -> None:
        self.show_error(message)
        self.composer.show_model(self.bridge.model)

    def change_effort(self, effort: str) -> None:
        self._effort = effort
        self._save_pref(f"provider_effort:{self._provider.id}", effort)
        if self._provider.native_models:
            self._save_pref("effort", effort)
        self.set_status("aplicando", YELLOW)
        self.bridge.set_effort(effort)
        if not self.chat.is_empty:
            self.chat.add_note(self.composer.effort.currentText(), "check")

    def change_mode(self, mode: str) -> None:
        remember = True
        if mode == config.BYPASS_MODE:
            dialog = BypassDialog(self, about.APP_NAME)
            if dialog.exec() != QDialog.Accepted:
                return
            remember = dialog.remember.isChecked()
            if remember:  # without this date a restart does not restore it (prefs.startup_mode)
                self.prefs["bypass_accepted"] = date.today().isoformat()
            else:  # also forget one remembered before
                self.prefs.pop("bypass_accepted", None)
                prefs.save(self.prefs)
        self._mode = mode
        self.composer.set_mode(mode)
        if remember:
            self._save_pref("permission_mode", mode)
        if mode == config.BYPASS_MODE or self.bridge.permission_mode == config.BYPASS_MODE:
            self.set_status("aplicando", YELLOW)
        self.bridge.set_permission_mode(mode)

    def _on_mode_changed(self, mode: str) -> None:
        """The CLI changed the mode (a plan was approved)."""
        self._mode = mode
        self.composer.set_mode(mode)
        label = next((m[0] for m in config.PERMISSION_MODES if m[1] == mode), mode)
        self.chat.add_note(f"Plan aprobado · permisos: {label}", "check")

    def _on_mode_failed(self, message: str) -> None:
        self.show_error(message)
        self._mode = self.bridge.permission_mode
        self.composer.set_mode(self._mode)

    def _set_auto_read_only(self, on: bool) -> None:
        self._save_pref("auto_read_only", on)
        if self._bridge is not None:
            self._bridge.auto_read_only = on

    def _set_animate_idle(self, on: bool) -> None:
        self._save_pref("animate_idle", on)
        self._apply_motion()

    def _apply_motion(self) -> None:
        """The orbs of the window at rest (header, welcome, signature) turn calmly only if the user allows it
        (Ajustes) and the system does not ask to reduce motion (macOS). While the AI works they move anyway."""
        mac = config.PLATFORM == "macos"
        calm = self.prefs.get("animate_idle", True) is not False and not (mac and macos.reduce_motion())
        self.header.set_idle_motion(calm)
        self.chat.set_idle_motion(calm)
        self.idle_pause.configure(prefs.animation_pause_min(self.prefs), calm)  # no motion at rest: nothing to pause

    def _set_animation_pause(self, minutes: int) -> None:
        self._save_pref("animation_pause_min", minutes)
        self._apply_motion()

    def _pause_orbs(self, paused: bool) -> None:
        """A while without use, or the use that ends it: the orbs at rest stop slowly, or start where they were."""
        self.header.set_paused(paused)
        self.chat.set_paused(paused)

    def _set_companion(self, on: bool) -> None:
        self._save_pref("companion", on)
        if self._bridge is not None:
            self._bridge.companion = on and self.composer.capabilities().screen

    def _provider_texts(self) -> None:
        """Texts of Ajustes that name who answers (and what that provider cannot do)."""
        self.settings.set_provider(self._provider, self.composer.capabilities().images)
        codex = self._provider.engine == providers.CODEX_ENGINE
        self.memory_section.set_provider_name(self._provider.name, codex)

    def _show_welcome(self) -> None:
        can = self.composer.capabilities()
        self.chat.show_welcome(can.images, self.composer.no_images_reason(), can.screen)

    def _on_vision_changed(self, sees: bool, reason: str) -> None:
        """The model sees images or not: the eye (it takes screenshots) follows; the composer did its own part.

        GPT sees images and has no eye yet: the eye follows `screen`, not `images`.
        """
        screen = self.composer.capabilities().screen
        missing = "" if screen else f"{self._provider.name} todavía no puede mirar tu pantalla."
        self.header.set_vision(screen, reason or missing)
        self.chat.update_welcome(sees, self.composer.no_images_reason(), screen)
        if hasattr(self, "memory_section"):
            self._provider_texts()
        if self._bridge is not None:
            self._bridge.companion = self.header.companion.isChecked() and screen

    def _refresh_screen_access(self) -> None:
        """Settings > Ver y actuar: what macOS lets the app do, or whether ydotool answers on Linux."""
        if config.PLATFORM == "macos":
            self.settings.show_screen_access(active_window.screen_access())
            self.settings.show_accessibility(desktop_actions.accessibility_access())
            return
        self.settings.show_desktop_limits(window_backend.backend().missing)
        if self._typing_setup is None:
            self.settings.show_typing(desktop_actions.typing_ready())

    def _open_screen_settings(self) -> None:
        active_window.request_screen_access()  # macOS only lists the apps that have asked
        active_window.open_screen_settings()

    def _open_accessibility_settings(self) -> None:
        desktop_actions.request_accessibility()  # same: first ask, so that the app is in the list
        desktop_actions.open_accessibility_settings()

    def _reset_permissions(self) -> None:
        """Forget what macOS was told about this app and ask for both permissions again."""
        desktop_actions.reset_permissions()
        active_window.request_screen_access()
        desktop_actions.request_accessibility()
        self._refresh_screen_access()

    def _enable_typing(self) -> None:
        """Linux: install what is missing and turn ydotoold on (one password window, from pkexec)."""
        if self._typing_setup is not None:
            return
        self.settings.show_typing(False, busy=True)
        self._typing_setup = desktop_actions.start_activation(self._typing_setup_done)

    def _typing_setup_done(self, ok: bool, message: str) -> None:
        self._typing_setup = None
        self.settings.show_typing(desktop_actions.typing_ready(), error=message)

    def _save_pref(self, key: str, value) -> None:
        self.prefs[key] = value
        prefs.save(self.prefs)

    # ------------------------------------------------------------ usage
    def _on_token_usage(self, tokens: Tokens, generation: int) -> None:
        """A queued signal of a chat that was left behind must not add its tokens to the new chat."""
        if self._bridge is not None and self.sender() is self._bridge and generation == self._bridge.usage_generation:
            self.usage.set_tokens(tokens)

    def _on_context_usage(self, gauge, generation: int) -> None:
        if self._bridge is not None and self.sender() is self._bridge and generation == self._bridge.usage_generation:
            self.usage.context.set_gauge(gauge)

    def _on_rate_limits(self, gauges: dict, event_time: float) -> None:
        if not self._provider.claude_login:  # the limits are those of the Claude plan, nobody else's
            return
        self._last_limits_event = event_time
        self.usage.set_limits(gauges)

    def _show_usage_for_provider(self) -> None:
        """The plan limits with the subscription; the tokens of the chat (and no query of limits) with anything else.

        The bars of Claude wait for the first data of Estrela's own chat: the file the statusline of Claude Code
        writes (config.USAGE_CACHE) may be of another account.
        """
        subscription = self._provider.claude_login or self._provider.chatgpt_login
        self.usage.set_subscription(subscription)
        self.usage.set_limits({}, replace=True)

    # ------------------------------------------------------------ history
    def toggle_history(self, show: bool) -> None:
        if show:
            self.header.settings.setChecked(False)
            try:
                entries, error = history.list_entries(config.SESSION_DIR), ""
            except Exception as e:  # noqa: BLE001 - shown in the list
                entries, error = [], str(e)
            self._modified = {e.session_id: e.modified for e in entries}
            records = chat_providers.records()
            owners = {e.session_id: chat_providers.provider_of(e.session_id, e.modified, records) for e in entries}
            self.history.show_entries(entries, self.bridge.session_id, error, owners)
            self.pages.setCurrentIndex(HISTORY_PAGE)
        elif not self.header.settings.isChecked():
            self.pages.setCurrentIndex(CHAT_PAGE)

    def open_session(self, session_id: str) -> None:
        chat_provider = chat_providers.provider_of(session_id, self._modified.get(session_id))
        if chat_provider is not None and not chat_providers.same_family(chat_provider, self._provider):
            self.header.show_chat()  # its history is of another provider: it needs that provider to go on
            self.show_error(
                f"Esa conversación es de {chat_provider.name}. Cambia a ese proveedor en Ajustes › Proveedor "
                "para retomarla."
            )
            return
        if chat_provider is None and self._provider.engine == providers.CODEX_ENGINE:
            self.header.show_chat()  # the list is of the transcripts of Claude: Codex cannot take one of them up
            self.show_error(
                f"Esa conversación es del historial de Claude: no puedo retomarla con {self._provider.name}. "
                "Cambia de proveedor en Ajustes › Proveedor."
            )
            return
        unknown = chat_provider is None  # no record and recent: nobody can tell; it goes on with the active one
        previous = self._current_chat_id()
        self.header.show_chat()
        self.chat.clear()
        self._cancel_queue()
        self.activity.stop()
        self._login_card = None
        try:
            self.chat.load_transcript(history.load_transcript(session_id, config.SESSION_DIR))
        except Exception as e:  # noqa: BLE001 - shown to the user
            self.show_error(f"No pude abrir esa conversación: {e}")
        self.set_status("retomando", YELLOW)
        last_session.save(session_id)
        if previous != session_id:
            self._review_memory(previous)
        self.bridge.resume(session_id)
        self.usage.context.clear()  # the gauges belonged to the chat that was on screen
        self.usage.set_tokens(Tokens())
        if unknown:
            self.chat.add_note(
                f"No sé con qué proveedor se hizo este chat: sigue con {self._provider.name}. "
                "Si da error, empieza un chat nuevo.",
                "warning",
            )

    # ------------------------------------------------------------ account
    def toggle_settings(self, show: bool) -> None:
        if show:
            self.header.history.setChecked(False)
            self.pages.setCurrentIndex(SETTINGS_PAGE)
            self._refresh_skills()  # the folder may have changed by hand
            self._refresh_memory()  # and the memory by a review
            self._check_account()
            self.provider_flow.refresh()  # whether the shown provider has its key in the keychain
            self.settings.request_mcp()
            self._refresh_screen_access()
        elif not self.header.history.isChecked():
            self.pages.setCurrentIndex(CHAT_PAGE)

    def auth_login(self) -> None:
        self._reconnect_after_check = True
        self.set_status("iniciando sesión", YELLOW)
        self.auth.login()

    def auth_logout(self) -> None:
        self.auth.logout()

    def _after_login(self) -> None:
        self.auth.check()

    def _login_unavailable(self, message: str) -> None:
        """Linux without a terminal we know: say what to type, and leave the buttons ready again."""
        self._reconnect_after_check = False
        self.set_status("sin sesión", RED)
        self.settings.show_login_unavailable(message)
        if self._login_card is not None:
            self._login_card.reset(message)
        else:
            self.chat.add_note(message, "warning")

    def _on_account(self, status: AccountStatus) -> None:
        was_logged_in = self.account.logged_in if self.account else None
        self.account = status
        self.settings.show_status(status)
        if not self._provider.claude_login:  # another provider: the Claude login does not matter
            return
        if not status.logged_in:
            self._reconnect_after_check = False
            self.set_status("sin sesión", RED)
            if self._login_card is None:
                self.chat.hide_welcome()
                # until it signed in once, it says why it asks again after updating (Estrela has its own login)
                self._login_card = LoginCard(status.error, first_time=not self.prefs.get("own_login_done"))
                self._login_card.login_requested.connect(self.auth_login)
                self.chat.add(self._login_card)
            else:
                self._login_card.reset(status.error or "Todavía sin sesión. Inténtalo otra vez.")
            return
        if not self.prefs.get("own_login_done"):
            self._save_pref("own_login_done", True)
        # Logged in. Reconnect if the account may have changed or we just logged in.
        if self._reconnect_after_check or was_logged_in is False:
            self._reconnect_after_check = False
            self.new_chat()  # new session with the new credentials
            self.chat.add_note(f"Sesión iniciada: {status.summary}", "check")

    def _chatgpt_action(self, action: str) -> None:
        if self._provider.chatgpt_login and not (action == "logout" and self.composer.busy):
            self._idle.start()
            bridge = self.bridge
            if action == "login" and bridge.chatgpt_status.phase == "signed_out":
                self._chatgpt_browser_generation = bridge.chatgpt_generation
            elif action == "cancel":
                self._chatgpt_browser_generation = None
            bridge.chatgpt_action(action)

    def _current_chatgpt(self, generation: int) -> bool:
        return (
            not self._closed
            and self._provider.chatgpt_login
            and self._bridge is not None
            and self._bridge.chatgpt_generation == generation
        )

    def _on_chatgpt_status(self, status: codex_auth.ChatGPTStatus, generation: int) -> None:
        if not self._current_chatgpt(generation):
            return
        self.provider_section.chatgpt.show_status(status, chat_busy=self.composer.busy)
        if not self.composer.busy:
            self._set_chatgpt_header(status)
        if status.signed_in:
            if self._chatgpt_card is not None:
                self._chatgpt_card.hide()
                self._chatgpt_card.deleteLater()
                self._chatgpt_card = None
                if self._bridge.session_id is None:
                    self._show_welcome()
        elif self._chatgpt_card is not None:
            self._chatgpt_card.show_status(status)
        elif status.phase in ("signed_out", "signing_in", "error"):
            self.chat.hide_welcome()
            self._chatgpt_card = ChatGPTControls(card=True)
            self._chatgpt_card.show_status(status)
            self._chatgpt_card.requested.connect(self._chatgpt_action)
            self.chat.add(self._chatgpt_card)

    def _set_chatgpt_header(self, status: codex_auth.ChatGPTStatus) -> None:
        if status.signed_in:
            self.set_status("listo", GREEN)
        elif status.working:
            self.set_status("comprobando cuenta" if status.phase == "checking" else "sesión de ChatGPT", YELLOW)
        elif status.phase == "suspended":
            self.set_status("en reposo", MUTED)
        else:
            self.set_status("sin sesión", RED)

    def _on_chatgpt_limits(self, gauges: dict, generation: int) -> None:
        if self._current_chatgpt(generation):
            self.usage.set_limits(gauges, replace=True)

    def _open_chatgpt_browser(self, login_id: str, url: str, generation: int) -> None:
        if (
            self._chatgpt_browser_generation != generation
            or not self._current_chatgpt(generation)
            or not self._bridge.is_chatgpt_login_current(login_id, generation)
        ):
            return
        self._chatgpt_browser_generation = None
        try:
            opened = QDesktopServices.openUrl(QUrl(url))
        except RuntimeError:
            opened = False
        if not opened:
            self._bridge.chatgpt_action("browser_failed", login_id)

    def _restore_chatgpt_draft(self, generation: int) -> None:
        if not self._current_chatgpt(generation):
            return
        messages = self._chatgpt_pending + self._queue
        if not messages:
            return
        self._chatgpt_pending = []
        self._chatgpt_pending_shown = False
        self._cancel_queue()
        draft = self.composer.input.toPlainText()
        texts = [text for text, _ in messages if text]
        images = [image for _, attachments in messages for image in attachments]
        if draft:
            texts.append(draft)
        self.composer.restore("\n\n".join(texts), images + self.composer.attachments.take())

    def _reset_chatgpt_chat(self, generation: int) -> None:
        if self._current_chatgpt(generation):
            self._restore_chatgpt_draft(generation)
            self._resume_id = None
            self._reset_chat(keep_page=True)

    # ------------------------------------------------------------ screen capture
    def start_capture(self) -> None:
        self.fly_away.cancel()  # a capture does not wait for any animation
        if config.PLATFORM != "macos":
            self._remember_own_position()
            window_backend.backend().hide_own(self)
        elif self.tray:
            self.hide()  # without a Dock icon there is nowhere to minimize to
        else:
            self.showMinimized()
        QTimer.singleShot(350, self.capture.start)  # let the minimize animation finish

    def _capture_done(self, img: QImage) -> None:
        if config.PLATFORM == "linux":
            self.show_window()  # on Wayland only the desktop unminimizes or places it
        else:
            self.showNormal()  # where it was
            self._bring_to_front()
        if not img.isNull():
            self.composer.add_image(img)

    # ------------------------------------------------------------ notifications
    def _notify(self, title: str, body: str) -> None:
        if self.isActiveWindow() and not self.isMinimized() and not self.fly_away.running:  # on its way out: unseen
            return
        self._post_notification(title, body)

    def _post_notification(self, title: str, body: str) -> None:
        if self.tray and config.PLATFORM == "macos" and macos.can_post_notifications():  # in the name of the app
            self.tray.show_message(title, body)
            self._unseen = (title, body)
            QTimer.singleShot(NOTICE_CHECK_MS, self._check_notification)
        else:
            notify(title, body, config.APP_ICON, on_open=config.TOGGLE_SCRIPT)

    def _check_notification(self) -> None:
        """macOS drops it in silence if the app has no permission: then say it with osascript."""
        notice, self._unseen = self._unseen, None
        if notice and not macos.notification_presented(*notice):
            notify(*notice, config.APP_ICON)

    def _notification_clicked(self) -> None:
        self._unseen = None  # clicked, so it was seen (and it is no longer in the center)
        self.show_window()

    # ------------------------------------------------------------ size
    def _set_window_size(self, width_key: str, height_mode: str) -> None:
        self._hand_sizing = False  # chosen in Ajustes: no edge is in their hand
        self.chat.end_stretch()
        if width_key != self._width_key:  # a new preset replaces the width set by hand
            self._custom_width = None
            self._save_pref("window_custom_width", None)
        self._width_key, self._height_mode = width_key, height_mode
        self._save_pref("window_width", width_key)
        self._save_pref("window_height", height_mode)
        self._fit_size()

    def _fit_size(self) -> None:
        """Size the window for the chat: compact, growing as it fills up.

        History and settings keep the current size and scroll.
        """
        if self.pages.currentWidget() is not self.chat:
            return
        if self._resizing or self._hand_sizing:  # an edge in their hand: sizing it now would fight them at every step
            self._fit_owed = True
            return
        content = self.chat.widget().sizeHint().height()
        chrome = max(0, self._card.height() - self.pages.height()) or self._card.sizeHint().height()
        screen = self.screen() or QGuiApplication.primaryScreen()
        available = screen.availableGeometry().height()
        height = window_size.target_height(self._height_mode, chrome, content, available, self._fixed_height)
        width = window_size.card_width(self._width_key, self._custom_width)
        size = (width + 2 * SHADOW, height + 2 * SHADOW)
        if size != self._requested_size:  # ask once per change: no fight with KWin
            right, docked = self.x() + self.width(), self._docked and (self.x(), self.y()) == self._placed
            self._requested_size = size
            self.resize(*size)
            if config.PLATFORM == "macos" and self.isVisible():  # KWin does this on Linux
                self.move(right - size[0], self.y())  # keep the right edge
                if docked:
                    self._placed = (self.x(), self.y())

    def resizeEvent(self, e):
        # A size we did not ask for: the user stretched it by hand (or KWin clamped it).
        # Keep it instead of snapping back: remember the width, and a height stretched by hand as a
        # fixed one ("full" and "auto" would grow it again with the next message).
        size = (self.width(), self.height())
        if self._requested_size != (0, 0) and size != self._requested_size:
            if size[0] != self._requested_size[0]:
                self._custom_width = self.width() - 2 * SHADOW
            if size[1] != self._requested_size[1] and (self._by_hand or self._height_mode == "fixed"):
                self._fixed_height = self.height() - 2 * SHADOW
                if self._height_mode != "fixed":
                    self._height_mode = "fixed"
                    self._save_pref("window_height", "fixed")
                    self.settings.set_window_size(self._width_key, "fixed")
            self._requested_size = size
            if self._by_hand:
                self._hand_sizing = True  # until the release, KWin's notice or a while without a new size
            self._save_size_timer.start()
        super().resizeEvent(e)

    def _save_position(self, text: str) -> None:
        """Saved so the window opens there again (scripts/toggle.sh on Linux, `_place` on macOS)."""
        if not self._resizing:  # macOS saves it mid-drag too: stretching from the top or left moves the window
            self._by_hand = False  # KWin says when a move or resize by the user ends
            self._hand_done()
        pos = window_size.parse_position(text)
        if pos is not None and pos != tuple(self.prefs.get("window_pos") or ()):
            self._save_pref("window_pos", list(pos))

    def _save_manual_size(self) -> None:
        self._save_pref("window_custom_width", self._custom_width)
        self._save_pref("window_fixed_height", self._fixed_height)
        self._hand_done()  # a while without a new size: if KWin's notice never comes, this is the end

    def _hand_done(self) -> None:
        """The user's sizes are in: do the sizing that waited for them (`_fit_size`)."""
        self._hand_sizing = False
        if not self._resizing:  # a while with the hand still on macOS: the drag, and what the chat holds, go on
            self.chat.end_stretch()
        if self._fit_owed:
            self._fit_owed = False
            self._fit_timer.start()

    # ------------------------------------------------------------ frameless resize
    def _edges(self, pos) -> Qt.Edges:
        edges = Qt.Edges()
        if pos.x() < SHADOW:
            edges |= Qt.LeftEdge
        elif pos.x() > self.width() - SHADOW:
            edges |= Qt.RightEdge
        if pos.y() < SHADOW:
            edges |= Qt.TopEdge
        elif pos.y() > self.height() - SHADOW:
            edges |= Qt.BottomEdge
        return edges

    def _sized_by_hand(self) -> bool:
        """The size the window has now comes from the user's hand. The chat asks before laying itself out: Qt places
        the children before `resizeEvent` runs here, so at the first size `_hand_sizing` is not set yet."""
        if self._hand_sizing:
            return True
        return self._by_hand and self._requested_size not in ((0, 0), (self.width(), self.height()))

    def mouseMoveEvent(self, e):
        if self._resizing and e.buttons() & Qt.LeftButton:
            self.stretcher.move(e.globalPosition().toPoint())  # applied at the next frame
            return
        self._end_stretch()  # no button held: the release never came
        edges = self._edges(e.position().toPoint())
        if edges in _RESIZE_CURSORS:
            self.setCursor(_RESIZE_CURSORS[edges])
        else:
            self.unsetCursor()
        super().mouseMoveEvent(e)

    def eventFilter(self, obj, e):
        # Children inherit the window's cursor: once inside the card, go back to the arrow.
        if obj is self._card and e.type() == QEvent.Enter:
            self.unsetCursor()
        return super().eventFilter(obj, e)

    def leaveEvent(self, e):
        self.unsetCursor()
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        edges = self._edges(e.position().toPoint())
        if e.button() == Qt.LeftButton and edges and self.windowHandle():
            self._by_hand = True
            if config.PLATFORM == "macos":  # startSystemResize does nothing there
                self._resizing = (edges, self.geometry(), e.globalPosition().toPoint())
                self.stretcher.start(e.globalPosition().toPoint())
            else:
                self.windowHandle().startSystemResize(edges)
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if self._resizing:
            self.stretcher.move(e.globalPosition().toPoint())  # the window ends exactly where the mouse is
            self._end_stretch()
        if config.PLATFORM == "macos":  # on Linux KWin has the mouse until the end: see _save_position
            self._by_hand = False
        super().mouseReleaseEvent(e)

    def _end_stretch(self, apply: bool = True) -> None:
        """A drag of an edge (macOS) is over, however it ended. `apply`: with the size of the last point."""
        if not self._resizing:
            return
        self.stretcher.stop(apply)  # still theirs here: a new height becomes the fixed one
        self._resizing = None
        self._by_hand = False
        self._hand_done()

    def _stretch(self, pointer) -> None:
        edges, start, pressed = self._resizing
        screen = self.screen() or QGuiApplication.primaryScreen()
        delta = (pointer.x() - pressed.x(), pointer.y() - pressed.y())
        smallest = (self.minimumWidth(), self.minimumHeight())
        top = screen.availableGeometry().top()
        self.setGeometry(*window_size.drag_resize(start.getRect(), delta, edges, smallest, top))

    def paintEvent(self, e):
        """The shadow around the card: a small picture made once, stretched to the size of the window (see
        ui/components/card_shadow.py), so that neither a repaint of anything inside (an orb) nor a new size blurs a
        shadow again."""
        painter = QPainter(self)
        card_shadow.paint(painter, self.size(), self.devicePixelRatioF(), e.rect())
        painter.end()

    def showEvent(self, e):
        super().showEvent(e)
        if config.PLATFORM == "macos":  # here: Qt may recreate the native window
            macos.own_the_edges(int(self.winId()))
            self._apply_motion()  # «Reducir movimiento» may have changed since the last time
        self.idle_pause.shown()
        if not self._claude_started:  # a hidden start (at login) runs no CLI until here
            self._claude_started = True
            self._check_account()
            QTimer.singleShot(FIRST_PAINT_MS, self._restore_last_chat)

    # ------------------------------------------------------------ keys / close
    def hideEvent(self, e):
        self._end_stretch(apply=False)  # hidden mid-drag: no release is coming, and no clock is left running
        self.chat.end_stretch()
        self.fly_away.cancel()  # something else hid it (a capture): nothing left to fly
        self.idle_pause.hidden()
        super().hideEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.composer.busy:
            self.stop()
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------ idle: free the CLI's memory
    # ------------------------------------------------------------ memory (core/memory.py)
    def _memory_on(self) -> bool:
        return self.prefs.get("memory_enabled", True) is not False  # on from the factory

    def _current_chat_id(self) -> str | None:
        if self._bridge is None:
            return self._resume_id
        return getattr(self._bridge, "session_id", None)

    def _review_memory(self, chat_id: str | None) -> None:
        """The cheapest model of the chat's provider reads what the user wrote in it (nothing if the memory is off)."""
        if chat_id and self._bridge is not None and self._memory_on():
            self._bridge.review_memory(chat_id, chat_providers.provider_of(chat_id, self._modified.get(chat_id)))

    def _on_memory_idle(self) -> None:
        if self.composer.busy:
            self._memory_idle.start()
            return
        self._review_memory(self._current_chat_id())

    def _review_pending(self) -> None:
        """Chats left pending: each is read with the provider it was held with, never with the active one.

        A chat of a provider whose key is gone (memory_review, codex_review), of one nobody knows or of the ChatGPT
        subscription (whose account held it is not kept on disk) is dropped, not sent anywhere.
        """
        if self._bridge is None or not self._memory_on():
            return
        records = chat_providers.records()
        for chat_id in list(self.memory.pending):
            chat_provider = chat_providers.provider_of(chat_id, None, records)
            # recent and with no record, it could be of any provider; a ChatGPT one, of any account
            if chat_provider is None or chat_provider.chatgpt_login:
                self.memory.drop_pending(chat_id)
            else:
                self._bridge.review_memory(chat_id, chat_provider)

    def _on_learned(self, text: str) -> None:
        if not self._memory_on():
            return
        # the sender: it may be a bridge that was let go, reading the chat it held
        previous = getattr(self.sender() or self._bridge, "learned_from_previous", False)
        self._learned.append(("Aprendí del chat anterior: " if previous else "Aprendí: ") + text)
        self._refresh_memory()
        if not self.composer.busy:  # add_note closes the answer being written: it waits for it to end
            self._flush_learned()

    def _flush_learned(self) -> None:
        while self._learned:
            self.chat.add_note(self._learned.pop(0), "sparkles")

    def _set_memory_enabled(self, on: bool) -> None:
        self._save_pref("memory_enabled", on)
        self.memory.enabled = on  # also stops the reviews under way or queued, of retired bridges too
        if not on:
            self._learned.clear()
        if self._bridge is not None:
            self._bridge.memory_enabled = on
        self.memory_section.set_enabled(on)

    def _on_idle(self) -> None:
        account_busy = self._provider.chatgpt_login and self._bridge is not None and self._bridge.chatgpt_status.working
        if self.composer.busy or self._bridge is None or account_busy:
            self._idle.start()
            return
        self._bridge.suspend()
        self.set_status("en reposo", MUTED)

    def changeEvent(self, e):
        if e.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self._lost_focus_at = time.monotonic()
            self._end_stretch()  # the mouse is somewhere else now
        # Window shown or focused again: reconnect in the background while the user types.
        if e.type() == QEvent.ActivationChange and self.isActiveWindow():
            self._activated_at = time.monotonic()
            self._hidden_by_us = False  # it is back in front, whoever brought it (toggle.sh goes through KWin)
            self._idle.start()
            self._memory_idle.start()
            if self.pages.currentWidget() is self.settings:  # back from System Settings
                self._refresh_screen_access()
            if self._bridge is not None and self._bridge.suspended:
                self.set_status("conectando", YELLOW)
                self._bridge.wake()
        if e.type() == QEvent.WindowStateChange and self.isMinimized():
            self._end_stretch(apply=False)
            self.chat.end_stretch()
            self.fly_away.cancel()  # minimized from outside meanwhile
        super().changeEvent(e)

    def shutdown(self) -> None:
        """Closing for real: save a pending move and stop the CLI (once)."""
        if self._save_pos_timer.isActive():
            self._save_pos_timer.stop()
            self._remember_position()
        if config.PLATFORM != "macos" and self.isVisible():
            self._remember_own_position()
        if self._bridge is not None and not self._closed:
            self._closed = True
            reviewable = self._memory_on() and not self._provider.chatgpt_login  # who owns it is not kept
            if reviewable and (chat_id := self._current_chat_id()):
                self.memory.add_pending(chat_id)  # not now (a review takes longer than the 3 s we have): next start
            # imported only here: seldom needed
            from claude_panel.core import codex_bridge, codex_review

            # closing takes at most what closing a bridge of GPT did: the reviews only get what is left of it
            end = time.monotonic() + codex_bridge.CONNECT_WAIT_S + codex_bridge.CLOSE_TIMEOUT_S
            self._bridge.close()
            # the Codex of a review under way, of this bridge or of one let go
            codex_review.stop_reviews(max(0.0, end - time.monotonic()))

    def closeEvent(self, e):
        self.shutdown()
        super().closeEvent(e)
        # Alt+F4, killactive: with the chat shut down, an app kept alive by its tray icon would answer nothing.
        # KDE and macOS as always.
        if config.PLATFORM != "macos" and window_backend.backend().kind != desktop.KDE:
            QApplication.quit()
