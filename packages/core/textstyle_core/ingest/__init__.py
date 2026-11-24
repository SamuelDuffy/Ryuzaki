"""Parsing uploads into Messages, explicit speaker selection, corpus preparation."""

from .parsers import (
    ChatFormat,
    ParseConfig,
    ParseError,
    ParseResult,
    RawMessage,
    decode_input,
    parse,
    parse_json_chat,
    parse_txt_chat,
    parse_txt_single,
)
from .prepare import PreparedCorpus, View, mask_messages, prepare_corpus
from .selection import (
    SpeakerSelection,
    SpeakerSelectionError,
    SpeakerSummary,
    list_speakers,
    select_speaker,
)
from .version import INGEST_REVISION, PARSER_VERSION

__all__ = [
    "INGEST_REVISION",
    "PARSER_VERSION",
    "ChatFormat",
    "ParseConfig",
    "ParseError",
    "ParseResult",
    "PreparedCorpus",
    "RawMessage",
    "SpeakerSelection",
    "SpeakerSelectionError",
    "SpeakerSummary",
    "View",
    "decode_input",
    "list_speakers",
    "mask_messages",
    "parse",
    "parse_json_chat",
    "parse_txt_chat",
    "parse_txt_single",
    "prepare_corpus",
    "select_speaker",
]
