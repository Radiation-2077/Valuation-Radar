from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class FormulaDefinition:
    formula_id: str
    version: str
    latex: str
    description: str


@dataclass(frozen=True)
class ModelNode:
    node_id: str
    kind: str
    formula_id: str | None
    inputs: dict[str, str]
    output: float


@dataclass(frozen=True)
class ModelCalculation:
    outputs: dict[str, float]
    nodes: tuple[ModelNode, ...]


@dataclass(frozen=True)
class ModelInputs:
    values: dict[str, Any]
    refs: dict[str, str] = field(default_factory=dict)
    parameters: dict[str, Any] = field(default_factory=dict)
    market: str | None = None


ModelCalculator = Callable[[ModelInputs], ModelCalculation]


@dataclass(frozen=True)
class ModelDefinition:
    model_id: str
    version: str
    paths: frozenset[str]
    required_inputs: tuple[str, ...]
    output_keys: tuple[str, ...]
    formula: FormulaDefinition
    calculator: ModelCalculator
    parameter_defaults: dict[str, Any] = field(default_factory=dict)
