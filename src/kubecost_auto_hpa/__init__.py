"""KubeCost Auto-HPA - Cost-aware horizontal pod autoscaling for Kubernetes."""
from __future__ import annotations

import logging

from kubecost_auto_hpa.config import Config, load_config
from kubecost_auto_hpa.evaluators import CostEvaluation, CostEvaluator
from kubecost_auto_hpa.scaler import HPAHandler, ScaleResult

__version__ = "0.1.1"
__author__ = "Santidelacarrera"

# Library default: INFO with a plain, machine-parseable format. Apps can
# reconfigure logging after import without touching library modules.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)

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
