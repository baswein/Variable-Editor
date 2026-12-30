"""Icon and palette helpers using QGIS theme icons without pyrcc."""

from __future__ import annotations

import os

from qgis.PyQt.QtCore import QByteArray, QSize, Qt
from qgis.PyQt.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from qgis.PyQt.QtWidgets import QApplication
from qgis.core import QgsApplication

from ..compat import qt_enum

try:
    from qgis.PyQt.QtSvg import QSvgRenderer
except ImportError:  # pragma: no cover
    QSvgRenderer = None


_PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCK_ICON_SIZE = QSize(16, 16)


def plugin_icon() -> QIcon:
    """Return the main plugin icon."""
    path = os.path.join(_PLUGIN_DIR, "icon.svg")
    if os.path.exists(path):
        return QIcon(path)
    return QIcon()


def svg_icon(svg_markup: str, size: int = 16) -> QIcon:
    """Render inline SVG markup into a QIcon."""
    if QSvgRenderer is None:
        return QIcon()
    renderer = QSvgRenderer(QByteArray(svg_markup.encode("utf-8")))
    pixmap = QPixmap(QSize(size, size))
    pixmap.fill(qt_enum(Qt, "GlobalColor", "transparent"))
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return QIcon(pixmap)


def theme_icon(theme_name: str, fallback_svg: str = "") -> QIcon:
    """Return a QGIS theme icon if available, otherwise render fallback SVG."""
    icon = QgsApplication.getThemeIcon(theme_name)
    if not icon.isNull():
        return icon
    if fallback_svg:
        return svg_icon(fallback_svg)
    return QIcon()


def is_dark_palette() -> bool:
    """Return True when the active Qt palette uses a dark base background."""
    app = QApplication.instance()
    if app is None:
        return False
    return app.palette().color(qt_enum(QPalette, "ColorRole", "Base")).lightness() < 128


def group_row_background() -> QColor:
    """Return a palette-derived background color for scope group headers."""
    app = QApplication.instance()
    if app is None:
        return QColor("#e2e8f0")
    win = app.palette().color(qt_enum(QPalette, "ColorRole", "Window"))
    return win.lighter(118) if is_dark_palette() else win.darker(108)


def status_colors(kind: str) -> tuple[QColor | None, QColor | None]:
    """Return (foreground, background) QColors tuned for light and dark palettes."""
    dark = is_dark_palette()
    if kind == "changed_group":
        return (
            QColor("#fcd34d") if dark else QColor("#92400e"),
            QColor(245, 158, 11, 80),
        )
    if kind == "error_group":
        return (
            QColor("#fca5a5") if dark else QColor("#991b1b"),
            QColor(239, 68, 68, 80),
        )
    if kind == "changed":
        return (
            QColor("#fcd34d") if dark else QColor("#92400e"),
            QColor(245, 158, 11, 50),
        )
    if kind == "error":
        return (
            QColor("#fca5a5") if dark else QColor("#991b1b"),
            QColor(239, 68, 68, 50),
        )
    if kind == "success":
        return (
            QColor("#6ee7b7") if dark else QColor("#065f46"),
            None,
        )
    return None, None


def muted_text_color() -> QColor:
    """Return a theme-aware muted text color with readable contrast."""
    app = QApplication.instance()
    if app is not None:
        pal = app.palette()
        return pal.color(qt_enum(QPalette, "ColorRole", "PlaceholderText"))
    return QColor("#6b7280")


def info_banner_stylesheet() -> str:
    """Return a palette-compatible info banner stylesheet."""
    return (
        "QLabel { background-color: rgba(59, 130, 246, 0.14); "
        "border: 1px solid rgba(59, 130, 246, 0.45); "
        "border-radius: 4px; padding: 6px 8px; }"
    )


EXPRESSION_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
    '<text x="2" y="13" font-family="serif" font-style="italic" '
    'font-weight="bold" font-size="13" fill="#2b5b84">ε</text></svg>'
)

CHANGED_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
    '<circle cx="8" cy="8" r="6.5" fill="#f59e0b" stroke="#b45309" stroke-width="1"/>'
    '<rect x="7.2" y="4" width="1.6" height="5" rx="0.8" fill="#ffffff"/>'
    '<circle cx="8" cy="11.5" r="1" fill="#ffffff"/></svg>'
)

ERROR_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
    '<circle cx="8" cy="8" r="6.5" fill="#ef4444" stroke="#991b1b" stroke-width="1"/>'
    '<path d="M5.5 5.5 L10.5 10.5 M10.5 5.5 L5.5 10.5" stroke="#ffffff" '
    'stroke-width="1.6" stroke-linecap="round"/></svg>'
)

OK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
    '<circle cx="8" cy="8" r="6.5" fill="#10b981" stroke="#047857" stroke-width="1"/>'
    '<path d="M4.8 8.2 L7.1 10.5 L11.3 5.8" fill="none" stroke="#ffffff" '
    'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

OVERRIDE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
    '<path d="M8 2 L8 11 M4.5 7.5 L8 11 L11.5 7.5" fill="none" stroke="#2563eb" '
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>'
    '<line x1="3" y1="13.5" x2="13" y2="13.5" stroke="#2563eb" '
    'stroke-width="1.8" stroke-linecap="round"/></svg>'
)
