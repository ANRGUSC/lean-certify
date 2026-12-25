"""Independent certification of Lean 4 projects."""

__version__ = "0.1.0"
SCHEMA_VERSION = "1.1.0"


class SetupError(Exception):
    """The request cannot be carried out as asked. The message says what to do."""
