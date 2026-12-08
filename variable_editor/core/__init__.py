"""Core scope management and expression evaluation engine for Variable Editor."""

from .engine import (
    CheckStatus,
    ScopeGroup,
    ScopedVariableEntry,
    VariableEngine,
    VariableEntry,
)
from .scopes import (
    ScopeKind,
    ScopeTarget,
    normalize_value,
    build_scope_chain,
)

__all__ = [
    "CheckStatus",
    "ScopeGroup",
    "ScopeKind",
    "ScopeTarget",
    "ScopedVariableEntry",
    "VariableEngine",
    "VariableEntry",
    "build_scope_chain",
    "normalize_value",
]
