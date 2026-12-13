"""A return of the wrong type."""

from acme.infra.buckets import UploadPart


def first(parts: list[UploadPart]) -> UploadPart:
    return parts[0].number
