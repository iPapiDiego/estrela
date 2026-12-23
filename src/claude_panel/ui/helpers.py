"""Small UI helpers shared by components."""

import re

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import (
    QFontDatabase,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPixmap,
    QTextDocument,
)
from PySide6.QtWidgets import QLabel, QToolButton

from claude_panel.core.text import strip_soft_breaks
from claude_panel.theme import fonts, palette
from claude_panel.theme.icons import hover_icon, icon
from claude_panel.theme.palette import CODE_BG, CODE_TEXT, MUTED, TEXT


def icon_button(
    name: str, tooltip: str, object_name: str = "icon", size: int = 18, normal: str = MUTED, hover: str = TEXT
) -> QToolButton:
    b = QToolButton()
    b.setObjectName(object_name)
    b.setIcon(hover_icon(name, normal, hover, size))
    b.setIconSize(QSize(size, size))
    b.setToolTip(tooltip)
    b.setCursor(Qt.PointingHandCursor)
    b.setAutoRaise(True)
    return b


class AccentIcon(QLabel):
    """A small icon of the palette in the accent of Estrela."""

    def __init__(self, name: str, size: int = 16):
        super().__init__()
        self.setPixmap(icon(name, palette.ACCENT, size).pixmap(size, size))


def clear_layout(layout) -> None:
    """Take every widget out of a layout NOW: `deleteLater` alone leaves it drawn, loose, until the event loop runs."""
    while layout.count():
        widget = layout.takeAt(0).widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


def rounded(px: QPixmap, radius: float) -> QPixmap:
    out = QPixmap(px.size())
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, px.width(), px.height()), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, px)
    painter.end()
    return out


def copy_text(text: str) -> None:
    QGuiApplication.clipboard().setText(strip_soft_breaks(text))


class SoftLabel(QLabel):
    """A selectable text with `soft_breaks`: Ctrl+C copies the selection without the invisible break points."""

    def keyPressEvent(self, event) -> None:
        if event.matches(QKeySequence.Copy) and self.hasSelectedText():
            copy_text(self.selectedText())
        else:
            super().keyPressEvent(event)


def markdown_to_html(md: str, color: str = TEXT) -> str:
    """Markdown -> Qt rich text, with code on a dark background in a mono font."""
    return wrap_html(markdown_body(md), color)


def wrap_html(body: str, color: str = TEXT) -> str:
    return f'<div style="color:{color}; line-height:140%;">{body}</div>'


_document: QTextDocument | None = None


def _markdown_document() -> QTextDocument:
    """One `QTextDocument` for every conversion. Making a new one per call (33 times a second while an answer is typed)
    was what crashed natively (SIGSEGV in PySide's `retrieveMetaObject`, intermittent, Python 3.13 + PySide6 6.12 of
    PyPI): a Qt object made from Python inside a timer slot. Only the main thread converts, so sharing is safe."""
    global _document
    if _document is None:
        _document = QTextDocument()
    return _document


def markdown_body(md: str) -> str:
    """The HTML of `markdown_to_html` without its wrapper: pieces of one text are joined and wrapped once, so the
    margins between them collapse as in a single render (a wrapper per piece would add them)."""
    doc = _markdown_document()
    doc.setMarkdown(md or "")
    html = doc.toHtml()
    doc.clear()  # the text of the last call does not stay in memory
    html = html[html.find("<body") :]
    html = re.sub(r"<body[^>]*>", "", html).replace("</body></html>", "")
    # Qt emits one <pre> per code line. QLabel ignores <pre> backgrounds, and a <pre> per line cannot
    # wrap, so merge each run of them into a single wrapping <pre> inside one one-cell table.
    html = _CODE_RUN.sub(_code_box, html)
    code_style = f"font-family:'{fonts.mono_family()}'; font-size:{fonts.pt(9)}pt; color:{CODE_TEXT};"
    # Qt marks code with the system fixed font; older/other setups use a "*Mono*" family.
    fixed = re.escape(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family())
    html = re.sub(rf"font-family:'(?:{fixed}|[^']*mono[^']*)';", code_style, html, flags=re.I)
    return html


_CODE_LINE = r"<pre([^>]*)>(.*?)</pre>"
_CODE_RUN = re.compile(rf"{_CODE_LINE}(?:\s*{_CODE_LINE})*", re.S)
_CODE_LINE_RE = re.compile(_CODE_LINE, re.S)


def _code_box(run: re.Match) -> str:
    lines = []
    for line in _CODE_LINE_RE.finditer(run.group(0)):
        attrs, inner = line.groups()
        # Qt writes a blank line as <pre style="-qt-paragraph-type:empty"><br /></pre>
        lines.append("" if "-qt-paragraph-type:empty" in attrs else inner)
    return (
        f'<table width="100%" cellpadding="8" cellspacing="0" style="background-color:{CODE_BG}; '
        'margin-top:4px; margin-bottom:4px;"><tr><td>'
        f'<pre style="margin:0; white-space:pre-wrap;">{"<br />".join(lines)}</pre>'
        "</td></tr></table>"
    )


# What closes a rendered text after its last character: the closing tags, and a rule that is its last block. With the
# spaces at the end of a line of code (not its indent): Qt lets them hang past the edge, but not if the cursor follows.
_TAIL = re.compile(r"(?:(?<=[^\s>])[ \t]+)?(?:</[a-z0-9]+>\s*|<hr\s*/?>\s*)+$")
# The line Qt keeps for an empty paragraph (a box being opened, before a rule) is a <br /> in a block marked empty: a
# cursor after it is not seen (it falls on a second line with no height), so it takes the place of both.
_EMPTY_LINE = re.compile(r'(<p style=")-qt-paragraph-type:empty;([^>]*>)<br />$')


def caret_mark(color: str) -> str:
    """The typing cursor «▍» as inline HTML that takes no room, so it never changes where the lines break.

    The bar is text: with its width, a line that was nearly full split in two while it was typed, and everything below
    jumped a line when it went back. Qt reads a letter spacing in `em` as a share of the glyph's own advance, and
    -0.999em leaves a thousandth of it (1/64 px) in any font: the bar is still drawn where the text ends. -1em is no
    good (Qt takes 0 % as «no spacing»), and more than the advance would narrow the columns of a table."""
    return f'<span style="color:{color}; letter-spacing:-0.999em;">▍</span>'


def with_caret(html: str, caret: str) -> str:
    """Put `caret` (inline HTML) right after the last thing written: inside its last block and span (the code of a
    box, the cell of a table, a nested item), never on a line of its own, and in the font of that text."""
    tail = _TAIL.search(html)
    i = tail.start() if tail else len(html)
    return _EMPTY_LINE.sub(r"\1\2", html[:i]) + caret + html[i:]


def no_window_drag(widget) -> None:
    """Styles like Kvantum (x11drag=all) or Breeze move the window when you drag any empty
    spot. The panel moves only from its header: opt out with the standard KDE property."""
    from PySide6.QtWidgets import QWidget

    for w in (widget, *widget.findChildren(QWidget)):
        w.setProperty("_kde_no_window_grab", True)
