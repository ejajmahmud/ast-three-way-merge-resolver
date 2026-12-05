"""AST Three-Way Merge Resolver: Python AST-aware merging for concurrent agent edits."""
from .core import (
    AstThreeWayMerger,
    MergeConflict,
    MergeResult,
)

__version__ = "0.1.0"
__all__ = [
    "AstThreeWayMerger",
    "MergeConflict",
    "MergeResult",
]
