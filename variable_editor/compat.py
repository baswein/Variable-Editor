"""Compatibility helpers for PyQt5 (QGIS 3.x) and PyQt6 (QGIS 4.x)."""

from qgis.PyQt import QtCore, QtGui, QtWidgets, sip

try:
    QAction = QtGui.QAction
except AttributeError:
    QAction = QtWidgets.QAction


def is_deleted(obj) -> bool:
    """Return True if a Qt/SIP-wrapped C++ object has been deleted."""
    if obj is None:
        return True
    try:
        return bool(sip.isdeleted(obj))
    except Exception:
        return False


def is_null_variant(value) -> bool:
    """Return True if value represents a Qt null QVariant or None."""
    if value is None:
        return True
    if hasattr(value, "isNull") and callable(value.isNull):
        try:
            # QDate/QDateTime also have isNull(), treat null Qt objects as empty
            return bool(value.isNull())
        except Exception:
            return False
    return False
