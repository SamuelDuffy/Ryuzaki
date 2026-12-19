"""Deprecated pre-rename names (textstyle_* -> ryuzaki_*), kept for one release.

Two things still use the old names after the rename (docs/notes/rename-to-ryuzaki.md):
- Pickled profile bundles and gate models record module paths such as
  `textstyle_core.calibration` and `textstyle_eval.fusion_run`, and the read-only research
  code under experiments/ imports `textstyle_core`, `textstyle_eval` and `textstyle_api`.
  `install_module_aliases` makes `textstyle_core.X` (and the other two) resolve to the SAME
  module objects as `ryuzaki_core.X`, so unpickled classes are the current classes.
- Operators may still export `TEXTSTYLE_*` settings. `migrate_legacy_env` moves each one to
  its `RYUZAKI_*` name (an explicit `RYUZAKI_*` value wins) and logs the variable NAME only,
  never its value.
"""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import logging
import os
import sys
from types import ModuleType

LEGACY_PACKAGES = {
    "textstyle_core": "ryuzaki_core",
    "textstyle_eval": "ryuzaki_eval",
    "textstyle_api": "ryuzaki_api",
}
LEGACY_ENV_PREFIX = "TEXTSTYLE_"
ENV_PREFIX = "RYUZAKI_"

log = logging.getLogger("ryuzaki_core.legacy")


class _AliasFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Resolves `textstyle_core.X` to the already-imported `ryuzaki_core.X` module."""

    def __init__(self) -> None:
        self._real_specs: dict[str, importlib.machinery.ModuleSpec | None] = {}

    def find_spec(
        self,
        fullname: str,
        path: object = None,  # noqa: ARG002 (MetaPathFinder signature)
        target: ModuleType | None = None,  # noqa: ARG002
    ) -> importlib.machinery.ModuleSpec | None:
        root, dot, _ = fullname.partition(".")
        if not dot or root not in LEGACY_PACKAGES:
            return None
        return importlib.util.spec_from_loader(fullname, self)

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType:
        root, _, rest = spec.name.partition(".")
        module = importlib.import_module(f"{LEGACY_PACKAGES[root]}.{rest}")
        self._real_specs[spec.name] = module.__spec__
        return module

    def exec_module(self, module: ModuleType) -> None:
        # The import system stamped the alias spec on the real module; put the real one back.
        alias = module.__spec__
        if alias is not None and alias.name in self._real_specs:
            module.__spec__ = self._real_specs.pop(alias.name)


def install_module_aliases() -> None:
    """Register the alias finder once (first in sys.meta_path, ahead of the path finder)."""
    if not any(isinstance(f, _AliasFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _AliasFinder())


def migrate_legacy_env() -> None:
    """Move each TEXTSTYLE_* variable to its RYUZAKI_* name, with a deprecation warning."""
    for old in sorted(k for k in os.environ if k.startswith(LEGACY_ENV_PREFIX)):
        new = ENV_PREFIX + old[len(LEGACY_ENV_PREFIX) :]
        value = os.environ.pop(old)
        if new in os.environ:
            log.warning("environment variable %s is deprecated and ignored: %s is set", old, new)
        else:
            os.environ[new] = value
            log.warning("environment variable %s is deprecated: rename it to %s", old, new)
