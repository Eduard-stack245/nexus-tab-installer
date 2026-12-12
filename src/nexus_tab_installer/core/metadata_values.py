"""Permissive normalization of optional metadata (not security validation)."""


def metadata_int(value):
    """Keep the existing missing/invalid-number sentinel used in manifests and API metadata."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
