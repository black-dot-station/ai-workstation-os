"""Diagnose a stripped-down Windows: rules first, then a local LLM on the GPU."""

from ailang import Messages

__version__ = "0.1.0"

# Messages in the Windows display language (aidiag/locales/<language>.json); one instance for
# the whole package, so reload() switches every module at once.
_ = Messages("aidiag")
