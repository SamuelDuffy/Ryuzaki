"""Account identity basis (native-account-keys fix): what tells one account of an export apart
from another. A new module so no hashed Phase 01 contract changes; API responses that list
accounts carry it next to the account, and the core importers decide it
(`textstyle_core.ingest.parsers.identity_basis`)."""

from __future__ import annotations

from typing import Literal

IdentityBasis = Literal["native_id", "email_address", "display_name_only"]
"""What tells an account apart from the others in its export:
- ``native_id``: the platform's own account id (Telegram ``from_id``, Discord ``author.id``),
  so two people with the same display name are two accounts;
- ``email_address``: the sender address (email), which is itself the account key;
- ``display_name_only``: the export gives only a name (WhatsApp, Slack, chat text, mapped
  files, or a Telegram/Discord message without an id), so two people who used the same name
  in it cannot be told apart: same-name merging cannot be ruled out."""
