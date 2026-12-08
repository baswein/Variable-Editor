"""Variable resolution, override management, and expression check/refresh engine."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional

from qgis.core import QgsExpression, QgsProject

from .scopes import ScopeTarget, build_scope_chain, normalize_value


class CheckStatus(str, Enum):
    """Evaluation status of a variable."""

    STATIC = "static"
    UNCHECKED = "unchecked"
    UP_TO_DATE = "up_to_date"
    CHANGED = "changed"
    ERROR = "error"


@dataclass
class ExpressionCheckResult:
    """Result of checking a single expression-backed variable."""

    scope_key: str
    scope_label: str
    name: str
    expression: str
    stored_value: str
    evaluated_value: str
    status: CheckStatus
    error_message: str = ""


@dataclass
class VariableEntry:
    """Resolved view of a variable within a target scope chain."""

    name: str
    effective_value: str
    effective_scope_kind: str
    effective_scope_key: str
    effective_scope_label: str
    is_read_only: bool
    defined_in_target: bool
    overrides_parent: bool
    parent_value: Optional[str] = None
    parent_scope_label: Optional[str] = None
    expression: Optional[str] = None
    target_expression: Optional[str] = None
    check_status: CheckStatus = CheckStatus.STATIC
    evaluated_value: Optional[str] = None
    error_message: str = ""

    @property
    def is_expression(self) -> bool:
        return bool(self.expression)

    @property
    def is_inherited(self) -> bool:
        return not self.defined_in_target

    @property
    def is_changed(self) -> bool:
        return self.check_status == CheckStatus.CHANGED


@dataclass
class RefreshSummary:
    """Summary of refreshing expression-backed variables."""

    updated: list[tuple[str, str, str, str]]  # (scope_label, name, old_val, new_val)
    unchanged: int
    errors: list[tuple[str, str, str]]  # (scope_label, name, error_message)

    @property
    def updated_count(self) -> int:
        return len(self.updated)

    @property
    def error_count(self) -> int:
        return len(self.errors)


@dataclass
class ScopedVariableEntry:
    """A variable belonging to a specific ScopeTarget in the grouped tree view."""

    scope: ScopeTarget
    name: str
    value: str
    is_read_only: bool
    overrides_scope_label: Optional[str] = None
    parent_value: Optional[str] = None
    overridden_by_scope_label: Optional[str] = None
    expression: Optional[str] = None
    check_status: CheckStatus = CheckStatus.STATIC
    evaluated_value: Optional[str] = None
    error_message: str = ""

    @property
    def scope_key(self) -> str:
        return self.scope.key()

    @property
    def is_expression(self) -> bool:
        return bool(self.expression)

    @property
    def overrides_parent(self) -> bool:
        return self.overrides_scope_label is not None

    @property
    def is_overridden(self) -> bool:
        return self.overridden_by_scope_label is not None

    @property
    def is_changed(self) -> bool:
        return self.check_status == CheckStatus.CHANGED


@dataclass
class ScopeGroup:
    """Represents one expandable scope level and its variables."""

    scope: ScopeTarget
    variables: list[ScopedVariableEntry]

    @property
    def key(self) -> str:
        return self.scope.key()

    @property
    def label(self) -> str:
        return self.scope.label()

    @property
    def custom_count(self) -> int:
        return sum(1 for v in self.variables if not v.is_read_only)

    @property
    def expression_count(self) -> int:
        return sum(1 for v in self.variables if v.is_expression)

    @property
    def changed_count(self) -> int:
        return sum(
            1 for v in self.variables if v.check_status == CheckStatus.CHANGED
        )

    @property
    def error_count(self) -> int:
        return sum(1 for v in self.variables if v.check_status == CheckStatus.ERROR)

    @property
    def unchecked_count(self) -> int:
        return sum(
            1 for v in self.variables if v.check_status == CheckStatus.UNCHECKED
        )


class VariableEngine:
    """Coordinates reading, overriding, checking, and refreshing QGIS variables."""

    def __init__(self) -> None:
        self._last_checks: dict[tuple[str, str], ExpressionCheckResult] = {}

    @staticmethod
    def evaluate_expression(
        target: ScopeTarget, expression_text: str
    ) -> tuple[bool, str, str]:
        """Evaluate `expression_text` within `target`'s expression context.

        Returns (success, normalized_value, error_message).
        """
        expr = QgsExpression(expression_text)
        if expr.hasParserError():
            return False, "", expr.parserErrorString()

        context = target.create_expression_context()
        expr.prepare(context)
        if expr.hasParserError():
            return False, "", expr.parserErrorString()

        result = expr.evaluate(context)
        if expr.hasEvalError():
            return False, "", expr.evalErrorString()

        return True, normalize_value(result), ""

    def clear_cached_checks(self) -> None:
        self._last_checks.clear()

    def list_variables(
        self,
        target: ScopeTarget,
        project: Optional[QgsProject] = None,
        check_now: bool = False,
    ) -> list[VariableEntry]:
        """Resolve all variables visible in `target`'s scope chain."""
        chain = build_scope_chain(target, project=project)
        if check_now:
            self.check_expressions(chain)

        # Track per-variable state while walking from broadest to narrowest scope
        resolved: dict[str, dict] = {}
        target_key = target.key()

        for scope in chain:
            if not scope.is_valid():
                continue
            all_vars, read_only = scope.read_scope_variables()
            custom_vars = {k: v for k, v in all_vars.items() if k not in read_only}
            expressions = scope.read_expressions()
            scope_key = scope.key()
            is_target = scope_key == target_key

            for name, val in all_vars.items():
                is_ro = name in read_only
                expr_str = expressions.get(name) if (not is_ro and name in custom_vars) else None

                prev = resolved.get(name)
                if prev is None:
                    resolved[name] = {
                        "name": name,
                        "effective_value": val,
                        "effective_scope": scope,
                        "is_read_only": is_ro,
                        "defined_in_target": is_target and not is_ro,
                        "overrides_parent": False,
                        "parent_value": None,
                        "parent_scope_label": None,
                        "expression": expr_str,
                        "target_expression": expr_str if is_target else None,
                    }
                else:
                    # This narrower scope overrides a parent scope variable
                    prev_val = prev["effective_value"]
                    prev_label = prev["effective_scope"].short_label()
                    prev["effective_value"] = val
                    prev["effective_scope"] = scope
                    prev["is_read_only"] = is_ro
                    prev["parent_value"] = prev_val
                    prev["parent_scope_label"] = prev_label
                    if is_target and not is_ro:
                        prev["defined_in_target"] = True
                        prev["overrides_parent"] = True
                        prev["target_expression"] = expr_str
                    else:
                        prev["defined_in_target"] = False
                        prev["overrides_parent"] = False
                    prev["expression"] = expr_str

        entries: list[VariableEntry] = []
        for name in sorted(resolved.keys(), key=lambda s: s.lower()):
            info = resolved[name]
            eff_scope: ScopeTarget = info["effective_scope"]
            expr_str: Optional[str] = info["expression"]
            status = CheckStatus.STATIC
            eval_val: Optional[str] = None
            err_msg = ""

            if expr_str:
                cached = self._last_checks.get((eff_scope.key(), name))
                if cached and cached.expression == expr_str:
                    # Verify stored value hasn't already changed since last check
                    if cached.status == CheckStatus.CHANGED and (
                        normalize_value(info["effective_value"]) == cached.evaluated_value
                    ):
                        status = CheckStatus.UP_TO_DATE
                        eval_val = cached.evaluated_value
                    else:
                        status = cached.status
                        eval_val = cached.evaluated_value
                        err_msg = cached.error_message
                else:
                    status = CheckStatus.UNCHECKED

            entries.append(
                VariableEntry(
                    name=name,
                    effective_value=info["effective_value"],
                    effective_scope_kind=eff_scope.kind.value,
                    effective_scope_key=eff_scope.key(),
                    effective_scope_label=eff_scope.short_label(),
                    is_read_only=info["is_read_only"],
                    defined_in_target=info["defined_in_target"],
                    overrides_parent=info["overrides_parent"],
                    parent_value=info["parent_value"],
                    parent_scope_label=info["parent_scope_label"],
                    expression=expr_str,
                    target_expression=info["target_expression"],
                    check_status=status,
                    evaluated_value=eval_val,
                    error_message=err_msg,
                )
            )

        return entries

    def set_static_variable(self, target: ScopeTarget, name: str, value: str) -> None:
        """Set a static variable value at `target` (clearing any expression binding)."""
        target.set_expression(name, None)
        target.set_variable(name, value)
        self._last_checks.pop((target.key(), name), None)

    def set_expression_variable(
        self, target: ScopeTarget, name: str, expression: str
    ) -> tuple[bool, str, str]:
        """Bind `name` on `target` to `expression` and immediately evaluate it.

        Returns (success, value_or_existing, error_message).
        """
        target.set_expression(name, expression)
        ok, new_val, err = self.evaluate_expression(target, expression)
        scope_key = target.key()
        if ok:
            target.set_variable(name, new_val)
            self._last_checks[(scope_key, name)] = ExpressionCheckResult(
                scope_key=scope_key,
                scope_label=target.short_label(),
                name=name,
                expression=expression,
                stored_value=new_val,
                evaluated_value=new_val,
                status=CheckStatus.UP_TO_DATE,
            )
            return True, new_val, ""

        # Keep variable defined on target even if expression currently errors
        custom = target.read_custom_variables()
        stored = custom.get(name, "")
        if name not in custom:
            target.set_variable(name, "")
        self._last_checks[(scope_key, name)] = ExpressionCheckResult(
            scope_key=scope_key,
            scope_label=target.short_label(),
            name=name,
            expression=expression,
            stored_value=stored,
            evaluated_value="",
            status=CheckStatus.ERROR,
            error_message=err,
        )
        return False, stored, err

    def remove_variable(self, target: ScopeTarget, name: str) -> bool:
        """Remove a custom variable (or revert an override) from `target`."""
        self._last_checks.pop((target.key(), name), None)
        return target.remove_variable(name)

    def check_expressions(
        self, targets: list[ScopeTarget]
    ) -> dict[tuple[str, str], ExpressionCheckResult]:
        """Check all expression-backed variables across `targets` without mutating values."""
        seen_keys: set[str] = set()
        results: dict[tuple[str, str], ExpressionCheckResult] = {}

        ordered = sorted(
            [t for t in targets if t.is_valid()],
            key=lambda t: t.kind.rank,
        )
        for target in ordered:
            s_key = target.key()
            if s_key in seen_keys:
                continue
            seen_keys.add(s_key)

            custom_vars = target.read_custom_variables()
            expressions = target.read_expressions()
            for name, expr_str in expressions.items():
                if name not in custom_vars:
                    continue
                stored_val = normalize_value(custom_vars[name])
                ok, eval_val, err = self.evaluate_expression(target, expr_str)
                if not ok:
                    status = CheckStatus.ERROR
                elif eval_val != stored_val:
                    status = CheckStatus.CHANGED
                else:
                    status = CheckStatus.UP_TO_DATE

                res = ExpressionCheckResult(
                    scope_key=s_key,
                    scope_label=target.short_label(),
                    name=name,
                    expression=expr_str,
                    stored_value=stored_val,
                    evaluated_value=eval_val,
                    status=status,
                    error_message=err,
                )
                results[(s_key, name)] = res
                self._last_checks[(s_key, name)] = res

        return results

    def changed_count(self, targets: list[ScopeTarget]) -> int:
        """Return count of expression variables currently marked CHANGED in `targets`."""
        target_keys = {t.key() for t in targets if t.is_valid()}
        return sum(
            1
            for (s_key, _), res in self._last_checks.items()
            if s_key in target_keys and res.status == CheckStatus.CHANGED
        )

    def refresh_expressions(
        self,
        targets: list[ScopeTarget],
        only_keys: Optional[set[tuple[str, str]]] = None,
    ) -> RefreshSummary:
        """Re-evaluate and update expression-backed variables top-down across `targets`."""
        seen_keys: set[str] = set()
        ordered = sorted(
            [t for t in targets if t.is_valid()],
            key=lambda t: t.kind.rank,
        )

        updated: list[tuple[str, str, str, str]] = []
        unchanged = 0
        errors: list[tuple[str, str, str]] = []

        for target in ordered:
            s_key = target.key()
            if s_key in seen_keys:
                continue
            seen_keys.add(s_key)

            custom_vars = target.read_custom_variables()
            expressions = target.read_expressions()
            for name, expr_str in expressions.items():
                if name not in custom_vars:
                    continue
                if only_keys is not None and (s_key, name) not in only_keys:
                    continue

                old_val = normalize_value(custom_vars[name])
                ok, new_val, err = self.evaluate_expression(target, expr_str)
                if not ok:
                    errors.append((target.short_label(), name, err))
                    self._last_checks[(s_key, name)] = ExpressionCheckResult(
                        scope_key=s_key,
                        scope_label=target.short_label(),
                        name=name,
                        expression=expr_str,
                        stored_value=old_val,
                        evaluated_value="",
                        status=CheckStatus.ERROR,
                        error_message=err,
                    )
                    continue

                if new_val != old_val:
                    target.set_variable(name, new_val)
                    updated.append((target.short_label(), name, old_val, new_val))
                else:
                    unchanged += 1

                self._last_checks[(s_key, name)] = ExpressionCheckResult(
                    scope_key=s_key,
                    scope_label=target.short_label(),
                    name=name,
                    expression=expr_str,
                    stored_value=new_val,
                    evaluated_value=new_val,
                    status=CheckStatus.UP_TO_DATE,
                )

        return RefreshSummary(updated=updated, unchanged=unchanged, errors=errors)

    def list_scope_groups(
        self,
        targets: list[ScopeTarget],
        check_now: bool = False,
        narrowest_first: bool = True,
    ) -> list[ScopeGroup]:
        """Return expandable ScopeGroup objects for `targets` with override & check state."""
        ordered = sorted(
            [t for t in targets if t.is_valid()],
            key=lambda t: t.kind.rank,
        )
        # Deduplicate while preserving broadest-to-narrowest order
        deduped: list[ScopeTarget] = []
        seen: set[str] = set()
        for t in ordered:
            k = t.key()
            if k not in seen:
                seen.add(k)
                deduped.append(t)

        if check_now:
            self.check_expressions(deduped)

        # Pass 1: read each scope and track ancestor/descendant overrides
        scope_data: list[tuple[ScopeTarget, dict[str, str], set[str], dict[str, str]]] = []
        last_seen_by_name: dict[str, tuple[ScopeTarget, str]] = {}
        overrides_info: dict[tuple[str, str], tuple[str, str]] = {}
        winning_scope_by_name: dict[str, ScopeTarget] = {}

        for scope in deduped:
            all_vars, read_only = scope.read_scope_variables()
            expressions = scope.read_expressions()
            scope_data.append((scope, all_vars, read_only, expressions))
            s_key = scope.key()

            for name, val in all_vars.items():
                if name in last_seen_by_name:
                    prev_scope, prev_val = last_seen_by_name[name]
                    overrides_info[(s_key, name)] = (prev_scope.short_label(), prev_val)
                last_seen_by_name[name] = (scope, val)
                winning_scope_by_name[name] = scope

        # Pass 2: build ScopeGroup objects
        groups: list[ScopeGroup] = []
        for scope, all_vars, read_only, expressions in scope_data:
            s_key = scope.key()
            custom_vars = {k: v for k, v in all_vars.items() if k not in read_only}
            entries: list[ScopedVariableEntry] = []

            for name in sorted(all_vars.keys(), key=lambda s: (s in read_only, s.lower())):
                is_ro = name in read_only
                val = all_vars[name]
                expr_str = (
                    expressions.get(name) if (not is_ro and name in custom_vars) else None
                )
                status = CheckStatus.STATIC
                eval_val: Optional[str] = None
                err_msg = ""

                if expr_str:
                    cached = self._last_checks.get((s_key, name))
                    if cached and cached.expression == expr_str:
                        if cached.status == CheckStatus.CHANGED and (
                            normalize_value(val) == cached.evaluated_value
                        ):
                            status = CheckStatus.UP_TO_DATE
                            eval_val = cached.evaluated_value
                        else:
                            status = cached.status
                            eval_val = cached.evaluated_value
                            err_msg = cached.error_message
                    else:
                        status = CheckStatus.UNCHECKED

                parent_lbl: Optional[str] = None
                parent_val: Optional[str] = None
                if not is_ro and (s_key, name) in overrides_info:
                    parent_lbl, parent_val = overrides_info[(s_key, name)]

                winner = winning_scope_by_name.get(name)
                overridden_by = (
                    winner.short_label()
                    if (winner is not None and winner.key() != s_key)
                    else None
                )

                entries.append(
                    ScopedVariableEntry(
                        scope=scope,
                        name=name,
                        value=val,
                        is_read_only=is_ro,
                        overrides_scope_label=parent_lbl,
                        parent_value=parent_val,
                        overridden_by_scope_label=overridden_by,
                        expression=expr_str,
                        check_status=status,
                        evaluated_value=eval_val,
                        error_message=err_msg,
                    )
                )

            groups.append(ScopeGroup(scope=scope, variables=entries))

        if narrowest_first:
            groups.reverse()
        return groups
