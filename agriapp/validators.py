"""Small server-side checks for optional marketplace file uploads."""

from django.core.exceptions import ValidationError


MAX_PRODUCT_IMAGE_SIZE = 5 * 1024 * 1024  # 5 MB
MAX_PRODUCT_PDF_SIZE = 10 * 1024 * 1024  # 10 MB


def validate_product_image_size(uploaded_file):
    """Keep product photos small enough for a typical mobile connection."""
    if uploaded_file.size > MAX_PRODUCT_IMAGE_SIZE:
        raise ValidationError('Choose a photo smaller than 5 MB.')


def validate_product_pdf(uploaded_file):
    """Accept a reasonably sized PDF whose contents look like a PDF file."""
    if uploaded_file.size > MAX_PRODUCT_PDF_SIZE:
        raise ValidationError('Choose a PDF smaller than 10 MB.')

    # Check the PDF signature as well as its extension; never trust a filename alone.
    # Existing model FieldFiles open lazily when read. Close handles opened here
    # (important on Windows), while preserving a new upload's open state/position.
    stored_file = getattr(uploaded_file, '_file', uploaded_file)
    was_open = stored_file is not None and not getattr(stored_file, 'closed', True)
    original_position = uploaded_file.tell() if was_open else None
    try:
        uploaded_file.seek(0)
        header = uploaded_file.read(1024)
    finally:
        if was_open:
            uploaded_file.seek(original_position)
        else:
            uploaded_file.close()

    if b'%PDF-' not in header:
        raise ValidationError('That file could not be opened as a PDF. Choose a valid PDF document.')
