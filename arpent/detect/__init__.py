"""The underpriced detectors, one module per market.

Both pipelines used to live inline in `server.py`, ~750 lines of two tool
bodies in a 1800-line transport file, which made them unreachable from a test
without standing up FastMCP and easy to drift apart from the map's copy of the
same model. Here they are ordinary async functions: `server.py` keeps the tool
signature, the docstring the LLM reads and the response cache, and calls in.

The shared parts are shared on purpose. `discount.seller_discount` is reported
by both and had already drifted once; `scoring.grade_property` is the immo
model the map also uses.
"""
from __future__ import annotations

from . import cars, immo
from .discount import seller_discount

__all__ = ["cars", "immo", "seller_discount"]
