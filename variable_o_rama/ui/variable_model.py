"""Tree and proxy models for expandable per-level QGIS variable groups."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any

from qgis.PyQt.QtCore import (
    QAbstractItemModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    pyqtSignal,
)
from qgis.PyQt.QtGui import QFont

from ..compat import qt_enum
from ..core.engine import CheckStatus, ScopedVariableEntry, ScopeGroup
from .icons import (
    CHANGED_SVG,
    ERROR_SVG,
    EXPRESSION_SVG,
    OK_SVG,
    OVERRIDE_SVG,
    group_row_background,
    muted_text_color,
    status_colors,
    theme_icon,
)

_INVALID_INDEX = QModelIndex()
_DISPLAY_ROLE = qt_enum(Qt, "ItemDataRole", "DisplayRole")
_EDIT_ROLE = qt_enum(Qt, "ItemDataRole", "EditRole")
_DECORATION_ROLE = qt_enum(Qt, "ItemDataRole", "DecorationRole")
_FONT_ROLE = qt_enum(Qt, "ItemDataRole", "FontRole")
_FOREGROUND_ROLE = qt_enum(Qt, "ItemDataRole", "ForegroundRole")
_BACKGROUND_ROLE = qt_enum(Qt, "ItemDataRole", "BackgroundRole")
_TOOLTIP_ROLE = qt_enum(Qt, "ItemDataRole", "ToolTipRole")


@dataclass
class _GroupNode:
    row: int
    group: ScopeGroup
    children: list[_VarNode]


@dataclass
class _VarNode:
    row: int
    parent: _GroupNode
    entry: ScopedVariableEntry


class VariableTreeModel(QAbstractItemModel):
    """Two-level tree model: scope level headers -> variables at that level."""

    COL_NAME = 0
    COL_VALUE = 1
    COL_EXPRESSION = 2
    COL_STATUS = 3

    HEADERS = ("Variable", "Value", "Expression", "Status")

    # Emits (scope_key, variable_name, new_value)
    valueEdited = pyqtSignal(str, str, str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._group_nodes: list[_GroupNode] = []
        self._icon_expr = theme_icon("mIconExpression.svg", EXPRESSION_SVG)
        self._icon_changed = theme_icon("mIconWarning.svg", CHANGED_SVG)
        self._icon_error = theme_icon("mIconCritical.svg", ERROR_SVG)
        self._icon_ok = theme_icon("mIconSuccess.svg", OK_SVG)
        self._icon_override = theme_icon("mActionArrowDown.svg", OVERRIDE_SVG)

    def set_groups(self, groups: list[ScopeGroup]) -> None:
        self.beginResetModel()
        self._group_nodes = []
        for g_row, group in enumerate(groups):
            g_node = _GroupNode(row=g_row, group=group, children=[])
            for v_row, entry in enumerate(group.variables):
                g_node.children.append(_VarNode(row=v_row, parent=g_node, entry=entry))
            self._group_nodes.append(g_node)
        self.endResetModel()

    def groups(self) -> list[ScopeGroup]:
        return [n.group for n in self._group_nodes]

    def group_at_index(self, index: QModelIndex) -> ScopeGroup | None:
        if not index.isValid():
            return None
        ptr = index.internalPointer()
        if isinstance(ptr, _GroupNode):
            return ptr.group
        return None

    def entry_at_index(self, index: QModelIndex) -> ScopedVariableEntry | None:
        if not index.isValid():
            return None
        ptr = index.internalPointer()
        if isinstance(ptr, _VarNode):
            return ptr.entry
        return None

    def index_for_scope_key(self, scope_key: str) -> QModelIndex:
        for node in self._group_nodes:
            if node.group.key == scope_key:
                return self.createIndex(node.row, 0, node)
        return QModelIndex()

    def index_for_variable(self, scope_key: str, name: str) -> QModelIndex:
        for g_node in self._group_nodes:
            if g_node.group.key != scope_key:
                continue
            for v_node in g_node.children:
                if v_node.entry.name == name:
                    return self.createIndex(v_node.row, 0, v_node)
        return QModelIndex()

    def index(self, row: int, column: int, parent: QModelIndex = _INVALID_INDEX) -> QModelIndex:
        if column < 0 or column >= len(self.HEADERS) or row < 0:
            return QModelIndex()
        if not parent.isValid():
            if row < len(self._group_nodes):
                return self.createIndex(row, column, self._group_nodes[row])
            return QModelIndex()
        ptr = parent.internalPointer()
        if isinstance(ptr, _GroupNode) and row < len(ptr.children):
            return self.createIndex(row, column, ptr.children[row])
        return QModelIndex()

    def parent(self, index: QModelIndex) -> QModelIndex:
        if not index.isValid():
            return QModelIndex()
        ptr = index.internalPointer()
        if isinstance(ptr, _VarNode):
            g_node = ptr.parent
            return self.createIndex(g_node.row, 0, g_node)
        return QModelIndex()

    def rowCount(self, parent: QModelIndex = _INVALID_INDEX) -> int:
        if not parent.isValid():
            return len(self._group_nodes)
        if parent.column() > 0:
            return 0
        ptr = parent.internalPointer()
        if isinstance(ptr, _GroupNode):
            return len(ptr.children)
        return 0

    def columnCount(self, parent: QModelIndex = _INVALID_INDEX) -> int:
        return len(self.HEADERS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = qt_enum(Qt, "ItemDataRole", "DisplayRole"),
    ) -> Any:
        if (
            orientation == qt_enum(Qt, "Orientation", "Horizontal")
            and role == qt_enum(Qt, "ItemDataRole", "DisplayRole")
            and 0 <= section < len(self.HEADERS)
        ):
            return self.HEADERS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        if not index.isValid():
            return qt_enum(Qt, "ItemFlag", "NoItemFlags")
        base = qt_enum(Qt, "ItemFlag", "ItemIsEnabled") | qt_enum(
            Qt, "ItemFlag", "ItemIsSelectable"
        )
        ptr = index.internalPointer()
        if isinstance(ptr, _VarNode):
            entry = ptr.entry
            if (
                index.column() == self.COL_VALUE
                and not entry.is_read_only
                and not entry.is_expression
            ):
                base |= qt_enum(Qt, "ItemFlag", "ItemIsEditable")
        return base

    def setData(
        self,
        index: QModelIndex,
        value: Any,
        role: int = qt_enum(Qt, "ItemDataRole", "EditRole"),
    ) -> bool:
        if (
            not index.isValid()
            or role != qt_enum(Qt, "ItemDataRole", "EditRole")
            or index.column() != self.COL_VALUE
        ):
            return False
        ptr = index.internalPointer()
        if not isinstance(ptr, _VarNode):
            return False
        entry = ptr.entry
        if entry.is_read_only or entry.is_expression:
            return False
        new_val = "" if value is None else str(value)
        if new_val != entry.value:
            self.valueEdited.emit(entry.scope_key, entry.name, new_val)
        return True

    def data(self, index: QModelIndex, role: int = _DISPLAY_ROLE) -> Any:
        if not index.isValid():
            return None
        ptr = index.internalPointer()
        col = index.column()
        if isinstance(ptr, _GroupNode):
            return self._group_data(ptr.group, col, role)
        if isinstance(ptr, _VarNode):
            return self._var_data(ptr.entry, col, role)
        return None

    def _group_data(self, group: ScopeGroup, col: int, role: int) -> Any:
        if role == _DISPLAY_ROLE:
            if col == self.COL_NAME:
                return group.label
            if col == self.COL_VALUE:
                count = group.custom_count
                return f"{count} custom" if count != 1 else "1 custom"
            if col == self.COL_EXPRESSION:
                if group.expression_count:
                    return f"{group.expression_count} expr"
                return ""
            if col == self.COL_STATUS:
                return self._group_status_text(group)

        elif role == _DECORATION_ROLE:
            if col in (self.COL_NAME, self.COL_STATUS):
                if group.changed_count > 0:
                    return self._icon_changed
                if group.error_count > 0:
                    return self._icon_error
                if (
                    col == self.COL_STATUS
                    and group.expression_count > 0
                    and group.unchecked_count == 0
                ):
                    return self._icon_ok

        elif role == _FONT_ROLE:
            font = QFont()
            font.setBold(True)
            return font

        elif role == _FOREGROUND_ROLE:
            if group.changed_count > 0:
                fg, _ = status_colors("changed_group")
                return fg
            if group.error_count > 0:
                fg, _ = status_colors("error_group")
                return fg
            return None

        elif role == _BACKGROUND_ROLE:
            if group.changed_count > 0:
                _, bg = status_colors("changed_group")
                return bg
            if group.error_count > 0:
                _, bg = status_colors("error_group")
                return bg
            return group_row_background()

        elif role == _TOOLTIP_ROLE:
            return self._group_tooltip(group)

        return None

    def _var_data(self, entry: ScopedVariableEntry, col: int, role: int) -> Any:
        if role in (_DISPLAY_ROLE, _EDIT_ROLE):
            if col == self.COL_NAME:
                return entry.name
            if col == self.COL_VALUE:
                return entry.value
            if col == self.COL_EXPRESSION:
                return entry.expression or ""
            if col == self.COL_STATUS:
                return self._var_status_text(entry)

        elif role == _DECORATION_ROLE:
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

        elif role == _FONT_ROLE:
            font = QFont()
            if entry.is_overridden:
                font.setStrikeOut(True)
                font.setItalic(True)
            elif not entry.is_read_only and col == self.COL_NAME:
                font.setBold(True)
            elif entry.is_read_only:
                font.setItalic(True)
            return font

        elif role == _FOREGROUND_ROLE:
            if entry.check_status == CheckStatus.ERROR:
                fg, _ = status_colors("error")
                return fg
            if entry.check_status == CheckStatus.CHANGED:
                fg, _ = status_colors("changed")
                return fg
            if entry.is_overridden or entry.is_read_only:
                return muted_text_color()

        elif role == _BACKGROUND_ROLE:
            if entry.check_status == CheckStatus.CHANGED:
                _, bg = status_colors("changed")
                return bg
            if entry.check_status == CheckStatus.ERROR:
                _, bg = status_colors("error")
                return bg

        elif role == _TOOLTIP_ROLE:
            return self._var_tooltip(entry)

        return None

    @staticmethod
    def _group_status_text(group: ScopeGroup) -> str:
        parts: list[str] = []
        if group.changed_count > 0:
            parts.append(f"{group.changed_count} need refresh")
        if group.error_count > 0:
            parts.append(f"{group.error_count} error(s)")
        if parts:
            return ", ".join(parts)
        if group.unchecked_count > 0:
            return f"{group.unchecked_count} unchecked"
        if group.expression_count > 0:
            return "Up to date"
        return ""

    @staticmethod
    def _group_tooltip(group: ScopeGroup) -> str:
        lines = [
            f"<b>{escape(group.label)}</b>",
            f"<b>Custom variables:</b> {group.custom_count}",
        ]
        if group.expression_count:
            lines.append(f"<b>Expression variables:</b> {group.expression_count}")
        if group.changed_count:
            lines.append(f"<b>Needs refresh:</b> {group.changed_count} variable(s) changed")
        if group.error_count:
            lines.append(f"<b>Errors:</b> {group.error_count}")
        return "<br>".join(lines)

    @staticmethod
    def _var_status_text(entry: ScopedVariableEntry) -> str:
        if entry.is_read_only:
            base = "Built-in (read-only)"
        elif entry.check_status == CheckStatus.CHANGED:
            base = f"Changed → {entry.evaluated_value}"
        elif entry.check_status == CheckStatus.ERROR:
            base = f"Error: {entry.error_message}"
        elif entry.check_status == CheckStatus.UP_TO_DATE:
            base = "Up to date"
        elif entry.check_status == CheckStatus.UNCHECKED:
            base = "Expression (unchecked)"
        elif entry.overrides_parent and entry.overrides_scope_label:
            base = f"Overrides {entry.overrides_scope_label}"
        else:
            base = "Static"

        if entry.is_overridden and entry.overridden_by_scope_label:
            if entry.is_read_only:
                return f"Built-in (overridden by {entry.overridden_by_scope_label})"
            return f"{base} · Overridden by {entry.overridden_by_scope_label}"
        return base

    @staticmethod
    def _var_tooltip(entry: ScopedVariableEntry) -> str:
        val_html = escape(entry.value) if entry.value else "<i>(empty)</i>"
        lines = [
            f"<b>@{escape(entry.name)}</b>",
            f"<b>Value:</b> {val_html}",
            f"<b>Level:</b> {escape(entry.scope.label())}",
        ]
        if entry.overrides_parent and entry.overrides_scope_label is not None:
            lines.append(
                f"<b>Overrides:</b> {escape(entry.overrides_scope_label)} "
                f"(was: {escape(entry.parent_value or '')})"
            )
        if entry.is_overridden and entry.overridden_by_scope_label is not None:
            lines.append(f"<b>Overridden by:</b> {escape(entry.overridden_by_scope_label)}")
        if entry.is_expression:
            lines.append(f"<b>Expression:</b> <code>{escape(entry.expression or '')}</code>")
        if entry.check_status == CheckStatus.CHANGED:
            lines.append(
                f"<b>New evaluated value:</b> {escape(entry.evaluated_value)} "
                "(click Refresh to apply)"
            )
        elif entry.check_status == CheckStatus.ERROR:
            lines.append(f"<b>Expression error:</b> {escape(entry.error_message)}")
        elif entry.is_read_only:
            lines.append(
                "<i>Read-only built-in variable (can be overridden at a narrower level)</i>"
            )
        return "<br>".join(lines)


class VariableTreeFilterProxyModel(QSortFilterProxyModel):
    """Filters VariableTreeModel recursively while keeping scope headers visible."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._search = ""
        self._show_builtin = False
        self._only_changed = False
        self.setRecursiveFilteringEnabled(True)

    def set_search_text(self, text: str) -> None:
        self._search = (text or "").strip().lower()
        self.invalidateFilter()

    def set_show_builtin(self, show: bool) -> None:
        self._show_builtin = bool(show)
        self.invalidateFilter()

    def set_only_changed(self, only_changed: bool) -> None:
        self._only_changed = bool(only_changed)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model = self.sourceModel()
        if not isinstance(model, VariableTreeModel):
            return True

        source_idx = model.index(source_row, 0, source_parent)
        if not source_idx.isValid():
            return False

        # Group header row: show only when no filter is active;
        # recursive filtering automatically shows groups with matching children.
        group = model.group_at_index(source_idx)
        if group is not None:
            if self._only_changed or self._search:
                return False
            return True

        entry = model.entry_at_index(source_idx)
        if entry is None:
            return False
        if not self._show_builtin and entry.is_read_only:
            return False
        if self._only_changed and entry.check_status != CheckStatus.CHANGED:
            return False
        if self._search:
            haystack = " ".join(
                [
                    entry.name,
                    entry.value,
                    entry.expression or "",
                ]
            ).lower()
            if self._search not in haystack:
                return False
        return True
