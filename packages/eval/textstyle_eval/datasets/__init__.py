"""Dataset adapters and integrity audit.

Adapters live in their own modules (synthetic_fixture, convokit_subreddit,
style_embedding_data); this package only re-exports the audit so that
`textstyle_eval.splits` can import it without a cycle.
"""

from .audit import AuditConfig, AuditResult, audit_messages, find_near_duplicate_pairs

__all__ = ["AuditConfig", "AuditResult", "audit_messages", "find_near_duplicate_pairs"]
