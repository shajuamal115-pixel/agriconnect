from django import forms
from django.core.exceptions import ValidationError
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User
from django.db import transaction
from django.core.validators import RegexValidator
from django.utils.translation import gettext_lazy as _

from .models import CommunityPost, Product, Profile
from .validators import validate_product_image_size, validate_product_pdf


def _translated_upload_validator(validator, messages):
    def validate(upload):
        try:
            validator(upload)
        except ValidationError as error:
            raise ValidationError([messages.get(message, message) for message in error.messages]) from error
    return validate


class ProductForm(forms.ModelForm):
    """Beginner-friendly form for creating and editing marketplace products."""
    image = forms.ImageField(
        label=_('Product photo (optional)'),
        required=False,
        error_messages={'invalid_image': _('We could not read that photo. Choose a JPG, PNG, or WebP image.')},
        widget=forms.FileInput(attrs={
            'class': 'visually-hidden file-upload-input',
            'accept': 'image/jpeg,image/png,image/webp',
            'aria-describedby': 'image-upload-help photo-status image-upload-error',
        }),
    )
    document = forms.FileField(
        label=_('PDF document (optional)'),
        required=False,
        error_messages={'invalid': _('Choose a PDF document smaller than 10 MB.')},
        widget=forms.FileInput(attrs={
            'class': 'form-input pdf-upload-input',
            'accept': 'application/pdf,.pdf',
            'aria-describedby': 'pdf-upload-help pdf-upload-status pdf-upload-error',
        }),
    )
    remove_image = forms.BooleanField(required=False)
    remove_document = forms.BooleanField(required=False)

    class Meta:
        model = Product
        fields = ["name", "category", "price", "quantity", "location", "pickup_landmark", "description", "image", "document"]
        labels = {"name": _('Product name'), "category": _('Category'), "price": _('Price'),
                  "quantity": _('Available quantity'), "location": _('Location'),
                  "pickup_landmark": _('Pickup landmark'), "description": _('Description')}
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input"}),
            "category": forms.TextInput(attrs={"class": "form-input"}),
            "price": forms.NumberInput(attrs={"class": "form-input", "step": "0.01", "min": "0"}),
            "quantity": forms.NumberInput(attrs={"class": "form-input", "min": "0"}),
            "location": forms.TextInput(attrs={"class": "form-input"}),
            "pickup_landmark": forms.TextInput(attrs={"class": "form-input"}),
            "description": forms.Textarea(attrs={"class": "form-input", "rows": 4}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        image_messages = {'Choose a photo smaller than 5 MB.': _('Choose a photo smaller than 5 MB.')}
        pdf_messages = {
            'Choose a PDF smaller than 10 MB.': _('Choose a PDF smaller than 10 MB.'),
            'That file could not be opened as a PDF. Choose a valid PDF document.': _('That file could not be opened as a PDF. Choose a valid PDF document.'),
        }
        self.fields['image'].validators = [
            _translated_upload_validator(validate_product_image_size, image_messages) if item is validate_product_image_size else item
            for item in self.fields['image'].validators
        ]
        self.fields['document'].validators = [
            _translated_upload_validator(validate_product_pdf, pdf_messages) if item is validate_product_pdf else item
            for item in self.fields['document'].validators
        ]
        # Remember the saved files before bound form data is cleaned or applied.
        self._saved_image_name = self.instance.image.name if self.instance.pk and self.instance.image else ''
        self._saved_document_name = self.instance.document.name if self.instance.pk and self.instance.document else ''
        self.fields['remove_image'].label = _('Remove saved photo')
        self.fields['remove_document'].label = _('Remove uploaded document')

    def save(self, commit=True):
        """Handle the optional remove controls without trusting any owner input."""
        product = super().save(commit=False)
        # An empty file input means "keep the existing file" unless Remove is checked.
        if not self.files.get(self.add_prefix('image')):
            product.image = None if self.cleaned_data.get('remove_image') else self._saved_image_name or None
        if not self.files.get(self.add_prefix('document')):
            product.document = None if self.cleaned_data.get('remove_document') else self._saved_document_name or None
        if commit:
            product.save()
            self.save_m2m()
        return product


class CommunityPostForm(forms.ModelForm):
    """Validated form for the fields a member may enter in a discussion."""

    class Meta:
        model = CommunityPost
        fields = ['topic', 'title', 'message']
        labels = {'topic': _('Topic'), 'title': _('Discussion title'), 'message': _('Your question or tip')}
        widgets = {
            'topic': forms.Select(attrs={'class': 'form-input'}),
            'title': forms.TextInput(attrs={'class': 'form-input'}),
            'message': forms.Textarea(attrs={'class': 'form-input', 'rows': 5}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        topic_labels = {
            'soil-health': _('Soil health'), 'pest-management': _('Pest management'),
            'market-access': _('Market access'), 'water-saving': _('Water saving'),
            'other': _('Other farming topic'),
        }
        self.fields['topic'].choices = [('', _('Choose a topic'))] + [
            (value, topic_labels.get(value, label)) for value, label in self.fields['topic'].choices if value
        ]
        # Give clear guidance while keeping the model's generated topic choices
        # and title maximum length as the source of truth.
        self.fields['title'].error_messages['required'] = _('Please enter a discussion title.')
        self.fields['message'].error_messages['required'] = _('Please enter your question or tip.')
        # Let clean_message provide a clear error for whitespace-only messages.
        self.fields['message'].strip = False

    def clean_message(self):
        message = self.cleaned_data['message']
        if not message.strip():
            raise forms.ValidationError(_('Please enter your question or tip.'))
        return message.strip()


class SignupForm(UserCreationForm):
    """Public signup form; staff and superuser fields are never exposed."""
    email = forms.EmailField(label=_('Email address'), widget=forms.EmailInput(attrs={"class": "form-input", "autocomplete": "email"}))
    role = forms.ChoiceField(
        choices=[(Profile.Role.FARMER, _('Farmer')), (Profile.Role.BUYER, _('Buyer'))],
        label=_('Account type'),
        widget=forms.Select(attrs={"class": "form-input"}),
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'email', 'role', 'password1', 'password2')

    def save(self, commit=True):
        """Save a hashed-password User and its selected Farmer/Buyer Profile."""
        user = super().save(commit=False)
        user.email = self.cleaned_data['email']
        if commit:
            with transaction.atomic():
                user.save()
                Profile.objects.create(user=user, role=self.cleaned_data['role'])
        return user


class AgriConnectLoginForm(AuthenticationForm):
    """Django's authentication form with the site's shared input styling."""
    username = forms.CharField(label=_('Username'), widget=forms.TextInput(attrs={
        'class': 'form-input', 'autofocus': True, 'autocomplete': 'username',
    }))
    password = forms.CharField(label=_('Password'), widget=forms.PasswordInput(attrs={
        'class': 'form-input', 'autocomplete': 'current-password',
    }))


class ProfileForm(forms.ModelForm):
    class Meta:
        model = Profile
        fields = ('phone_number', 'share_phone', 'communication_language')
        labels = {'phone_number': _('Phone number'), 'share_phone': _('Allow buyers to see my phone number'),
                  'communication_language': _('Preferred communication language')}
        widgets = {'phone_number': forms.TextInput(attrs={'class': 'form-input', 'autocomplete': 'tel'}),
                   'share_phone': forms.CheckboxInput(),
                   'communication_language': forms.Select(attrs={'class': 'form-input'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['communication_language'].choices = [
            (code, _(label)) for code, label in Profile.Language.choices
        ]
        self.fields['phone_number'].validators = [
            RegexValidator(r'^\+?[0-9][0-9 ()-]{6,18}[0-9]$', _('Enter a valid phone number.'))
        ]
