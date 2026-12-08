"""Pure-Python core of the LIN monitor: types, protocol, LDF, codec, scheduler.

This package must never import Qt (PySide6) or ctypes, so it can be tested on
any machine. The rule is enforced by import-linter (see pyproject.toml).
"""

__version__ = "0.1.0"
