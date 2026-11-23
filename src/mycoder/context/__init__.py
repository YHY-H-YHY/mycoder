"""Context management (ch08): token estimate, tool-result offload, summary compaction.

Import the submodules directly. This package module stays empty on purpose: ``config``
imports ``context.limits``, and ``context.tokens`` imports ``providers.base``, which imports
``config``, so re-exporting here would create an import cycle.
"""
