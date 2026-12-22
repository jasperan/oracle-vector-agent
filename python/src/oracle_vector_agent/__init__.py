"""Oracle Vector Agent: context shaping for coding agents on Oracle AI Database."""
from __future__ import annotations

from .compaction import CompactionPlan, plan_compaction
from .oracle import OracleConfig
from .plugin import ShapedTool, VectorAgent
from .shaping.types import CallContext, ShapeInput, ShapeOutcome

__all__ = [
    "CallContext",
    "CompactionPlan",
    "OracleConfig",
    "ShapeInput",
    "ShapeOutcome",
    "ShapedTool",
    "VectorAgent",
    "plan_compaction",
]
