"""A subscript of a value that has none."""

from acme.infra.buckets import UploadPart

UploadPart(number=1, size_bytes=5)[0]
