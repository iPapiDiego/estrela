"""Message composer: attachments, text box, + menu, model/effort, permission mode and send button."""

from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QActionGroup, QImage, QKeyEvent, QPixmap, QTextOption
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QSizePolicy,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from claude_panel.config import DEFAULT_PERMISSION_MODE, PERMISSION_MODES
from claude_panel.core import providers
from claude_panel.core.images import PreparedImage, prepare_image
from claude_panel.theme import palette
from claude_panel.theme.icons import icon
from claude_panel.theme.palette import DISABLED, TEXT, mode_color
from claude_panel.ui.components.controls_layout import ControlsLayout
from claude_panel.ui.components.elided_combo import ElidedCombo
from claude_panel.ui.helpers import icon_button, rounded


class MessageInput(QTextEdit):
    """Enter sends, Shift+Enter breaks the line; pasted/dropped images go to `image_added`."""

    submit = Signal()
    image_added = Signal(QImage)
    image_refused = Signal()  # an image was pasted or dropped and the model does not see images

    images_allowed = True

    def _is_image_file(self, url) -> bool:
        return url.isLocalFile() and not QImage(url.toLocalFile()).isNull()

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.submit.emit()
            return
        super().keyPressEvent(e)

    def canInsertFromMimeData(self, source):
        return source.hasImage() or source.hasUrls() or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if not self.images_allowed and (source.hasImage() or any(self._is_image_file(u) for u in source.urls())):
            self.image_refused.emit()  # nothing is attached; text that came with it is not inserted either
            return
        if source.hasImage():
            self.image_added.emit(QImage(source.imageData()))
            return
        if source.hasUrls():
            found = False
            for url in source.urls():
                if url.isLocalFile():
                    img = QImage(url.toLocalFile())
                    if not img.isNull():
                        self.image_added.emit(img)
                        found = True
            if found:
                return
        if source.hasText():
            self.insertPlainText(source.text())


class AttachmentStrip(QWidget):
    """Thumbnails of images waiting to be sent, each with an ✕."""

    changed = Signal()

    def __init__(self):
        super().__init__()
        self._items: list[tuple[PreparedImage, QWidget]] = []
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 2, 0, 2)
        self._lay.setSpacing(8)
        self._lay.addStretch()
        self.hide()

    def __len__(self):
        return len(self._items)

    def add(self, image: PreparedImage) -> None:
        tile = QWidget()
        tile.setFixedSize(62, 62)
        pic = QLabel(tile)
        thumb = QPixmap.fromImage(image.thumbnail)
        pic.setPixmap(
            rounded(thumb.scaled(56, 56, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation).copy(0, 0, 56, 56), 9)
        )
        pic.setGeometry(0, 6, 56, 56)
        remove = QToolButton(tile)
        remove.setIcon(icon("close", palette.LIGHT_ON_ACCENT, 10, 2.6))
        remove.setIconSize(QSize(10, 10))
        remove.setGeometry(44, 0, 18, 18)
        remove.setCursor(Qt.PointingHandCursor)
        remove.setStyleSheet(
            f"QToolButton{{background:{palette.ATTACHMENT};border:none;border-radius:9px;}}"
            f"QToolButton:hover{{background:{palette.ATTACHMENT_DANGER};}}"
        )
        entry = (image, tile)
        remove.clicked.connect(lambda: self._remove(entry))
        self._items.append(entry)
        self._lay.insertWidget(self._lay.count() - 1, tile)
        self.show()
        self.changed.emit()

    def _remove(self, entry) -> None:
        self._items.remove(entry)
        entry[1].deleteLater()
        self.setVisible(bool(self._items))
        self.changed.emit()

    def take(self) -> list[PreparedImage]:
        images = [img for img, _ in self._items]
        for _, tile in self._items:
            tile.deleteLater()
        self._items.clear()
        self.hide()
        self.changed.emit()
        return images


class CompactCombo(ElidedCombo):
    """Combo as wide as the selected text (not the longest item); if the row is too narrow it shrinks down to its
    minimum and elides the text, with the full text in the tooltip.

    The minimum is `MIN_WIDTH`, or, with `keeps`, the first `keeps` characters of the selected text and «…»."""

    MIN_WIDTH = 72
    popup_closed = Signal()  # the list was closed, by a choice or without one

    def __init__(self, keeps: int = 0):
        super().__init__()
        self._keeps = keeps
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.currentIndexChanged.connect(lambda _i: self.updateGeometry())

    def sizeHint(self):
        return QSize(
            self.fontMetrics().horizontalAdvance(self.currentText()) + self.CHROME, super().sizeHint().height()
        )

    def minimumSizeHint(self):
        width = self.MIN_WIDTH
        if self._keeps:
            text = self.currentText()
            if len(text) > self._keeps:
                text = text[: self._keeps].rstrip() + "…"
            width = self._width_of(text) + self.CHROME
        return QSize(min(width, self.sizeHint().width()), super().minimumSizeHint().height())

    def showPopup(self) -> None:
        super().showPopup()
        self.view().window().installEventFilter(self)  # a click outside hides it without calling hidePopup

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Hide:  # only the window of the list has this filter
            self.popup_closed.emit()
        return super().eventFilter(watched, event)

    def select_data(self, value, quiet: bool = False) -> None:
        if quiet:
            self.blockSignals(True)
        self.setCurrentIndex(max(0, self.findData(value)))
        if quiet:
            self.blockSignals(False)
        self.updateGeometry()  # with the signals blocked, nothing else tells the row nor the tooltip
        self._update_tip()


EFFORT_TIP = (
    "Esfuerzo: cuánto piensa el modelo antes de responder.\n"
    "Más esfuerzo = mejores respuestas, pero más lento y gasta más cupo."
)


class Composer(QWidget):
    submitted = Signal(str, list)  # text, [PreparedImage]
    stop_requested = Signal()
    capture_requested = Signal()
    model_changed = Signal(str)
    effort_changed = Signal(str)
    mode_changed = Signal(str)  # permission mode chosen by the user
    image_blocked = Signal(str)  # an image was refused (model without vision): the reason, for the window to say
    vision_changed = Signal(bool, str)  # the model sees images or not (now), and why not
    models_refreshed = Signal(object)  # the Provider whose newer list is now shown (refresh_models)
    model_retired = Signal(str, str)  # the chosen model is not in the newer list: its label, the one shown now
    model_recovered = Signal(str)  # the model the user wanted is offered again and is the one shown now: its id

    def __init__(
        self,
        model: str,
        effort: str,
        mode: str = DEFAULT_PERMISSION_MODE,
        provider: providers.Provider = providers.CLAUDE,
    ):
        super().__init__()
        self.busy = False
        self.provider = provider
        self._effort = effort  # the one the user chose: shown again when the model takes it
        self._waiting: providers.Provider | None = None  # a newer list that is not shown yet
        self.permission_mode = mode
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 4, 12, 12)
        box = QFrame()
        box.setObjectName("composer")
        col = QVBoxLayout(box)
        col.setContentsMargins(12, 10, 10, 8)
        col.setSpacing(4)

        self.attachments = AttachmentStrip()
        self.attachments.changed.connect(self._update_send)
        col.addWidget(self.attachments)
        self.input = MessageInput()
        self.input.setObjectName("input")
        self.input.setPlaceholderText("Pregúntale a Estrela…")
        self.input.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.input.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.input.submit.connect(self.submit)
        self.input.image_added.connect(self.add_image)
        self.input.image_refused.connect(lambda: self.image_blocked.emit(self.no_images_reason()))
        self.input.document().contentsChanged.connect(self._fit_height)
        self.input.textChanged.connect(self._update_send)
        col.addWidget(self.input)

        attach = icon_button("plus", "Adjuntar", "attach", 16)
        menu = QMenu(attach)
        menu.setToolTipsVisible(True)  # the reason an item is off is in its tooltip
        self._upload = menu.addAction(icon("image", TEXT, 16), "Subir imagen…", self.pick_images)
        self._capture = menu.addAction(
            icon("camera", TEXT, 16), "Capturar zona de la pantalla", self.capture_requested.emit
        )
        menu.addSeparator()
        menu.addAction("También: Ctrl+V o arrastrar").setEnabled(False)
        attach.setMenu(menu)
        attach.setPopupMode(QToolButton.InstantPopup)

        self.model = CompactCombo(keeps=8)  # «GPT-6.2…» at its narrowest; the effort gives way before it does
        self.model.setToolTip("Modelo")
        self.effort = CompactCombo()
        self.effort.setToolTip(EFFORT_TIP)
        self.model.currentIndexChanged.connect(lambda _i: self._fill_efforts())  # before the window is told
        self.model.currentIndexChanged.connect(lambda _i: self._model_picked())
        self.effort.currentIndexChanged.connect(lambda _i: self._effort_picked())
        for combo in (self.model, self.effort):
            combo.popup_closed.connect(self._apply_models, Qt.QueuedConnection)  # after the choice made in it

        self.mode = QToolButton()
        self.mode.setObjectName("attach")
        self.mode.setIconSize(QSize(16, 16))
        self.mode.setCursor(Qt.PointingHandCursor)
        self.mode.setPopupMode(QToolButton.InstantPopup)
        mode_menu = QMenu(self.mode)
        mode_menu.setToolTipsVisible(True)
        self._mode_actions = QActionGroup(self.mode)
        for label, value, explanation in PERMISSION_MODES:
            action = mode_menu.addAction(icon("lock", mode_color(value), 16), label)
            action.setCheckable(True)
            action.setData(value)
            action.setToolTip(explanation)
            self._mode_actions.addAction(action)
        self._mode_actions.triggered.connect(self._mode_picked)
        self.mode.setMenu(mode_menu)
        self.set_provider(provider, model, effort)
        self.model.currentIndexChanged.connect(lambda _i: self._update_vision())  # a model change is immediate

        self.send = QToolButton()
        self.send.setObjectName("send")
        self.send.setFixedSize(32, 32)
        self.send.setIconSize(QSize(17, 17))
        self.send.setCursor(Qt.PointingHandCursor)
        self.send.clicked.connect(lambda: self.stop_requested.emit() if self._shows_stop() else self.submit())

        # One row: «+», model, effort, lock and send; in a narrow row the effort is cut first and then the model. Only
        # if not even their minimums fit (a very large font) the model and the effort go on a row of their own.
        self.controls = ControlsLayout(attach, self.model, self.effort, self.mode, self.send)
        col.addLayout(self.controls)
        outer.addWidget(box)
        self.set_busy(False)
        self.set_mode(mode)
        self._fit_height()

    # ------------------------------------------------------------ public
    def set_busy(self, busy: bool) -> None:
        """While Claude works you can still write and attach: messages are queued."""
        self.busy = busy
        self._update_placeholder()
        self._update_send()
        self.model.setEnabled(not busy)
        self.effort.setEnabled(not busy)
        self.mode.setEnabled(not busy)
        self._apply_models()

    def set_provider(self, provider: providers.Provider, model: str, effort: str, preferred: str | None = None) -> None:
        """Fill the model and effort lists from the provider (without telling anybody: the window knows).

        Only what the provider can do is offered: «Auto» is hidden if its classifier does not work there.
        `preferred`: the model the user chose there; if this list lacks it, it comes back with a newer one.
        """
        self.provider = provider
        self._effort, self._waiting = effort, None
        self.missing = preferred if preferred and preferred not in provider.model_ids() else None
        self._fill(provider.valid_model(model))
        for action in self._mode_actions.actions():
            if action.data() == "auto":
                action.setVisible(provider.auto_mode)
        self.effort.setToolTip(EFFORT_TIP + (f"\n{provider.effort_note}" if provider.effort_note else ""))
        self._update_placeholder()
        self._update_vision()
        if hasattr(self, "send"):  # not during __init__: the button is created after the first set_provider
            self._update_send()

    def refresh_models(self, provider: providers.Provider) -> None:
        """A newer list of the models of the provider shown. It keeps the chosen one and does not say that anything
        changed; with a list open or an answer under way it waits for them to end."""
        if provider.id == self.provider.id:
            self._waiting = provider
            self._apply_models()

    def show_model(self, model: str) -> None:
        """Put the selector back on `model` (a change that failed), with its efforts, without telling anybody."""
        self.model.select_data(model, quiet=True)
        self._fill_efforts()

    def capabilities(self) -> providers.Capabilities:
        """What the shown provider can do with the chosen model."""
        return providers.capabilities(self.provider, self.model.currentData())

    def vision_state(self) -> tuple[bool, str]:
        sees = self.capabilities().images
        return sees, "" if sees else f"{self.no_images_reason()} Cambia de modelo para usar imágenes."

    def no_images_reason(self) -> str:
        return f"{self.provider.name} · {self.model.currentText()} no ve imágenes."

    def _update_placeholder(self) -> None:
        self.input.setPlaceholderText(
            "Escribe otro mensaje (se envía al terminar)…" if self.busy else "Pregúntale a Estrela…"
        )

    def _update_vision(self) -> None:
        """Turn off everything that needs images when the model does not see them (with the reason as tooltip)."""
        sees, reason = self.vision_state()
        self.input.images_allowed = sees
        for action, name in ((self._upload, "image"), (self._capture, "camera")):
            action.setEnabled(sees)
            action.setToolTip(reason)
            action.setIcon(icon(name, TEXT if sees else DISABLED, 16))  # off: dim icon and dim text (the stylesheet)
        self.vision_changed.emit(sees, reason)

    def set_mode(self, mode: str) -> None:
        """Show a permission mode (does not emit `mode_changed`)."""
        self.permission_mode = mode
        label, explanation = next(((lbl, exp) for lbl, val, exp in PERMISSION_MODES if val == mode), (mode, ""))
        for action in self._mode_actions.actions():
            action.setChecked(action.data() == mode)
            font = action.font()
            font.setBold(action.data() == mode)  # the lock icons hide the check mark
            action.setFont(font)
        color = mode_color(mode)
        self.mode.setIcon(icon("lock", color, 16))
        self.mode.setToolTip(f"Permisos: {label}\n{explanation}")

    def add_image(self, img: QImage) -> None:
        if not self.capabilities().images:
            self.image_blocked.emit(self.no_images_reason())
            return
        prepared = prepare_image(img)
        if prepared:
            self.attachments.add(prepared)
        self.input.setFocus()

    def pick_images(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Adjuntar imágenes", str(Path.home() / "Imágenes"), "Imágenes (*.png *.jpg *.jpeg *.webp *.gif *.bmp)"
        )
        for p in paths:
            self.add_image(QImage(p))

    def submit(self) -> None:
        text = self.input.toPlainText().strip()
        if not text and not len(self.attachments):
            return
        if len(self.attachments) and not self.capabilities().images:  # attached before the model was changed
            self.image_blocked.emit(f"{self.no_images_reason()} Quita las imágenes adjuntas o cambia de modelo.")
            return  # nothing is sent and nothing is lost: the draft stays as it is
        images = self.attachments.take()
        self.input.clear()
        self.submitted.emit(text, images)

    def restore(self, text: str, images: list[PreparedImage]) -> None:
        """Put a draft back as it was (a message that could not be sent): the text and the attached images."""
        self.input.setPlainText(text)
        for prepared in images:
            self.attachments.add(prepared)
        self.input.setFocus()

    def focus(self) -> None:
        self.input.setFocus()

    def has_draft(self) -> bool:
        """Something written or attached and not sent yet."""
        return bool(self.input.toPlainText().strip()) or bool(len(self.attachments))

    # ------------------------------------------------------------ private
    def _fill(self, model: str) -> None:
        """The lists of `self.provider` with `model` chosen; nobody is told."""
        self.model.blockSignals(True)
        self.model.clear()
        for label, value in self.provider.models:
            self.model.addItem(label, value)
        self.model.select_data(model)
        self.model.blockSignals(False)
        self._fill_efforts()

    def _fill_efforts(self) -> None:
        """The efforts the chosen model takes, with the user's one if it is among them."""
        model = self.model.currentData()
        self.effort.blockSignals(True)
        self.effort.clear()
        for label, value in self.provider.efforts_for(model):
            self.effort.addItem(f"Esfuerzo {label.lower()}", value)
        self.effort.select_data(self.provider.valid_effort(self._effort, model))
        self.effort.blockSignals(False)

    def _model_picked(self) -> None:
        self.missing = None  # what the user picks now wins over the one that was not offered
        self.model_changed.emit(self.model.currentData())

    def _effort_picked(self) -> None:
        self._effort = self.effort.currentData()
        self.effort_changed.emit(self._effort)

    def _apply_models(self) -> None:
        provider = self._waiting
        if provider is None or self.busy or self.model.view().isVisible() or self.effort.view().isVisible():
            return
        self._waiting = None
        if provider == self.provider:
            return
        chosen, label = self.model.currentData(), self.model.currentText()
        self.provider = provider
        back = self.missing if self.missing in provider.model_ids() else None
        self._fill(back or provider.valid_model(chosen))
        self.models_refreshed.emit(provider)
        if back:
            self.missing = None
            self.model_recovered.emit(back)
        elif self.model.currentData() != chosen:
            self.missing = self.missing or chosen
            self.model_retired.emit(label, self.model.currentData())
        self._update_vision()

    def _shows_stop(self) -> bool:
        """Busy and nothing written: the button stops Claude. With a draft it queues it."""
        return self.busy and not self.has_draft()

    def _update_send(self) -> None:
        stop = self._shows_stop()
        self.send.setIcon(
            icon("stop", palette.LIGHT_ON_ACCENT, 17) if stop else icon("send", palette.on_accent(), 17, 2.4)
        )
        self.send.setProperty("stop", stop)
        self.send.style().unpolish(self.send)
        self.send.style().polish(self.send)
        if stop:
            tip = "Detener (Esc)"
        elif self.busy:
            tip = "Poner en cola: se envía cuando Estrela termine (Enter)"
        else:
            tip = "Enviar (Enter) · Shift+Enter = salto de línea"
        self.send.setToolTip(tip)

    def _mode_picked(self, action) -> None:
        mode = action.data()
        previous = self.permission_mode
        self.set_mode(previous)  # the window confirms and calls set_mode()
        if mode != previous:
            self.mode_changed.emit(mode)

    def _fit_height(self) -> None:
        """Grow with the text up to 7 lines."""
        doc_h = self.input.document().size().height()
        line = self.input.fontMetrics().lineSpacing()
        self.input.setFixedHeight(int(min(max(doc_h + 6, line * 1.6 + 6), line * 7)))
