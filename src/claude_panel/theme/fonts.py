"""Fonts that follow the system settings (Plasma's on KDE).

Family and base size come from the desktop's font settings. Sizes in the code are
written for a 10 pt base and scale proportionally, so a user who picks 12 pt there
gets everything 20 % larger. Call `load()` once after QApplication exists.
"""

from PySide6.QtGui import QFont, QFontDatabase

BASE_PT = 10.0

_ui = "sans-serif"
_mono = "monospace"
_scale = 1.0


def usable_family(name: str, fallback: str) -> str:
    """A family that can be looked up by name, in a QFont and in the stylesheet.

    macOS returns its private system families (`.AppleSystemUIFont`, `.SF NS Text`) for the system font. Qt paints
    with them, but they are not in the list of installed families: a QSS rule or a QFont that asks for one by name
    can end up in another font (or be ignored). With those, the generic family stays, and Qt maps it to the same
    system font.
    """
    name = (name or "").strip()
    return fallback if not name or name.startswith(".") else name


def load() -> None:
    """Read the system general and fixed-width fonts (everything, titles included, uses them)."""
    global _ui, _mono, _scale
    general = QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont)
    fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    _ui = usable_family(general.family(), "sans-serif")
    _mono = usable_family(fixed.family(), "monospace")
    _scale = scale_for(general.pointSizeF())


def scale_for(system_pt: float) -> float:
    """Scale factor for a system base size; unknown sizes keep 1.0, extremes are clamped."""
    if system_pt <= 0:
        return 1.0
    return min(max(system_pt / BASE_PT, 0.7), 2.0)


def pt(size: float) -> float:
    """A size written for the 10 pt base, scaled to the system base."""
    return round(size * _scale, 1)


def ui_family() -> str:
    return _ui


def mono_family() -> str:
    return _mono


def _font(family: str, size: float, weight: QFont.Weight) -> QFont:
    font = QFont(family)
    font.setPointSizeF(pt(size))
    font.setWeight(weight)
    return font


def ui(size: float = BASE_PT, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    return _font(_ui, size, weight)


def mono(size: float = 9) -> QFont:
    return _font(_mono, size, QFont.Weight.Normal)
