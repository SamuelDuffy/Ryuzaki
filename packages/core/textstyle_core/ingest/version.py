"""Version of the core ingest pipeline (parsing, exclusion rules, tokenizer).

Bump INGEST_REVISION whenever parsing, exclusion classification or windowing behaviour
changes, so caches and reports keyed on PARSER_VERSION are invalidated.
"""

from ..windows import TOKENIZER_NAME

INGEST_REVISION = "1"
PARSER_VERSION = f"textstyle-core-ingest-{INGEST_REVISION}+{TOKENIZER_NAME}"
