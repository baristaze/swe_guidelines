"""A value where a type belongs."""

from acme.infra.buckets import UploadPart

part = UploadPart(number=1, size_bytes=5)


def number(held: part) -> int:
    return held.number
