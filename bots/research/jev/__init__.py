"""Offline TypeSafe Jev (System One) client for bot research.

Jev is only used offline: as a decision judge/labeler and as a fast surrogate
during rule/weight research. It is never called from a live game turn.
"""

from .client import JevClient, JevError, JevResult, JevRegionError
from .schemas import choice, noul, score

__all__ = [
    "JevClient",
    "JevError",
    "JevResult",
    "JevRegionError",
    "choice",
    "noul",
    "score",
]
