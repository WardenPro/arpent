from . import (
    leboncoin,  # noqa: F401  (side-effect register)
    seloger,  # noqa: F401  (side-effect register)
)
from .base import ScrapeAdapter, registry

__all__ = ["ScrapeAdapter", "registry"]
