"""An attribute the type does not have."""

from acme.infra.buckets import UploadPart

offset = UploadPart(number=1, size_bytes=5).offset
