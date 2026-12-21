"""Unified SoC development subsystem (ARM targets + Tiny_SoC).

Public entry point is ``hqbuddy -soc <subcommand> ...`` implemented in
``hqbuddy.soc.cli``.  Business modules in this package never call
``sys.exit`` and never mutate the process working directory or ``PATH``.
"""

import json
import os

__all__ = ["version_info"]


def version_info() -> dict:
    from .. import __version__
    return {"schema": 1, "version": __version__}
