"""Parsing uploads into Messages, explicit speaker selection, corpus preparation."""

from .parsers import (
    ChatFormat,
    ParseConfig,
    ParseError,
    ParseResult,
    RawMessage,
    TimeBasis,
    decode_input,
    parse,
    parse_json_chat,
    parse_txt_chat,
    parse_txt_single,
)
from .prepare import (
    PreparedCorpus,
    View,
    below_message_floor,
    mask_messages,
    prepare_corpus,
    prepare_selection,
)
from .selection import (
    SpeakerSelection,
    SpeakerSelectionError,
    SpeakerSummary,
    group_by_speaker,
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
    "TimeBasis",
    "View",
    "below_message_floor",
    "decode_input",
    "group_by_speaker",
    "list_speakers",
    "mask_messages",
    "parse",
    "parse_json_chat",
    "parse_txt_chat",
    "parse_txt_single",
    "prepare_corpus",
    "prepare_selection",
    "select_speaker",
]
