"""Supported device models."""

from ..descriptions import ModelDefinition
from .pllb001 import PLLB001
from .plwf116 import PLWF116

MODELS: dict[str, ModelDefinition] = {
    model.model: model for model in (PLLB001, PLWF116)
}

__all__ = ["MODELS"]
