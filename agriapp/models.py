from django.db import models
from django.core.validators import MinValueValidator
from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.core.files.storage import default_storage
from django.db import transaction
from django.core.validators import RegexValidator
from uuid import uuid4
from pathlib import PurePosixPath
import re

from .validators import validate_product_image_size, validate_product_pdf, validate_profile_image


def _delete_uploaded_file(path):
    """Delete a no-longer-referenced upload after its database change commits.

    Do not swallow storage errors: silently retaining an old file hides cleanup
    failures. Callers close their file handles before this callback runs.
    """
    default_storage.delete(path)


def profile_image_upload_to(instance, filename):
    """Use an opaque unique filename; never reuse a client-supplied path."""
    extension = PurePosixPath(filename).suffix.lower()
    return f'profiles/{uuid4().hex}{extension}'


def _delete_generated_profile_image(path, exclude_profile_id=None):
    """Delete only an unused path matching this feature's generated format."""
    if not re.fullmatch(r'profiles/[0-9a-f]{32}\.(?:jpg|jpeg|png|webp)', path or ''):
        return
    references = Profile.objects.filter(image=path)
    if exclude_profile_id is not None:
        references = references.exclude(pk=exclude_profile_id)
    if not references.exists():
        _delete_uploaded_file(path)


class Profile(models.Model):
    """Extra account information for public Farmer and Buyer accounts."""

    class Role(models.TextChoices):
        FARMER = 'farmer', 'Farmer'
        BUYER = 'buyer', 'Buyer'
        STAFF = 'staff', 'Staff'

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='profile')
    image = models.ImageField(
        upload_to=profile_image_upload_to,
        validators=[validate_profile_image],
        blank=True,
        null=True,
    )
    role = models.CharField(max_length=10, choices=Role.choices, default=Role.BUYER)
    phone_number = models.CharField(max_length=20, blank=True, default='', validators=[RegexValidator(r'^\+?[0-9][0-9 ()-]{6,18}[0-9]$', 'Enter a valid phone number.')])
    share_phone = models.BooleanField(default=False)
    class Language(models.TextChoices):
        ENGLISH = 'en', 'English'
        MALAYALAM = 'ml', 'Malayalam'
        KANNADA = 'kn', 'Kannada'
        TAMIL = 'ta', 'Tamil'
        HINDI = 'hi', 'Hindi'
        TELUGU = 'te', 'Telugu'
    communication_language = models.CharField(max_length=2, choices=Language.choices, default=Language.ENGLISH)

    def __str__(self):
        return f'{self.user.username} ({self.get_role_display()})'

    @property
    def profile_image_url(self):
        """Return a URL only for a file that still exists in media storage."""
        if not self.image:
            return ''
        try:
            return self.image.url if self.image.storage.exists(self.image.name) else ''
        except (OSError, ValueError):
            return ''

    def save(self, *args, **kwargs):
        """Clean up only a replaced profile upload after its database commit."""
        old_name = ''
        if self.pk:
            old_name = type(self).objects.filter(pk=self.pk).values_list('image', flat=True).first() or ''
        try:
            with transaction.atomic(using=kwargs.get('using')):
                result = super().save(*args, **kwargs)
        except Exception:
            new_name = self.image.name if self.image else ''
            if new_name and new_name != old_name:
                _delete_generated_profile_image(new_name)
            raise

        new_name = self.image.name if self.image else ''
        if old_name and old_name != new_name:
            transaction.on_commit(
                lambda path=old_name, profile_id=self.pk: _delete_generated_profile_image(path, profile_id)
            )
        return result


class ProductTag(models.Model):
    name = models.CharField(max_length=40, unique=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class CommunityPost(models.Model):
    """A discussion shared by an authenticated AgriConnect community member."""

    class Topic(models.TextChoices):
        SOIL_HEALTH = 'soil-health', 'Soil health'
        PEST_MANAGEMENT = 'pest-management', 'Pest management'
        MARKET_ACCESS = 'market-access', 'Market access'
        WATER_SAVING = 'water-saving', 'Water saving'
        OTHER = 'other', 'Other farming topic'

    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='community_posts',
    )
    author_name = models.CharField(max_length=100)
    topic = models.CharField(max_length=30, choices=Topic.choices)
    title = models.CharField(max_length=200)
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title


class CommunityReply(models.Model):
    """A persistent reply attached to one community discussion."""

    post = models.ForeignKey(CommunityPost, on_delete=models.CASCADE, related_name='replies')
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='community_replies',
    )
    message = models.TextField(max_length=2000)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['created_at', 'pk']

    def __str__(self):
        return f'Reply to {self.post_id} by {self.author}'


class CommunityPostLike(models.Model):
    """A single user's like on a community post."""

    post = models.ForeignKey(CommunityPost, on_delete=models.CASCADE, related_name='likes')
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='community_post_likes',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('post', 'user'), name='unique_community_post_like'),
        ]

    def __str__(self):
        return f'Like on {self.post_id} by {self.user}'


class Product(models.Model):
    """A farm product offered in the AgriConnect marketplace."""
    tags = models.ManyToManyField(ProductTag, blank=True, related_name='products')
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='products',
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=150)
    category = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    quantity = models.PositiveIntegerField()
    location = models.CharField(max_length=150)
    pickup_landmark = models.CharField(
        max_length=200,
        blank=True,
        default='',
        help_text='Optional nearby landmark to help buyers find the pickup point.',
    )
    description = models.TextField()
    image = models.ImageField(
        upload_to='products/images/',
        validators=[
            FileExtensionValidator(['jpg', 'jpeg', 'png', 'webp'], message='Choose a JPG, PNG, or WebP photo.'),
            validate_product_image_size,
        ],
        blank=True,
        null=True,
    )
    document = models.FileField(
        upload_to='products/documents/',
        validators=[
            FileExtensionValidator(['pdf'], message='Choose a PDF document.'),
            validate_product_pdf,
        ],
        blank=True,
        null=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        """Remove replaced files after the database update has committed."""
        old_files = {}
        if self.pk:
            old_values = type(self).objects.filter(pk=self.pk).values('image', 'document').first()
            if old_values:
                old_files = old_values

        try:
            # Keep the database write atomic so a failed insert/update rolls back
            # before we remove any newly stored uploads.
            with transaction.atomic(using=kwargs.get('using')):
                result = super().save(*args, **kwargs)
        except Exception:
            # FileField storage writes happen before SQL. Remove only files newly
            # written by this failed save; never touch the previous saved files.
            for field_name in ('image', 'document'):
                file_field = getattr(self, field_name)
                new_name = file_field.name if file_field else ''
                old_name = old_files.get(field_name, '') or ''
                if new_name and new_name != old_name and getattr(file_field, '_committed', False):
                    _delete_uploaded_file(new_name)
            raise

        for field_name, old_name in old_files.items():
            new_name = getattr(self, field_name).name if getattr(self, field_name) else ''
            if old_name and old_name != new_name:
                transaction.on_commit(lambda path=old_name: _delete_uploaded_file(path))
        return result

    def delete(self, *args, **kwargs):
        """Clean up attached files after this product row is deleted."""
        file_names = [
            file_field.name for file_field in (self.image, self.document)
            if file_field and file_field.name
        ]
        result = super().delete(*args, **kwargs)
        for file_name in file_names:
            transaction.on_commit(lambda path=file_name: _delete_uploaded_file(path))
        return result

    def __str__(self):
        return self.name

class ProductReview(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name='reviews')
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='product_reviews')
    rating = models.PositiveSmallIntegerField()
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1) & models.Q(rating__lte=5),
                name='product_review_rating_1_to_5',
            ),
            models.UniqueConstraint(
                fields=('product', 'reviewer'),
                name='unique_product_review_per_reviewer',
            ),
        ]

    def __str__(self):
        return f'{self.product} - {self.rating}/5 by {self.reviewer}'

