"""Table and proxy models for displaying and filtering resolved QGIS variables."""

from __future__ import annotations

from typing import Any, Optional

from qgis.PyQt.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QColor, QFont

from ..core.engine import CheckStatus, VariableEntry
from .icons import (
    CHANGED_SVG,
    ERROR_SVG,
    EXPRESSION_SVG,
    OK_SVG,
    OVERRIDE_SVG,
    theme_icon,
)


class VariableTableModel(QAbstractTableModel):
    """Table model backed by a list of VariableEntry objects."""

    COL_NAME = 0
    COL_VALUE = 1
    COL_LEVEL = 2
    COL_EXPRESSION = 3
    COL_STATUS = 4

    HEADERS = ("Variable", "Value", "Level", "Expression", "Status")

    valueEdited = pyqtSignal(str, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._entries: list[VariableEntry] = []
        self._icon_expr = theme_icon("mIconExpression.svg", EXPRESSION_SVG)
        self._icon_changed = theme_icon("mIconWarning.svg", CHANGED_SVG)
        self._icon_error = theme_icon("mIconCritical.svg", ERROR_SVG)
        self._icon_ok = theme_icon("mIconSuccess.svg", OK_SVG)
        self._icon_override = theme_icon("mActionArrowDown.svg", OVERRIDE_SVG)

    def set_entries(self, entries: list[VariableEntry]) -> None:
        self.beginResetModel()
        self._entries = list(entries)
        self.endResetModel()

    def entry_at(self, row: int) -> Optional[VariableEntry]:
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def entries(self) -> list[VariableEntry]:
        return list(self._entries)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self.HEADERS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
            and 0 <= section < len(self.HEADERS)
        ):
            return self.HEADERS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        entry = self.entry_at(index.row())
        if (
            entry is not None
            and index.column() == self.COL_VALUE
            and entry.defined_in_target
            and not entry.is_read_only
            and not entry.is_expression
        ):
            base |= Qt.ItemFlag.ItemIsEditable
        return base

    def setData(
        self,
        index: QModelIndex,
        value: Any,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if (
            not index.isValid()
            or role != Qt.ItemDataRole.EditRole
            or index.column() != self.COL_VALUE
        ):
            return False
        entry = self.entry_at(index.row())
        if (
            entry is None
            or not entry.defined_in_target
            or entry.is_read_only
            or entry.is_expression
        ):
            return False
        new_val = "" if value is None else str(value)
        if new_val != entry.effective_value:
            self.valueEdited.emit(entry.name, new_val)
        return True

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        entry = self.entry_at(index.row())
        if entry is None:
            return None
        col = index.column()

        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            if col == self.COL_NAME:
                return entry.name
            if col == self.COL_VALUE:
                return entry.effective_value
            if col == self.COL_LEVEL:
                if entry.overrides_parent and entry.parent_scope_label:
                    return f"{entry.effective_scope_label} (overrides {entry.parent_scope_label})"
                return entry.effective_scope_label
            if col == self.COL_EXPRESSION:
                return entry.expression or ""
            if col == self.COL_STATUS:
                return self._status_text(entry)

        elif role == Qt.ItemDataRole.DecorationRole:
            if col == self.COL_NAME:
                if entry.check_status == CheckStatus.CHANGED:
                    return self._icon_changed
                if entry.check_status == CheckStatus.ERROR:
                    return self._icon_error
                if entry.is_expression:
                    return self._icon_expr
                if entry.overrides_parent:
                    return self._icon_override
            elif col == self.COL_STATUS:
                if entry.check_status == CheckStatus.CHANGED:
                    return self._icon_changed
                if entry.check_status == CheckStatus.ERROR:
                    return self._icon_error
                if entry.check_status == CheckStatus.UP_TO_DATE:
                    return self._icon_ok

        elif role == Qt.ItemDataRole.FontRole:
            font = QFont()
            if entry.defined_in_target:
                if col == self.COL_NAME:
                    font.setBold(True)
            else:
                font.setItalic(True)
            return font

        elif role == Qt.ItemDataRole.ForegroundRole:
            if entry.check_status == CheckStatus.ERROR:
                return QColor("#991b1b")
            if entry.check_status == CheckStatus.CHANGED:
                return QColor("#92400e")
            if entry.is_read_only:
                return QColor("#6b7280")
            if not entry.defined_in_target:
                return QColor("#4b5563")

        elif role == Qt.ItemDataRole.BackgroundRole:
            if entry.check_status == CheckStatus.CHANGED:
                return QColor("#fef3c7")
            if entry.check_status == CheckStatus.ERROR:
                return QColor("#fee2e2")

        elif role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip_text(entry)

        return None

    @staticmethod
    def _status_text(entry: VariableEntry) -> str:
        if entry.is_read_only:
            return "Built-in (read-only)"
        if entry.check_status == CheckStatus.CHANGED:
            return f"Changed → {entry.evaluated_value}"
        if entry.check_status == CheckStatus.ERROR:
            return f"Error: {entry.error_message}"
        if entry.check_status == CheckStatus.UP_TO_DATE:
            return "Up to date"
        if entry.check_status == CheckStatus.UNCHECKED:
            return "Expression (unchecked)"
        if entry.defined_in_target:
            return "Override" if entry.overrides_parent else "Defined"
        return "Inherited"

    @staticmethod
    def _tooltip_text(entry: VariableEntry) -> str:
        lines = [
            f"<b>@{entry.name}</b>",
            f"<b>Value:</b> {entry.effective_value or '<i>(empty)</i>'}",
            f"<b>Level:</b> {entry.effective_scope_label}",
        ]
        if entry.overrides_parent and entry.parent_scope_label is not None:
            lines.append(
                f"<b>Overrides:</b> {entry.parent_scope_label} (was: {entry.parent_value})"
            )
        if entry.is_expression:
            lines.append(f"<b>Expression:</b> <code>{entry.expression}</code>")
        if entry.check_status == CheckStatus.CHANGED:
            lines.append(
                f"<b>New evaluated value:</b> {entry.evaluated_value} (click Refresh to apply)"
            )
        elif entry.check_status == CheckStatus.ERROR:
            lines.append(f"<b>Expression error:</b> {entry.error_message}")
        elif entry.is_read_only:
            lines.append("<i>Read-only built-in variable (can be overridden at target level)</i>")
        elif not entry.defined_in_target:
            lines.append("<i>Inherited from ancestor scope (click Override to customize here)</i>")
        return "<br>".join(lines)


class VariableFilterProxyModel(QSortFilterProxyModel):
    """Filters VariableTableModel by search query, built-in visibility, and scope."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._search = ""
        self._show_builtin = False
        self._only_target_level = False

    def set_search_text(self, text: str) -> None:
        self._search = (text or "").strip().lower()
        self.invalidateFilter()

    def set_show_builtin(self, show: bool) -> None:
        self._show_builtin = bool(show)
        self.invalidateFilter()

    def set_only_target_level(self, only_target: bool) -> None:
        self._only_target_level = bool(only_target)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, VariableTableModel):
            return True
        entry = model.entry_at(source_row)
        if entry is None:
            return False
        if not self._show_builtin and entry.is_read_only:
            return False
        if self._only_target_level and not entry.defined_in_target:
            return False
        if self._search:
            haystack = " ".join(
                [
                    entry.name,
                    entry.effective_value,
                    entry.effective_scope_label,
                    entry.expression or "",
                ]
            ).lower()
            if self._search not in haystack:
                return False
        return True
