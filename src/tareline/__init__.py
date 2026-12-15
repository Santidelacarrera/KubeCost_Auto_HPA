"""Tareline - Cost-aware horizontal pod autoscaling for Kubernetes."""
from __future__ import annotations

import logging

from tareline.config import Config, load_config
from tareline.evaluators import CostEvaluation, CostEvaluator
from tareline.scaler import HPAHandler, ScaleResult

__version__ = "0.5.0"
__author__ = "Santidelacarrera"

# A library must not configure the root logger on import (that overrides the
# host application's logging). Only a NullHandler is attached here; the CLI
# configures output in ``cli.main``.
logging.getLogger(__name__).addHandler(logging.NullHandler())

__all__ = [
    "Config",
    "CostEvaluation",
    "CostEvaluator",
    "HPAHandler",
    "ScaleResult",
    "__author__",
    "__version__",
    "load_config",
]
