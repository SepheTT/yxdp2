"""Source channels that generic file paths must never resolve."""

PATIENT_RECORD_UPLOAD = "patient_record_upload"
PATIENT_RECORD_SNAPSHOT = "patient_record_snapshot"
PRIVATE_SOURCE_CHANNELS = ("external_facade", PATIENT_RECORD_UPLOAD, PATIENT_RECORD_SNAPSHOT)


def patient_source_pair(version="v", file="f"):
    """Closed source/channel pairs; unknown or mismatched sources fail closed."""
    return (f"(({version}.source_kind='pdf' AND {file}.source_channel='patient_record_upload') OR "
            f"({version}.source_kind='mda_medcase' AND {file}.source_channel='patient_record_snapshot'))")


def exclude_private_source_channels(column: str) -> str:
    """SQL predicate for a trusted source_channel column expression."""
    return " AND ".join(
        f"COALESCE({column}, '') <> '{channel}'" for channel in PRIVATE_SOURCE_CHANNELS
    )
