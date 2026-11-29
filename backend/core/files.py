"""
Private file storage for sensitive uploads (patient documents, lab reports).

Files live under PRIVATE_MEDIA_ROOT, which has no public URL. They are only served through API views that check the
user's permission and write an audit entry. Uploads are checked for size, extension and real content type.
"""
import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible


class PrivateStorage(FileSystemStorage):
    def __init__(self, **kwargs):
        kwargs.setdefault("location", settings.PRIVATE_MEDIA_ROOT)
        kwargs.setdefault("base_url", None)
        super().__init__(**kwargs)

    def url(self, name):  # never expose a direct URL
        raise NotImplementedError("Private files are served through the API only.")


private_storage = PrivateStorage()


@deconstructible
class RandomFilename:
    """Store uploads as <folder>/<yyyy>/<mm>/<uuid>.<ext> so names never leak patient details or collide."""

    def __init__(self, folder: str):
        self.folder = folder

    def __call__(self, instance, filename):
        from django.utils import timezone

        ext = os.path.splitext(filename)[1].lower()[:10]
        now = timezone.now()
        return f"{self.folder}/{now:%Y}/{now:%m}/{uuid.uuid4().hex}{ext}"


# Signatures of the formats we accept (first bytes of the file).
_SIGNATURES = {
    ".pdf": [b"%PDF-"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
    ".webp": [b"RIFF"],
}
DOCUMENT_EXTENSIONS = tuple(_SIGNATURES)


@deconstructible
class SafeUploadValidator:
    """Reject files that are too large, have an unexpected extension, or whose content doesn't match the extension."""

    def __init__(self, max_mb: int = 10, extensions=DOCUMENT_EXTENSIONS):
        self.max_mb = max_mb
        self.extensions = tuple(extensions)

    def __call__(self, file):
        if file.size > self.max_mb * 1024 * 1024:
            raise ValidationError(f"File is too large (max {self.max_mb} MB).")
        ext = os.path.splitext(file.name)[1].lower()
        if ext not in self.extensions:
            raise ValidationError(f"Unsupported file type. Allowed: {', '.join(self.extensions)}.")
        head = file.read(16)
        file.seek(0)
        if not any(head.startswith(sig) for sig in _SIGNATURES.get(ext, [])):
            raise ValidationError("The file content does not match its extension.")
        if ext == ".webp" and head[8:12] != b"WEBP":
            raise ValidationError("The file content does not match its extension.")

    def __eq__(self, other):
        return isinstance(other, SafeUploadValidator) and (self.max_mb, self.extensions) == (other.max_mb, other.extensions)


def serve_private_file(field_file, download_name: str):
    """A streaming response for a private file (caller must check permissions first)."""
    from django.http import FileResponse

    ext = os.path.splitext(field_file.name)[1].lower()
    response = FileResponse(field_file.open("rb"), as_attachment=False, filename=f"{download_name}{ext}")
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response
