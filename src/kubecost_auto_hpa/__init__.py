"""KubeCost Auto-HPA - Cost-aware horizontal pod autoscaling for Kubernetes."""

import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)

__version__ = "0.1.1"
__author__ = "Santidelacarrera"

from kubecost_auto_hpa.config import Config, load_config
from kubecost_auto_hpa.evaluators import CostEvaluation, CostEvaluator
from kubecost_auto_hpa.scaler import HPAHandler, ScaleResult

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
