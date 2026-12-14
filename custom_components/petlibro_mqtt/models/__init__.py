"""Supported device models."""

from ..descriptions import ModelDefinition
from .pllb001 import PLLB001

MODELS: dict[str, ModelDefinition] = {model.model: model for model in (PLLB001,)}

__all__ = ["MODELS"]
