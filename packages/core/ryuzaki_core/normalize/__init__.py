"""Text normalization: style-preserving view, PII-masked view, eligibility rules."""

from .eligibility import (
    EXCLUSION_REASONS,
    Eligibility,
    EligibilityConfig,
    ExclusionReason,
    classify,
)
from .views import (
    PLACEHOLDER_EMAIL,
    PLACEHOLDER_HANDLE,
    PLACEHOLDER_ID,
    PLACEHOLDER_NAME,
    PLACEHOLDER_PHONE,
    PLACEHOLDER_URL,
    MaskedText,
    mask_sensitive,
    style_view,
)

__all__ = [
    "EXCLUSION_REASONS",
    "PLACEHOLDER_EMAIL",
    "PLACEHOLDER_HANDLE",
    "PLACEHOLDER_ID",
    "PLACEHOLDER_NAME",
    "PLACEHOLDER_PHONE",
    "PLACEHOLDER_URL",
    "Eligibility",
    "EligibilityConfig",
    "ExclusionReason",
    "MaskedText",
    "classify",
    "mask_sensitive",
    "style_view",
]
