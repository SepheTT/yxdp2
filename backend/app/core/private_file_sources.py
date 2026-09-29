"""Source channels that generic file paths must never resolve."""

PATIENT_RECORD_UPLOAD = "patient_record_upload"
PRIVATE_SOURCE_CHANNELS = ("external_facade", PATIENT_RECORD_UPLOAD)


def exclude_private_source_channels(column: str) -> str:
    """SQL predicate for a trusted source_channel column expression."""
    return " AND ".join(
        f"COALESCE({column}, '') <> '{channel}'" for channel in PRIVATE_SOURCE_CHANNELS
    )
