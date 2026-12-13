"""An operator the operands do not support."""

from acme.infra.buckets import UploadPart

UploadPart(number=1, size_bytes=5) + 1
