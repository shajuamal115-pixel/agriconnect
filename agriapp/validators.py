"""Small server-side checks for optional marketplace file uploads."""

import warnings

from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError


MAX_PRODUCT_IMAGE_SIZE = 5 * 1024 * 1024  # 5 MB
MAX_PRODUCT_PDF_SIZE = 10 * 1024 * 1024  # 10 MB
MAX_PROFILE_IMAGE_SIZE = 2 * 1024 * 1024  # 2 MB


def validate_profile_image(uploaded_file):
    """Validate size, extension, and decoded image format for profile uploads."""
    if uploaded_file.size > MAX_PROFILE_IMAGE_SIZE:
        raise ValidationError('Choose a profile picture no larger than 2 MB.')

    filename = getattr(uploaded_file, 'name', '') or ''
    extension = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    allowed_extensions = {'jpg': 'JPEG', 'jpeg': 'JPEG', 'png': 'PNG', 'webp': 'WEBP'}
    expected_format = allowed_extensions.get(extension)
    if expected_format is None:
        raise ValidationError('Choose a JPG, JPEG, PNG, or WebP image.')

    stored_file = getattr(uploaded_file, '_file', uploaded_file)
    was_open = stored_file is not None and not getattr(stored_file, 'closed', True)
    original_position = uploaded_file.tell() if was_open else None
    try:
        uploaded_file.seek(0)
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            image = Image.open(uploaded_file)
            actual_format = image.format
            image.verify()
        if actual_format != expected_format:
            raise ValidationError('The image contents do not match the selected file format.')
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise ValidationError('That image is invalid or corrupted. Choose a valid JPG, PNG, or WebP image.') from error
    finally:
        if was_open:
            uploaded_file.seek(original_position)
        else:
            uploaded_file.close()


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
