"""Deprecated alias of `ryuzaki_eval`, the package's name before the rename.

Kept for one release so pickled profiles and old imports that name `textstyle_eval.*` still load
(docs/notes/rename-to-ryuzaki.md). New code imports `ryuzaki_eval`. Remove after the next profile
rebuild.
"""

import sys
import warnings

import ryuzaki_eval
from ryuzaki_core._legacy import install_module_aliases

install_module_aliases()
warnings.warn("textstyle_eval is deprecated; import ryuzaki_eval", DeprecationWarning, stacklevel=2)
sys.modules[__name__] = ryuzaki_eval
