"""Deprecated alias of `ryuzaki_api`, the package's name before the rename.

Kept for one release so pickled profiles and old imports that name `textstyle_api.*` still load
(docs/notes/rename-to-ryuzaki.md). New code imports `ryuzaki_api`. Remove after the next profile
rebuild.
"""

import sys
import warnings

import ryuzaki_api
from ryuzaki_core._legacy import install_module_aliases

install_module_aliases()
warnings.warn("textstyle_api is deprecated; import ryuzaki_api", DeprecationWarning, stacklevel=2)
sys.modules[__name__] = ryuzaki_api
