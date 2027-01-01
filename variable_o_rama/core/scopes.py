"""Scope abstractions and persistence helpers for QGIS variables and expressions."""

from __future__ import annotations

import json
from enum import Enum
from typing import Any

from qgis.core import (
    QgsExpressionContext,
    QgsExpressionContextScope,
    QgsExpressionContextUtils,
    QgsLayout,
    QgsLayoutItem,
    QgsMapLayer,
    QgsProject,
    QgsSettings,
)
from qgis.PyQt.QtCore import QDate, QDateTime, Qt, QTime

from ..compat import is_deleted, is_null_variant, qt_enum

_GLOBAL_SETTINGS_KEY = "plugins/variable_editor/global_expressions_json"
_PROJECT_SECTION = "variable_editor"
_PROJECT_KEY = "project_expressions"
_CUSTOM_PROP_KEY = "variable_editor/expressions"


class ScopeKind(str, Enum):
    """Supported QGIS variable scope levels ordered from broadest to narrowest."""

    GLOBAL = "global"
    PROJECT = "project"
    LAYER = "layer"
    LAYOUT = "layout"
    LAYOUT_ITEM = "layout_item"

    @property
    def display_name(self) -> str:
        return {
            ScopeKind.GLOBAL: "Global",
            ScopeKind.PROJECT: "Project",
            ScopeKind.LAYER: "Layer",
            ScopeKind.LAYOUT: "Layout",
            ScopeKind.LAYOUT_ITEM: "Layout Item",
        }[self]

    @property
    def rank(self) -> int:
        return {
            ScopeKind.GLOBAL: 0,
            ScopeKind.PROJECT: 1,
            ScopeKind.LAYER: 2,
            ScopeKind.LAYOUT: 2,
            ScopeKind.LAYOUT_ITEM: 3,
        }[self]


def normalize_value(value: Any) -> str:
    """Normalize any Python/Qt/QVariant value to a canonical string representation."""
    if is_null_variant(value):
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (QDate, QDateTime, QTime)):
        return value.toString(qt_enum(Qt, "DateFormat", "ISODate"))
    if isinstance(value, (list, dict)):
        try:
            return json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def _parse_expr_json(raw: Any) -> dict[str, str]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items() if k and v is not None}
    try:
        parsed = json.loads(str(raw))
        if isinstance(parsed, dict):
            return {str(k): str(v) for k, v in parsed.items() if k and v is not None}
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return {}


def get_layout_name(layout_obj: Any, master_layout: Any = None) -> str:
    """Safely return a layout's display name for QgsPrintLayout or base QgsLayout."""
    if master_layout is not None and not is_deleted(master_layout):
        name_fn = getattr(master_layout, "name", None)
        if callable(name_fn):
            val = name_fn()
            if val:
                return str(val)
    if layout_obj is None or is_deleted(layout_obj):
        return ""
    name_fn = getattr(layout_obj, "name", None)
    if callable(name_fn):
        val = name_fn()
        if val:
            return str(val)
    try:
        scope = QgsExpressionContextUtils.layoutScope(layout_obj)
        if scope is not None and scope.hasVariable("layout_name"):
            val = scope.variable("layout_name")
            if val:
                return str(val)
    except (AttributeError, RuntimeError):
        return ""
    obj_name = layout_obj.objectName()
    return str(obj_name) if obj_name else ""


class ScopeTarget:
    """Represents a concrete QGIS variable scope target."""

    def __init__(self, kind: ScopeKind, obj: Any = None):
        self.kind = kind
        self.obj = obj

    @classmethod
    def global_scope(cls) -> ScopeTarget:
        return cls(ScopeKind.GLOBAL, None)

    @classmethod
    def project_scope(cls, project: QgsProject | None = None) -> ScopeTarget:
        return cls(ScopeKind.PROJECT, project or QgsProject.instance())

    @classmethod
    def layer_scope(cls, layer: QgsMapLayer) -> ScopeTarget:
        return cls(ScopeKind.LAYER, layer)

    @classmethod
    def layout_scope(cls, layout: QgsLayout) -> ScopeTarget:
        return cls(ScopeKind.LAYOUT, layout)

    @classmethod
    def layout_item_scope(cls, item: QgsLayoutItem) -> ScopeTarget:
        return cls(ScopeKind.LAYOUT_ITEM, item)

    def is_valid(self) -> bool:
        if self.kind == ScopeKind.GLOBAL:
            return True
        if self.obj is None or is_deleted(self.obj):
            return False
        return True

    def key(self) -> str:
        """Stable identifier for this scope target."""
        if self.kind == ScopeKind.GLOBAL:
            return "global"
        if not self.is_valid():
            return f"{self.kind.value}:invalid"
        if self.kind == ScopeKind.PROJECT:
            return f"project:{id(self.obj)}"
        if self.kind == ScopeKind.LAYER:
            return f"layer:{self.obj.id()}"
        if self.kind == ScopeKind.LAYOUT:
            layout_name = get_layout_name(self.obj)
            return f"layout:{layout_name}:{id(self.obj)}"
        if self.kind == ScopeKind.LAYOUT_ITEM:
            return f"layout_item:{self.obj.uuid()}"
        return self.kind.value

    def label(self) -> str:
        """Human-readable label for UI display."""
        if self.kind == ScopeKind.GLOBAL:
            return "Global"
        if not self.is_valid():
            return f"{self.kind.display_name} (unavailable)"
        if self.kind == ScopeKind.PROJECT:
            title = self.obj.title() or self.obj.baseName()
            return f"Project ({title})" if title else "Project"
        if self.kind == ScopeKind.LAYER:
            return f"Layer: {self.obj.name()}"
        if self.kind == ScopeKind.LAYOUT:
            name = get_layout_name(self.obj)
            return f"Layout: {name}" if name else "Layout"
        if self.kind == ScopeKind.LAYOUT_ITEM:
            return f"Item: {self.obj.displayName()}"
        return self.kind.display_name

    def short_label(self) -> str:
        if self.kind == ScopeKind.GLOBAL:
            return "Global"
        if self.kind == ScopeKind.PROJECT:
            return "Project"
        if not self.is_valid():
            return self.kind.display_name
        if self.kind == ScopeKind.LAYER:
            return f"Layer ({self.obj.name()})"
        if self.kind == ScopeKind.LAYOUT:
            name = get_layout_name(self.obj) or "Untitled"
            return f"Layout ({name})"
        if self.kind == ScopeKind.LAYOUT_ITEM:
            return f"Item ({self.obj.displayName()})"
        return self.kind.display_name

    def build_qgis_scope(self) -> QgsExpressionContextScope | None:
        """Return the QgsExpressionContextScope object for this target."""
        if not self.is_valid():
            return None
        if self.kind == ScopeKind.GLOBAL:
            return QgsExpressionContextUtils.globalScope()
        if self.kind == ScopeKind.PROJECT:
            return QgsExpressionContextUtils.projectScope(self.obj)
        if self.kind == ScopeKind.LAYER:
            return QgsExpressionContextUtils.layerScope(self.obj)
        if self.kind == ScopeKind.LAYOUT:
            return QgsExpressionContextUtils.layoutScope(self.obj)
        if self.kind == ScopeKind.LAYOUT_ITEM:
            return QgsExpressionContextUtils.layoutItemScope(self.obj)
        return None

    def read_scope_variables(self) -> tuple[dict[str, str], set[str]]:
        """Return (all_variables, read_only_names) defined directly on this scope."""
        scope = self.build_qgis_scope()
        if scope is None:
            return {}, set()
        values: dict[str, str] = {}
        read_only: set[str] = set()
        for name in scope.variableNames():
            values[name] = normalize_value(scope.variable(name))
            if scope.isReadOnly(name):
                read_only.add(name)
        return values, read_only

    def read_custom_variables(self) -> dict[str, str]:
        """Return only user-defined (writable) variables defined directly on this scope."""
        all_vars, read_only = self.read_scope_variables()
        return {k: v for k, v in all_vars.items() if k not in read_only}

    def set_variable(self, name: str, value: Any) -> None:
        """Create or update a variable directly on this scope."""
        if not self.is_valid() or not name:
            return
        norm = normalize_value(value)
        if self.kind == ScopeKind.GLOBAL:
            QgsExpressionContextUtils.setGlobalVariable(name, norm)
        elif self.kind == ScopeKind.PROJECT:
            QgsExpressionContextUtils.setProjectVariable(self.obj, name, norm)
        elif self.kind == ScopeKind.LAYER:
            custom = self.read_custom_variables()
            custom[name] = norm
            QgsExpressionContextUtils.setLayerVariables(self.obj, custom)
        elif self.kind == ScopeKind.LAYOUT:
            custom = self.read_custom_variables()
            custom[name] = norm
            QgsExpressionContextUtils.setLayoutVariables(self.obj, custom)
        elif self.kind == ScopeKind.LAYOUT_ITEM:
            custom = self.read_custom_variables()
            custom[name] = norm
            QgsExpressionContextUtils.setLayoutItemVariables(self.obj, custom)

    def remove_variable(self, name: str) -> bool:
        """Remove a custom variable (and any bound expression) from this scope."""
        if not self.is_valid() or not name:
            return False
        custom = self.read_custom_variables()
        existed = name in custom
        if existed:
            if self.kind == ScopeKind.GLOBAL:
                QgsExpressionContextUtils.removeGlobalVariable(name)
            elif self.kind == ScopeKind.PROJECT:
                QgsExpressionContextUtils.removeProjectVariable(self.obj, name)
            elif self.kind == ScopeKind.LAYER:
                del custom[name]
                QgsExpressionContextUtils.setLayerVariables(self.obj, custom)
            elif self.kind == ScopeKind.LAYOUT:
                del custom[name]
                QgsExpressionContextUtils.setLayoutVariables(self.obj, custom)
            elif self.kind == ScopeKind.LAYOUT_ITEM:
                del custom[name]
                QgsExpressionContextUtils.setLayoutItemVariables(self.obj, custom)
        self.set_expression(name, None)
        return existed

    def read_expressions(self) -> dict[str, str]:
        """Read stored expression bindings {variable_name: expression_str} for this scope."""
        if not self.is_valid():
            return {}
        if self.kind == ScopeKind.GLOBAL:
            raw = QgsSettings().value(_GLOBAL_SETTINGS_KEY, "")
            return _parse_expr_json(raw)
        if self.kind == ScopeKind.PROJECT:
            raw, ok = self.obj.readEntry(_PROJECT_SECTION, _PROJECT_KEY, "")
            return _parse_expr_json(raw) if ok else {}
        if self.kind in (ScopeKind.LAYER, ScopeKind.LAYOUT, ScopeKind.LAYOUT_ITEM):
            raw = self.obj.customProperty(_CUSTOM_PROP_KEY, "")
            return _parse_expr_json(raw)
        return {}

    def _write_expressions(self, expressions: dict[str, str]) -> None:
        if not self.is_valid():
            return
        cleaned = {str(k): str(v) for k, v in expressions.items() if k and v is not None}
        if self.kind == ScopeKind.GLOBAL:
            settings = QgsSettings()
            if cleaned:
                settings.setValue(_GLOBAL_SETTINGS_KEY, json.dumps(cleaned, ensure_ascii=False))
            else:
                settings.remove(_GLOBAL_SETTINGS_KEY)
        elif self.kind == ScopeKind.PROJECT:
            if cleaned:
                self.obj.writeEntry(
                    _PROJECT_SECTION,
                    _PROJECT_KEY,
                    json.dumps(cleaned, ensure_ascii=False),
                )
            else:
                self.obj.removeEntry(_PROJECT_SECTION, _PROJECT_KEY)
        elif self.kind in (ScopeKind.LAYER, ScopeKind.LAYOUT, ScopeKind.LAYOUT_ITEM):
            if cleaned:
                self.obj.setCustomProperty(
                    _CUSTOM_PROP_KEY,
                    json.dumps(cleaned, ensure_ascii=False),
                )
            else:
                self.obj.removeCustomProperty(_CUSTOM_PROP_KEY)

    def set_expression(self, name: str, expression: str | None) -> None:
        """Bind or unbind an expression string for `name` on this scope."""
        if not self.is_valid() or not name:
            return
        expressions = self.read_expressions()
        if expression is None or expression == "":
            if name in expressions:
                del expressions[name]
                self._write_expressions(expressions)
        else:
            expressions[name] = expression
            self._write_expressions(expressions)

    def create_expression_context(self) -> QgsExpressionContext:
        """Create the full QGIS expression context for evaluating expressions at this scope."""
        if self.kind == ScopeKind.GLOBAL or not self.is_valid():
            return QgsExpressionContext([QgsExpressionContextUtils.globalScope()])
        if self.kind == ScopeKind.PROJECT:
            return self.obj.createExpressionContext()
        if self.kind == ScopeKind.LAYER:
            return QgsExpressionContext(
                QgsExpressionContextUtils.globalProjectLayerScopes(self.obj)
            )
        if self.kind == ScopeKind.LAYOUT:
            return self.obj.createExpressionContext()
        if self.kind == ScopeKind.LAYOUT_ITEM:
            return self.obj.createExpressionContext()
        return QgsExpressionContext([QgsExpressionContextUtils.globalScope()])

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ScopeTarget):
            return False
        return self.key() == other.key()


def build_scope_chain(
    target: ScopeTarget,
    project: QgsProject | None = None,
) -> list[ScopeTarget]:
    """Return ordered list of scopes from broadest (Global) down to `target`."""
    proj = project or QgsProject.instance()
    chain = [ScopeTarget.global_scope()]
    if target.kind == ScopeKind.GLOBAL:
        return chain

    if target.kind == ScopeKind.PROJECT:
        proj_obj = target.obj if target.is_valid() else proj
        chain.append(ScopeTarget.project_scope(proj_obj))
        return chain

    if target.kind == ScopeKind.LAYER:
        layer_proj = proj
        if target.is_valid() and hasattr(target.obj, "project") and target.obj.project():
            layer_proj = target.obj.project()
        chain.append(ScopeTarget.project_scope(layer_proj))
        if target.is_valid():
            chain.append(target)
        return chain

    if target.kind == ScopeKind.LAYOUT:
        lay_proj = proj
        if target.is_valid() and target.obj.project():
            lay_proj = target.obj.project()
        chain.append(ScopeTarget.project_scope(lay_proj))
        if target.is_valid():
            chain.append(target)
        return chain

    if target.kind == ScopeKind.LAYOUT_ITEM:
        layout_obj = target.obj.layout() if target.is_valid() else None
        lay_proj = layout_obj.project() if (layout_obj and layout_obj.project()) else proj
        chain.append(ScopeTarget.project_scope(lay_proj))
        if layout_obj and not is_deleted(layout_obj):
            chain.append(ScopeTarget.layout_scope(layout_obj))
        if target.is_valid():
            chain.append(target)
        return chain

    return chain
