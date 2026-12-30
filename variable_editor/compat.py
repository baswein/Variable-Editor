"""Compatibility helpers for PyQt5 (QGIS 3.x) and PyQt6 (QGIS 4.x)."""

from __future__ import annotations

from typing import Any

from qgis.core import NULL
from qgis.PyQt import QtGui, QtWidgets, sip

try:
    QAction = QtGui.QAction
except AttributeError:
    QAction = QtWidgets.QAction


def qt_enum(owner: Any, group_name: str, member_name: str) -> Any:
    """Resolve scoped (PyQt6) or unscoped (PyQt5) enum members uniformly."""
    group = getattr(owner, group_name, None)
    if group is not None and hasattr(group, member_name):
        return getattr(group, member_name)
    return getattr(owner, member_name)


def exec_modal(widget: Any, *args: Any) -> Any:
    """Run exec() on PyQt6 or exec_() on older PyQt5 bindings."""
    if hasattr(widget, "exec"):
        return widget.exec(*args)
    return widget.exec_(*args)


def is_deleted(obj: Any) -> bool:
    """Return True if a Qt/SIP-wrapped C++ object has been deleted."""
    if obj is None:
        return True
    try:
        return bool(sip.isdeleted(obj))
    except (TypeError, RuntimeError):
        return True


def is_null_variant(value: Any) -> bool:
    """Return True if value represents None, QGIS NULL, or a null Qt value."""
    if value is None or value == NULL:
        return True
    if hasattr(value, "isNull") and callable(value.isNull):
        try:
            return bool(value.isNull())
        except (TypeError, RuntimeError):
            return False
    return False
