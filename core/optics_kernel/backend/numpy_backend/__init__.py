"""
NumPy backend — implements AbstractBackend using NumPy and SciPy.

The implementation is split across same-package modules by operation
category (creation, indexing, math, conic, linalg, interpolation, random,
misc); this module composes them into the concrete ``NumpyBackend``
class. See ``creation.py`` etc. for the actual method bodies.

The private modules are not mixins. They hold the compiled Numba code of
NumPy-only fast paths: ``_trace_kernel.py`` (the compiled trace plan),
``_aim.py`` (the paraxial aim directions) and ``_compiled_math.py`` (the
scalar math that both share). See the developer page "Performance
Internals".

Kramer Harrison, 2024, 2025
"""

from __future__ import annotations

from typing import Literal

import numpy as np

from core.optics_kernel.backend.base import AbstractBackend
from core.optics_kernel.backend.numpy_backend.conic import ConicMixin
from core.optics_kernel.backend.numpy_backend.creation import CreationMixin
from core.optics_kernel.backend.numpy_backend.indexing import IndexingMixin
from core.optics_kernel.backend.numpy_backend.interpolation import InterpolationMixin
from core.optics_kernel.backend.numpy_backend.linalg import LinalgMixin
from core.optics_kernel.backend.numpy_backend.math import MathMixin
from core.optics_kernel.backend.numpy_backend.misc import MiscMixin
from core.optics_kernel.backend.numpy_backend.random import RandomMixin


class NumpyBackend(
    ConicMixin,
    CreationMixin,
    IndexingMixin,
    MathMixin,
    LinalgMixin,
    InterpolationMixin,
    RandomMixin,
    MiscMixin,
    AbstractBackend,
):
    """Backend implementation using NumPy and SciPy.

    Attributes:
        _lib: The NumPy module (used by passthrough methods).
        _precision: Current floating-point precision string.
    """

    _lib = np
    _precision: Literal["float32", "float64"] = "float64"
