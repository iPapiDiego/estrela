"""Entry point: `python -m claude_panel`.

`--hidden`: start out of sight (macOS: only the menu bar icon; KDE: the window minimized; other Linux: not shown).
`--self-test`: check that nothing is missing.
"""

import os
import sys

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from claude_panel import config
from claude_panel.core import claude_home
from claude_panel.system import logs
from claude_panel.theme import fonts, style
from claude_panel.theme.icons import write_file_assets


def main() -> None:
    if "--self-test" in sys.argv[1:]:  # before anything: a running app must not be touched
        from claude_panel import selftest

        sys.exit(selftest.run())
    mac = config.PLATFORM == "macos"
    hidden = "--hidden" in sys.argv[1:]  # how the login item starts it (LaunchAgent, or autostart through toggle.sh)
    if mac:
        from claude_panel.system import single_instance

        running = single_instance.is_running if hidden else single_instance.send_toggle
        if running(single_instance.SERVER_NAME):
            return  # already running: it shows or hides its window (a hidden start leaves it be)
        # Do not become a Dock app on start; the policy is set below, once we know there is an icon.
        os.environ["QT_MAC_DISABLE_FOREGROUND_APPLICATION_TRANSFORM"] = "1"
    if config.FROZEN:  # opened from Finder, what it prints would be lost (Ayuda > Abrir registros)
        logs.redirect_output(config.LOG_FILE)
    claude_home.prepare()  # before the window and any use of the SDK: Estrela's own folder, chats and login

    app = QApplication(sys.argv)
    if config.FROZEN:
        # PyInstaller points Qt at the app's plugins with variables that Claude's commands would inherit.
        QCoreApplication.libraryPaths()  # read them first
        for variable in ("QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            os.environ.pop(variable, None)
    app.setDesktopFileName(config.APP_ID)  # Wayland app_id, matched by the KWin rule
    app.setApplicationName("Estrela")
    fonts.load()  # family and size from Plasma settings
    app.setFont(fonts.ui())
    assets = write_file_assets(config.CACHE_DIR)
    style.install(app, assets["chevron"])

    from claude_panel.ui.window import MainWindow  # after QApplication exists

    if mac:
        server = single_instance.InstanceServer(single_instance.SERVER_NAME, app)
    misplaced = False
    if mac and config.APP_BUNDLE:  # the packaged app: no install script did this
        from claude_panel.system import bundle, first_run

        misplaced = bundle.is_misplaced(config.APP_BUNDLE)
        first_run.setup(config.APP_BUNDLE, misplaced)  # before the window reads the preferences
    window = MainWindow()
    if mac:
        from claude_panel.system import macos

        macos.set_dock_icon(window.tray is None)
        app.setQuitOnLastWindowClosed(window.tray is None)  # hidden is not closed
        app.aboutToQuit.connect(window.shutdown)  # a hidden window gets no close event
        server.toggle_requested.connect(window.toggle_window)
        macos.on_reopen(window.reopen)  # opening the .app again
        if not (hidden and window.tray):  # without an icon, a hidden window could never be reached
            window.show_window()
            if misplaced:
                window.show_move_notice()
    else:
        from claude_panel.system import desktop, window_backend

        backend = window_backend.backend()
        backend.start(app, window.window_dbus)  # which window is in front, for Claude
        app.aboutToQuit.connect(window.shutdown)  # «Salir» in the tray menu: no close event comes
        if backend.kind == desktop.KDE:
            if hidden:  # a minimized window is still one Meta+C and the tray «Abrir» bring back
                window.showMinimized()
            else:
                window.show()
        else:  # hiding is hide() here: with an icon to bring it back, hidden is not closed
            app.setQuitOnLastWindowClosed(window.tray is None)
            if not hidden:
                window.show_window()
    sys.exit(app.exec())
