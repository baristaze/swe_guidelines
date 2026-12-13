"""An assignment to a field of a frozen model."""

from acme.infra.buckets import UploadPart

part = UploadPart(number=1, size_bytes=5)
part.number = 2
