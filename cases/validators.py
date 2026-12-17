"""A validator is a function that raises ValidationError when a value is not allowed.
It is attached to a model field with validators=[validate_scan]."""
import os

from django.core.exceptions import ValidationError

MAX_SCAN_BYTES = 5 * 1024 * 1024  # 5 MB

# The content type sent when staff open a stored scan.
SCAN_CONTENT_TYPES = {".pdf": "application/pdf", ".png": "image/png",
                      ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}

# The first bytes of each allowed file type. Checking them stops a renamed file
# (for example a program renamed to .pdf) from being accepted.
SIGNATURES = {
    ".pdf": [b"%PDF-"],
    ".png": [b"\x89PNG\r\n\x1a\n"],
    ".jpg": [b"\xff\xd8\xff"],
    ".jpeg": [b"\xff\xd8\xff"],
}


def validate_scan(upload):
    """Accept only real PDF, PNG or JPG files of at most 5 MB."""
    ext = os.path.splitext(upload.name)[1].lower()
    if ext not in SIGNATURES:
        raise ValidationError("Upload a PDF, JPG or PNG file.")
    if upload.size > MAX_SCAN_BYTES:
        raise ValidationError("The file is larger than 5 MB. Scan it at a lower resolution.")
    # Read the first 8 bytes, then go back to the start so Django can save the whole file.
    upload.seek(0)
    head = upload.read(8)
    upload.seek(0)
    if not any(head.startswith(sig) for sig in SIGNATURES[ext]):
        raise ValidationError(f"This file is not a real {ext[1:].upper()} file.")
