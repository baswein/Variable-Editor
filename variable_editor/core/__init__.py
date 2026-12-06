"""Core scope management and expression evaluation engine for Variable Editor."""

from .engine import VariableEngine, VariableEntry, CheckStatus
from .scopes import (
    ScopeKind,
    ScopeTarget,
    normalize_value,
    build_scope_chain,
)

__all__ = [
    "CheckStatus",
    "ScopeKind",
    "ScopeTarget",
    "VariableEngine",
    "VariableEntry",
    "build_scope_chain",
    "normalize_value",
]
