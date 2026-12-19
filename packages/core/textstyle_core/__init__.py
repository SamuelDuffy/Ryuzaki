"""Deprecated alias of `ryuzaki_core`, the package's name before the rename.

Kept for one release so pickled profiles and old imports that name `textstyle_core.*` still load
(docs/notes/rename-to-ryuzaki.md). New code imports `ryuzaki_core`. Remove after the next profile
rebuild.
"""

import sys
import warnings

import ryuzaki_core
from ryuzaki_core._legacy import install_module_aliases

install_module_aliases()
warnings.warn("textstyle_core is deprecated; import ryuzaki_core", DeprecationWarning, stacklevel=2)
sys.modules[__name__] = ryuzaki_core
