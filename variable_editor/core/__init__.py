"""Core scope management and expression evaluation engine for Variable Editor."""

from .engine import (
    CheckStatus,
    ScopedVariableEntry,
    ScopeGroup,
    VariableEngine,
)
from .scopes import (
    ScopeKind,
    ScopeTarget,
    build_scope_chain,
    normalize_value,
)

__all__ = [
    "CheckStatus",
    "ScopeGroup",
    "ScopeKind",
    "ScopeTarget",
    "ScopedVariableEntry",
    "VariableEngine",
    "build_scope_chain",
    "normalize_value",
]
