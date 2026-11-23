"""Synthetic fixture generator (task W1-A). CI-safe: no real messages."""

from .generator import (
    GENERATOR_VERSION,
    Persona,
    generate_messages,
    make_personas,
    write_fixtures,
)

__all__ = ["GENERATOR_VERSION", "Persona", "generate_messages", "make_personas", "write_fixtures"]
