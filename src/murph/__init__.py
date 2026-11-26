"""Murph: asistente personal con cerebro multi-proveedor y herramientas."""

import os

# Evita que LiteLLM descargue el mapa de costes al importar (media segundo o más).
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

__version__ = "0.1.0"
