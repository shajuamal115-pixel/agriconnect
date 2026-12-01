import re
import os
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from AgriConnect import settings as project_settings
from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import Permission, User
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from unittest import mock
from django.urls import reverse
from django.core.exceptions import ValidationError
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from PIL import Image

from .models import CommunityPost, CommunityPostLike, CommunityReply, Product, ProductReview, ProductTag, Profile
from .forms import ProductForm, ProductReviewForm


class ProductContactAndProfileTests(TestCase):
    def setUp(self):
        self.farmer = User.objects.create_user(username='contact_farmer', email='contact-farmer@example.com', password='FarmerPass!4826')
        self.profile = Profile.objects.create(user=self.farmer, role=Profile.Role.FARMER,
            phone_number='+91 98765 43210', share_phone=True, communication_language='ml')
        self.buyer = User.objects.create_user(username='contact_buyer', password='BuyerPass!4826')
        Profile.objects.create(user=self.buyer, role=Profile.Role.BUYER)
        self.product = Product.objects.create(owner=self.farmer, name='Contact coconuts', category='Produce',
            price=Decimal('50.00'), quantity=4, location='Kochi', pickup_landmark='Market gate',
            description='Fresh coconuts.')

    def test_public_detail_has_listing_but_never_phone_or_email(self):
        response = self.client.get(reverse('product_detail', args=[self.product.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Market gate')
        self.assertNotContains(response, '+91 98765 43210')
        self.assertNotContains(response, self.farmer.email)

    def test_buyer_sees_shared_phone_but_farmer_does_not(self):
        self.client.force_login(self.buyer)
        self.assertContains(self.client.get(reverse('product_detail', args=[self.product.pk])), 'tel:+91 98765 43210')
        self.client.force_login(self.farmer)
        self.assertNotContains(self.client.get(reverse('product_detail', args=[self.product.pk])), 'tel:+91')

    def test_phone_hidden_without_share_setting_or_phone_and_for_ownerless_listing(self):
        self.client.force_login(self.buyer)
        self.profile.share_phone = False
        self.profile.save()
        response = self.client.get(reverse('product_detail', args=[self.product.pk]))
        self.assertContains(response, 'has not enabled phone sharing')
        self.assertNotContains(response, '+91 98765 43210')
        self.profile.share_phone = True
        self.profile.phone_number = ''
        self.profile.save()
        self.assertContains(self.client.get(reverse('product_detail', args=[self.product.pk])), 'has not provided a phone number')
        self.product.owner = None
        self.product.save()
        self.assertContains(self.client.get(reverse('product_detail', args=[self.product.pk])), 'unavailable for this listing')

    def test_contact_login_redirect_returns_to_detail(self):
        response = self.client.get(reverse('product_detail', args=[self.product.pk]))
        self.assertContains(response, f"/login/?next=/products/{self.product.pk}/")


class ProductContactProfileAndImageTests(TestCase):
    def setUp(self):
        self.media_directory = TemporaryDirectory()
        media_settings = override_settings(MEDIA_ROOT=self.media_directory.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.addCleanup(self.media_directory.cleanup)
        self.user = User.objects.create_user(username='picture_owner', password='PicturePass!2486')
        self.profile = Profile.objects.create(user=self.user, role=Profile.Role.FARMER)
        self.other_user = User.objects.create_user(username='picture_other', password='OtherPass!2486')
        self.other_profile = Profile.objects.create(user=self.other_user, role=Profile.Role.BUYER)
        # Retain fixtures used by the pre-existing profile self-service tests below.
        self.farmer = self.user
        self.buyer = self.other_user

    @staticmethod
    def image_upload(name='farmer-photo.png', image_format='PNG', size=(40, 40)):
        output = BytesIO()
        Image.new('RGB', size, color=(73, 125, 81)).save(output, format=image_format)
        return SimpleUploadedFile(name, output.getvalue(), content_type=f'image/{image_format.lower()}')

    def upload(self, client=None, file=None):
        client = client or self.client
        return client.post(reverse('profile_image_upload'), {'image': file or self.image_upload()})

    def test_authenticated_user_can_upload_and_view_picture(self):
        self.client.force_login(self.user)
        response = self.upload(file=self.image_upload('portrait.webp', 'WEBP'))
        self.assertRedirects(response, reverse('profile'))
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.image.name.startswith('profiles/'))
        self.assertTrue(self.profile.image.storage.exists(self.profile.image.name))
        self.assertRegex(self.profile.image.name, r'^profiles/[0-9a-f]{32}\.webp$')
        page = self.client.get(reverse('profile'))
        self.assertContains(page, self.profile.image.url)
        self.assertContains(page, 'Change picture')
        self.assertContains(page, reverse('profile_image_remove'))

    def test_replacing_picture_deletes_only_the_old_generated_profile_file(self):
        self.client.force_login(self.user)
        self.upload(file=self.image_upload())
        self.profile.refresh_from_db()
        old_name = self.profile.image.name
        with self.captureOnCommitCallbacks(execute=True):
            response = self.upload(file=self.image_upload('replacement.jpg', 'JPEG'))
        self.assertRedirects(response, reverse('profile'))
        self.profile.refresh_from_db()
        self.assertNotEqual(old_name, self.profile.image.name)
        self.assertFalse(self.profile.image.storage.exists(old_name))
        self.assertTrue(self.profile.image.storage.exists(self.profile.image.name))

    def test_user_can_remove_picture_and_sees_default_avatar(self):
        self.client.force_login(self.user)
        self.upload()
        self.profile.refresh_from_db()
        old_name = self.profile.image.name
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse('profile_image_remove'))
        self.assertRedirects(response, reverse('profile'))
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.image)
        self.assertFalse(self.profile.image.storage.exists(old_name))
        self.assertContains(self.client.get(reverse('profile')), 'images/avatar-placeholder.svg')

    def test_profile_image_displays_in_navigation_posts_and_replies(self):
        self.client.force_login(self.user)
        self.upload()
        self.profile.refresh_from_db()
        post = CommunityPost.objects.create(
            author=self.user, author_name=self.user.username,
            topic=CommunityPost.Topic.OTHER, title='Profile image discussion', message='A post.',
        )
        no_picture_user = User.objects.create_user(username='picture_default', password='DefaultPass!2486')
        reply = CommunityReply.objects.create(post=post, author=no_picture_user, message='A reply.')
        self.client.force_login(self.other_user)
        self.other_profile.image = self.image_upload()
        self.other_profile.save()
        response = self.client.get(reverse('community'))
        self.assertContains(response, self.profile.image.url)
        self.assertContains(response, self.other_profile.image.url)
        self.assertContains(response, 'images/avatar-placeholder.svg')
        self.assertContains(self.client.get(reverse('profile')), self.other_profile.image.url)

    def test_rejects_unsupported_and_corrupted_files_without_replacing_saved_image(self):
        self.client.force_login(self.user)
        self.upload()
        self.profile.refresh_from_db()
        saved_name = self.profile.image.name
        for upload, expected_error in (
            (self.image_upload('animation.gif', 'GIF'), 'Choose a JPG, JPEG, PNG, or WebP image.'),
            (SimpleUploadedFile('corrupted.jpg', b'not a jpeg image', content_type='image/jpeg'), 'That image is invalid or corrupted.'),
        ):
            with self.subTest(filename=upload.name):
                response = self.upload(file=upload)
                self.assertEqual(response.status_code, 400)
                self.assertContains(response, expected_error, status_code=400)
                self.profile.refresh_from_db()
                self.assertEqual(self.profile.image.name, saved_name)

    def test_rejects_valid_image_larger_than_two_megabytes(self):
        self.client.force_login(self.user)
        output = BytesIO()
        noise = Image.frombytes('RGB', (1050, 1050), os.urandom(1050 * 1050 * 3))
        noise.save(output, format='PNG', compress_level=0)
        self.assertGreater(len(output.getvalue()), 2 * 1024 * 1024)
        oversized = SimpleUploadedFile('large.png', output.getvalue(), content_type='image/png')
        response = self.upload(file=oversized)
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, 'no larger than 2 MB', status_code=400)
        self.profile.refresh_from_db()
        self.assertFalse(self.profile.image)

    def test_upload_requires_authentication_and_cannot_target_another_user(self):
        response = self.upload()
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response.url)
        self.client.force_login(self.user)
        self.client.post(reverse('profile_image_upload'), {
            'user': self.other_user.pk, 'image': self.image_upload(),
        })
        self.profile.refresh_from_db()
        self.other_profile.refresh_from_db()
        self.assertTrue(self.profile.image)
        self.assertFalse(self.other_profile.image)
        self.client.force_login(self.other_user)
        self.client.post(reverse('profile_image_remove'), {'user': self.user.pk})
        self.profile.refresh_from_db()
        self.assertTrue(self.profile.image)

    def test_image_routes_require_post_and_csrf(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(reverse('profile_image_upload')).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(reverse('profile_image_upload'), {'image': self.image_upload()}).status_code, 403)
        self.assertEqual(csrf_client.post(reverse('profile_image_remove')).status_code, 403)

    def test_existing_profile_fields_continue_to_save(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('profile'), {
            'phone_number': '+91 98765 43210', 'share_phone': 'on', 'communication_language': 'ml',
        })
        self.assertRedirects(response, reverse('profile'))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.phone_number, '+91 98765 43210')
        self.assertTrue(self.profile.share_phone)
        self.assertEqual(self.profile.communication_language, 'ml')

    def test_profile_edit_is_self_service_and_keeps_role_fixed(self):
        self.client.force_login(self.farmer)
        response = self.client.post(reverse('profile'), {'phone_number': '9876543210', 'share_phone': '',
            'communication_language': 'ta', 'role': 'buyer'})
        self.assertRedirects(response, reverse('profile'))
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.role, Profile.Role.FARMER)
        self.assertEqual(self.profile.communication_language, 'ta')
        self.assertFalse(self.profile.share_phone)

    def test_admin_without_profile_can_open_profile_and_gets_safe_profile(self):
        admin = User.objects.create_superuser(username='profile_admin', email='profile-admin@example.com', password='AdminPass!4826')
        self.client.force_login(admin)
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'My Profile')
        profile = Profile.objects.get(user=admin)
        self.assertEqual(profile.role, Profile.Role.STAFF)
        self.assertTrue(admin.is_superuser)
        self.assertTrue(admin.is_staff)
        self.assertNotIn('role', response.context['form'].fields)

    def test_staff_without_profile_can_open_profile(self):
        staff = User.objects.create_user(username='profile_staff', is_staff=True)
        self.client.force_login(staff)
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        profile = Profile.objects.get(user=staff)
        self.assertEqual(profile.role, Profile.Role.STAFF)

    def test_ordinary_user_profile_route_and_navigation_link(self):
        self.client.force_login(self.farmer)
        response = self.client.get(reverse('profile'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f'href="{reverse("profile")}"')

    def test_phone_validator_accepts_indian_and_international_and_rejects_short_values(self):
        field = Profile._meta.get_field('phone_number')
        field.run_validators('+91 98765 43210')
        field.run_validators('+1 (415) 555-2671')
        with self.assertRaises(ValidationError):
            field.run_validators('123')

    def test_six_website_languages_are_configured_and_set_language_persists(self):
        self.assertEqual({code for code, _ in settings.LANGUAGES}, {'en', 'ml', 'kn', 'ta', 'hi', 'te'})
        translated_home_labels = {'en': 'Home', 'ml': 'ഹോം', 'kn': 'ಮುಖಪುಟ',
                                  'ta': 'முகப்பு', 'hi': 'होम', 'te': 'హోమ్'}
        for code, _label in settings.LANGUAGES:
            with self.subTest(language=code):
                response = self.client.post(reverse('set_language'), {'language': code, 'next': reverse('home')})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.cookies['django_language'].value, code)
                page = self.client.get(reverse('home'))
                self.assertContains(page, translated_home_labels[code])
                self.assertContains(page, f'<option value="{code}" selected>')

    def test_javascript_catalog_uses_the_selected_language(self):
        expected = {'en': 'products.', 'ml': 'ഉൽപ്പന്നങ്ങൾ.', 'kn': 'ಉತ್ಪನ್ನಗಳು.',
                    'ta': 'தயாரிப்புகள்.', 'hi': 'उत्पाद।', 'te': 'ఉత్పత్తులు.'}
        for code, text in expected.items():
            with self.subTest(language=code):
                self.client.post(reverse('set_language'), {'language': code, 'next': reverse('home')})
                response = self.client.get(reverse('javascript-catalog'))
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, text.encode('unicode_escape').decode('ascii'))


class ProductTagAndReviewSchemaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='review_buyer')
        self.product = Product.objects.create(
            name='Schema test beans', category='Grains', price=Decimal('25.00'),
            quantity=3, location='Idukki', description='A schema test product.',
        )

    def test_product_tags_are_many_to_many(self):
        tag = ProductTag.objects.create(name='Organic')
        self.product.tags.add(tag)
        self.assertEqual(list(self.product.tags.all()), [tag])
        self.assertEqual(list(tag.products.all()), [self.product])

    def test_review_rating_check_and_unique_reviewer_constraint(self):
        review = ProductReview(product=self.product, reviewer=self.user, rating=5)
        review.full_clean()
        review.save()

        duplicate = ProductReview(product=self.product, reviewer=self.user, rating=4)
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

        invalid_rating = ProductReview(
            product=self.product, reviewer=User.objects.create_user(username='second_reviewer'), rating=6,
        )
        with self.assertRaises(ValidationError):
            invalid_rating.full_clean()


class ProductTagsAndReviewFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.farmer = User.objects.create_user(username='tag_review_farmer')
        Profile.objects.create(user=cls.farmer, role=Profile.Role.FARMER)
        cls.buyer = User.objects.create_user(username='tag_review_buyer')
        Profile.objects.create(user=cls.buyer, role=Profile.Role.BUYER)
        cls.other_buyer = User.objects.create_user(username='tag_review_other_buyer')
        Profile.objects.create(user=cls.other_buyer, role=Profile.Role.BUYER)
        cls.product = Product.objects.create(
            owner=cls.farmer, name='Tagged beans', category='Grains', price=Decimal('42.00'),
            quantity=14, location='Idukki', description='Locally harvested beans.',
        )

    def product_data(self, **overrides):
        data = {
            'name': 'Tagged beans', 'category': 'Grains', 'price': '42.00', 'quantity': '14',
            'location': 'Idukki', 'pickup_landmark': '', 'description': 'Locally harvested beans.',
            'tags': '',
        }
        data.update(overrides)
        return data

    def test_farmer_can_create_and_assign_deduplicated_tags(self):
        self.client.force_login(self.farmer)
        response = self.client.post(reverse('product_create'), self.product_data(
            name='New tagged crop', tags='Organic, Local, organic',
        ))
        self.assertRedirects(response, reverse('product_list') + '?success=created')
        product = Product.objects.get(name='New tagged crop')
        self.assertEqual(set(product.tags.values_list('name', flat=True)), {'Organic', 'Local'})

    def test_editing_tags_reuses_existing_tag_and_replaces_only_that_products_links(self):
        organic = ProductTag.objects.create(name='Organic')
        protected_tag = ProductTag.objects.create(name='For another listing')
        other_product = Product.objects.create(
            owner=self.farmer, name='Other tagged crop', category='Produce', price=Decimal('20.00'),
            quantity=2, location='Idukki', description='A second listing.',
        )
        other_product.tags.add(protected_tag)
        self.product.tags.add(organic)

        self.client.force_login(self.farmer)
        edit_page = self.client.get(reverse('product_update', args=[self.product.pk]))
        self.assertContains(edit_page, 'name="tags"')
        self.assertContains(edit_page, 'value="Organic"')
        response = self.client.post(
            reverse('product_update', args=[self.product.pk]),
            self.product_data(tags='organic, Rain-fed'),
        )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.assertEqual(set(self.product.tags.values_list('name', flat=True)), {'Organic', 'Rain-fed'})
        self.assertEqual(list(other_product.tags.all()), [protected_tag])
        self.assertEqual(ProductTag.objects.filter(name__iexact='organic').count(), 1)

    def test_tag_validation_limits_size_and_count(self):
        data = self.product_data(tags='x' * 41)
        form = ProductForm(data=data)
        self.assertFalse(form.is_valid())
        self.assertIn('tags', form.errors)

        form = ProductForm(data=self.product_data(tags=', '.join(f'Tag{i}' for i in range(11))))
        self.assertFalse(form.is_valid())
        self.assertIn('tags', form.errors)

    def test_buyer_cannot_change_product_tags_manually(self):
        self.client.force_login(self.buyer)
        response = self.client.post(
            reverse('product_update', args=[self.product.pk]), self.product_data(tags='Unauthorized'),
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(ProductTag.objects.filter(name='Unauthorized').exists())

    def test_product_detail_shows_tags(self):
        self.product.tags.create(name='Shade-grown')
        response = self.client.get(reverse('product_detail', args=[self.product.pk]))
        self.assertContains(response, 'Shade-grown')
        self.assertContains(response, 'Product tags')

    def test_buyer_review_persists_and_appears_in_detail_after_refresh(self):
        self.client.force_login(self.buyer)
        url = reverse('product_review_create', args=[self.product.pk])
        response = self.client.post(url, {'rating': '5', 'comment': 'Fresh and well packed.'})
        self.assertRedirects(response, reverse('product_detail', args=[self.product.pk]) + '#product-reviews')
        review = ProductReview.objects.get(product=self.product, reviewer=self.buyer)
        self.assertEqual((review.rating, review.comment), (5, 'Fresh and well packed.'))
        refreshed = self.client.get(reverse('product_detail', args=[self.product.pk]))
        self.assertContains(refreshed, 'Fresh and well packed.')
        self.assertContains(refreshed, 'Average rating: 5.0/5 from 1 review')
        self.assertContains(refreshed, 'Your review')

    def test_review_form_rejects_ratings_outside_one_to_five(self):
        for rating in ('0', '6', 'not-a-rating'):
            with self.subTest(rating=rating):
                form = ProductReviewForm(data={'rating': rating, 'comment': ''})
                self.assertFalse(form.is_valid())
                self.assertIn('rating', form.errors)

    def test_buyer_can_edit_and_delete_only_their_own_review(self):
        review = ProductReview.objects.create(
            product=self.product, reviewer=self.buyer, rating=3, comment='Original review.',
        )
        self.client.force_login(self.other_buyer)
        self.assertEqual(self.client.post(
            reverse('product_review_edit', args=[review.pk]), {'rating': '1', 'comment': 'Changed.'},
        ).status_code, 403)
        self.assertEqual(self.client.post(reverse('product_review_delete', args=[review.pk])).status_code, 403)
        review.refresh_from_db()
        self.assertEqual((review.rating, review.comment), (3, 'Original review.'))

        self.client.force_login(self.buyer)
        edit_response = self.client.post(
            reverse('product_review_edit', args=[review.pk]), {'rating': '4', 'comment': 'Updated review.'},
        )
        self.assertRedirects(edit_response, reverse('product_detail', args=[self.product.pk]) + '#product-reviews')
        review.refresh_from_db()
        self.assertEqual((review.rating, review.comment), (4, 'Updated review.'))
        delete_response = self.client.post(reverse('product_review_delete', args=[review.pk]))
        self.assertRedirects(delete_response, reverse('product_detail', args=[self.product.pk]) + '#product-reviews')
        self.assertFalse(ProductReview.objects.filter(pk=review.pk).exists())

    def test_only_other_buyers_can_create_one_review_per_product(self):
        self.client.force_login(self.farmer)
        self.assertEqual(self.client.post(
            reverse('product_review_create', args=[self.product.pk]), {'rating': '5', 'comment': ''},
        ).status_code, 403)
        self.client.force_login(self.buyer)
        self.client.post(reverse('product_review_create', args=[self.product.pk]), {'rating': '4', 'comment': ''})
        duplicate = self.client.post(
            reverse('product_review_create', args=[self.product.pk]), {'rating': '2', 'comment': 'Duplicate'},
        )
        self.assertRedirects(duplicate, reverse('product_detail', args=[self.product.pk]) + '#product-reviews')
        self.assertEqual(ProductReview.objects.filter(product=self.product, reviewer=self.buyer).count(), 1)

    def test_anonymous_review_write_redirects_and_write_routes_require_post(self):
        create_url = reverse('product_review_create', args=[self.product.pk])
        self.assertEqual(self.client.post(create_url, {'rating': '5'}).status_code, 302)
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(create_url).status_code, 405)
        self.assertEqual(ProductReview.objects.count(), 0)

    def test_invalid_review_submission_renders_field_error_without_saving(self):
        self.client.force_login(self.buyer)
        response = self.client.post(
            reverse('product_review_create', args=[self.product.pk]), {'rating': '9', 'comment': 'Invalid.'},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn('rating', response.context['review_form'].errors)
        self.assertFalse(ProductReview.objects.exists())


class AgriConnectAuthenticationAndProductTests(TestCase):
    """Verify signup, authentication, role permissions, and Lab 4 product flows."""

    farmer_password = 'FarmerPass!4826'

    def setUp(self):
        self.farmer = User.objects.create_user(username='farmer_one', password=self.farmer_password)
        Profile.objects.create(user=self.farmer, role=Profile.Role.FARMER)
        self.other_farmer = User.objects.create_user(username='farmer_two', password='OtherPass!4826')
        Profile.objects.create(user=self.other_farmer, role=Profile.Role.FARMER)
        self.buyer = User.objects.create_user(username='buyer_one', password='BuyerPass!4826')
        Profile.objects.create(user=self.buyer, role=Profile.Role.BUYER)
        self.admin = User.objects.create_superuser(
            username='site_admin', email='admin@example.com', password='AdminPass!4826'
        )
        self.owned_product = self.make_product(owner=self.other_farmer, name='Other farm carrots')
        self.legacy_product = self.make_product(owner=None, name='Legacy tomatoes')

    def make_product(self, owner, name='Green tomatoes'):
        return Product.objects.create(
            owner=owner, name=name, category='Fresh produce', price=Decimal('80.00'),
            quantity=25, location='Palakkad', description='Freshly harvested produce.',
        )

    def product_data(self, **changes):
        data = {
            'name': 'Organic rice', 'category': 'Grains', 'price': '64.50',
            'quantity': '40', 'location': 'Thrissur', 'description': 'New season rice.',
        }
        data.update(changes)
        return data

    def test_farmer_signup_creates_hashed_user_and_farmer_profile(self):
        response = self.client.post(reverse('signup'), {
            'username': 'new_grower', 'email': 'grower@example.com', 'role': 'farmer',
            'password1': 'StrongHarvest!842', 'password2': 'StrongHarvest!842',
        })
        self.assertRedirects(response, reverse('login'))
        user = User.objects.get(username='new_grower')
        self.assertTrue(user.check_password('StrongHarvest!842'))
        self.assertNotEqual(user.password, 'StrongHarvest!842')
        self.assertEqual(user.profile.role, Profile.Role.FARMER)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_buyer_signup_creates_buyer_profile(self):
        response = self.client.post(reverse('signup'), {
            'username': 'new_buyer', 'email': 'buyer@example.com', 'role': 'buyer',
            'password1': 'FreshMarket!842', 'password2': 'FreshMarket!842',
        })
        self.assertRedirects(response, reverse('login'))
        self.assertEqual(User.objects.get(username='new_buyer').profile.role, Profile.Role.BUYER)

    def test_signup_rejects_admin_role_and_password_mismatch(self):
        response = self.client.post(reverse('signup'), {
            'username': 'trying_admin', 'email': 'try@example.com', 'role': 'admin',
            'password1': 'StrongHarvest!842', 'password2': 'Different!842',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username='trying_admin').exists())
        self.assertContains(response, 'Select a valid choice')
        self.assertIn('password2', response.context['form'].errors)
        self.assertNotIn('is_staff', response.context['form'].fields)
        self.assertNotIn('is_superuser', response.context['form'].fields)

    def test_signup_rejects_duplicate_username(self):
        response = self.client.post(reverse('signup'), {
            'username': 'farmer_one', 'email': 'duplicate@example.com', 'role': 'buyer',
            'password1': 'FreshMarket!842', 'password2': 'FreshMarket!842',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(User.objects.filter(username='farmer_one').count(), 1)

    def test_valid_login_works(self):
        response = self.client.post(reverse('login'), {
            'username': 'farmer_one', 'password': self.farmer_password,
        })
        self.assertRedirects(response, reverse('product_list'))
        self.assertEqual(int(self.client.session['_auth_user_id']), self.farmer.pk)

    def test_invalid_login_is_rejected(self):
        response = self.client.post(reverse('login'), {
            'username': 'farmer_one', 'password': 'wrong-password',
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(response, 'username or password was not accepted')

    def test_logout_is_post_only_and_logs_out(self):
        self.client.force_login(self.farmer)
        self.assertEqual(self.client.get(reverse('logout')).status_code, 405)
        response = self.client.post(reverse('logout'))
        self.assertRedirects(response, reverse('home'))
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_logout_form_requires_csrf_token(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.farmer)
        page = csrf_client.get(reverse('home'))
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        blocked = csrf_client.post(reverse('logout'))
        self.assertEqual(blocked.status_code, 403)
        token = csrf_client.cookies['csrftoken'].value
        logged_out = csrf_client.post(reverse('logout'), HTTP_X_CSRFTOKEN=token)
        self.assertRedirects(logged_out, reverse('home'))

    def test_anonymous_user_is_redirected_from_product_creation(self):
        for route in (
            reverse('product_create'),
            reverse('product_update', args=[self.owned_product.pk]),
            reverse('product_delete', args=[self.owned_product.pk]),
        ):
            response = self.client.get(route)
            self.assertRedirects(response, reverse('login') + '?' + urlencode({'next': route}))

    def test_farmer_creates_product_with_their_own_id(self):
        self.client.force_login(self.farmer)
        data = self.product_data(owner=str(self.other_farmer.pk))
        response = self.client.post(reverse('product_create'), data)
        self.assertRedirects(response, reverse('product_list') + '?success=created')
        product = Product.objects.get(name='Organic rice')
        self.assertEqual(product.owner, self.farmer)

    def test_invalid_product_input_is_not_saved(self):
        self.client.force_login(self.farmer)
        response = self.client.post(
            reverse('product_create'), self.product_data(price='-1.00', quantity='-2')
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Product.objects.filter(name='Organic rice').count(), 0)
        self.assertContains(response, 'Ensure this value is greater than or equal to 0')

    def test_farmer_cannot_edit_another_farmers_product(self):
        self.client.force_login(self.farmer)
        response = self.client.post(
            reverse('product_update', args=[self.owned_product.pk]), self.product_data(name='Changed')
        )
        self.assertEqual(response.status_code, 403)
        self.owned_product.refresh_from_db()
        self.assertEqual(self.owned_product.name, 'Other farm carrots')

    def test_farmer_cannot_delete_another_farmers_product(self):
        self.client.force_login(self.farmer)
        response = self.client.post(reverse('product_delete', args=[self.owned_product.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Product.objects.filter(pk=self.owned_product.pk).exists())

    def test_farmer_delete_form_requires_csrf_token(self):
        product = self.make_product(owner=self.farmer, name='My cucumbers')
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.farmer)
        url = reverse('product_delete', args=[product.pk])
        page = csrf_client.get(url)
        self.assertContains(page, 'name="csrfmiddlewaretoken"')
        response = csrf_client.post(url)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Product.objects.filter(pk=product.pk).exists())

    def test_buyer_cannot_create_edit_or_delete_products(self):
        self.client.force_login(self.buyer)
        create_response = self.client.get(reverse('product_create'))
        edit_response = self.client.get(reverse('product_update', args=[self.owned_product.pk]))
        delete_response = self.client.post(reverse('product_delete', args=[self.owned_product.pk]))
        self.assertEqual(create_response.status_code, 403)
        self.assertEqual(edit_response.status_code, 403)
        self.assertEqual(delete_response.status_code, 403)
        self.assertTrue(Product.objects.filter(pk=self.owned_product.pk).exists())

    def test_buyer_can_browse_marketplace_without_management_controls(self):
        self.client.force_login(self.buyer)
        response = self.client.get(reverse('product_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Other farm carrots')
        self.assertNotContains(response, f'href=\"{reverse('product_update', args=[self.owned_product.pk])}\"')
        self.assertNotContains(response, f'href=\"{reverse('product_delete', args=[self.owned_product.pk])}\"')

    def test_buyer_cannot_access_django_admin(self):
        self.client.force_login(self.buyer)
        response = self.client.get(reverse('admin:index'))
        self.assertIn(response.status_code, (302, 403))

    def test_superuser_can_manage_any_product(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse('product_create'), self.product_data(name='Admin listed beans')
        )
        self.assertRedirects(response, reverse('product_list') + '?success=created')
        created = Product.objects.get(name='Admin listed beans')
        self.assertEqual(created.owner, self.admin)
        update_response = self.client.post(
            reverse('product_update', args=[self.owned_product.pk]), self.product_data(name='Admin edit')
        )
        self.assertRedirects(update_response, reverse('product_list') + '?success=updated')
        delete_response = self.client.post(reverse('product_delete', args=[self.owned_product.pk]))
        self.assertRedirects(delete_response, reverse('product_list') + '?success=deleted')

    def test_staff_with_product_permissions_can_manage_any_product(self):
        staff = User.objects.create_user(username='catalog_staff', password='StaffPass!4826', is_staff=True)
        permissions = Permission.objects.filter(codename__in=(
            'add_product', 'change_product', 'delete_product', 'view_product',
        ))
        staff.user_permissions.add(*permissions)
        self.client.force_login(staff)
        response = self.client.post(
            reverse('product_update', args=[self.owned_product.pk]), self.product_data(name='Staff edit')
        )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.owned_product.refresh_from_db()
        self.assertEqual(self.owned_product.name, 'Staff edit')

    def test_lab_four_marketplace_and_owner_crud_remain_available(self):
        self.client.force_login(self.farmer)
        listing = self.client.get(reverse('product_list'))
        self.assertEqual(listing.status_code, 200)
        self.assertContains(listing, 'Legacy tomatoes')
        self.assertContains(listing, 'Other farm carrots')

        create = self.client.post(reverse('product_create'), self.product_data())
        self.assertRedirects(create, reverse('product_list') + '?success=created')
        product = Product.objects.get(name='Organic rice')
        edit = self.client.post(
            reverse('product_update', args=[product.pk]), self.product_data(name='Updated rice')
        )
        self.assertRedirects(edit, reverse('product_list') + '?success=updated')
        delete = self.client.post(reverse('product_delete', args=[product.pk]))
        self.assertRedirects(delete, reverse('product_list') + '?success=deleted')
        self.assertFalse(Product.objects.filter(pk=product.pk).exists())

    def test_legacy_ownerless_product_is_preserved_and_admin_manageable(self):
        self.assertIsNone(self.legacy_product.owner)
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse('product_update', args=[self.legacy_product.pk]),
            self.product_data(name='Admin updated legacy product'),
        )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.legacy_product.refresh_from_db()
        self.assertEqual(self.legacy_product.name, 'Admin updated legacy product')


class ProductOwnershipMigrationTests(TransactionTestCase):
    """Prove an existing pre-ownership Product row survives the nullable-FK migration."""

    reset_sequences = True

    def test_existing_product_row_survives_ownership_migration(self):
        before = ('agriapp', '0001_initial')
        after = ('agriapp', '0002_product_owner_profile')
        executor = MigrationExecutor(connection)
        try:
            executor.migrate([before])
            old_apps = executor.loader.project_state([before]).apps
            OldProduct = old_apps.get_model('agriapp', 'Product')
            product = OldProduct.objects.create(
                name='Previously listed beans', category='Grains', price=Decimal('42.00'),
                quantity=12, location='Idukki', description='Existing Lab 4 data.',
            )
            product_id = product.pk

            executor = MigrationExecutor(connection)
            executor.migrate([after])
            new_apps = executor.loader.project_state([after]).apps
            MigratedProduct = new_apps.get_model('agriapp', 'Product')
            retained = MigratedProduct.objects.get(pk=product_id)
            self.assertEqual(retained.name, 'Previously listed beans')
            self.assertIsNone(retained.owner_id)
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())


class ProductDocumentEditTests(TestCase):
    """Check existing PDF display, replacement, removal, and buyer access."""

    def setUp(self):
        self.media_directory = TemporaryDirectory()
        self.addCleanup(self.media_directory.cleanup)
        self.media_settings = override_settings(MEDIA_ROOT=self.media_directory.name)
        self.media_settings.enable()
        self.addCleanup(self.media_settings.disable)

        self.farmer = User.objects.create_user(username='document_farmer', password='FarmerPass!4826')
        Profile.objects.create(user=self.farmer, role=Profile.Role.FARMER)
        self.buyer = User.objects.create_user(username='document_buyer', password='BuyerPass!4826')
        Profile.objects.create(user=self.buyer, role=Profile.Role.BUYER)
        image_buffer = BytesIO()
        Image.new('RGB', (2, 2), color=(40, 120, 60)).save(image_buffer, format='PNG')
        self.product = Product.objects.create(
            owner=self.farmer,
            name='Farm beans',
            category='Grains',
            price=Decimal('42.00'),
            quantity=12,
            location='Idukki',
            description='Freshly harvested beans.',
            image=SimpleUploadedFile('beans.png', image_buffer.getvalue(), content_type='image/png'),
            document=SimpleUploadedFile('beans-guide.pdf', b'%PDF-1.4\nOriginal guide'),
        )

    def stored_product_files(self):
        # List files under this test's media directory to detect leftovers.
        return {
            path.relative_to(self.media_directory.name).as_posix()
            for path in Path(self.media_directory.name).rglob('*')
            if path.is_file()
        }

    def image_upload(self, name='new-beans.png'):
        image_buffer = BytesIO()
        Image.new('RGB', (3, 3), color=(20, 90, 140)).save(image_buffer, format='PNG')
        return SimpleUploadedFile(name, image_buffer.getvalue(), content_type='image/png')

    def product_data(self, **extra):
        data = {
            'name': self.product.name,
            'category': self.product.category,
            'price': '42.00',
            'quantity': '12',
            'location': self.product.location,
            'description': self.product.description,
        }
        data.update(extra)
        return data

    def test_create_product_with_image_and_pdf_stores_both_files(self):
        from django.core.files.storage import default_storage

        existing_files = self.stored_product_files()
        self.client.force_login(self.farmer)
        response = self.client.post(
            reverse('product_create'),
            self.product_data(
                name='New crop listing',
                image=self.image_upload('created-beans.png'),
                document=SimpleUploadedFile('created-guide.pdf', b'%PDF-1.7\nCreated guide'),
            ),
        )
        self.assertRedirects(response, reverse('product_list') + '?success=created')
        product = Product.objects.get(name='New crop listing')
        self.assertTrue(default_storage.exists(product.image.name))
        self.assertTrue(default_storage.exists(product.document.name))
        self.assertEqual(
            self.stored_product_files(),
            existing_files | {product.image.name, product.document.name},
        )

    def test_edit_replacing_only_image_preserves_pdf(self):
        from django.core.files.storage import default_storage

        self.client.force_login(self.farmer)
        old_image_name = self.product.image.name
        old_document_name = self.product.document.name
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse('product_update', args=[self.product.pk]),
                self.product_data(image=self.image_upload()),
            )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.product.refresh_from_db()
        self.assertNotEqual(self.product.image.name, old_image_name)
        self.assertEqual(self.product.document.name, old_document_name)
        self.assertFalse(default_storage.exists(old_image_name))
        self.assertTrue(default_storage.exists(old_document_name))
        self.assertEqual(self.stored_product_files(), {self.product.image.name, old_document_name})

    def test_edit_replacing_only_pdf_preserves_image(self):
        from django.core.files.storage import default_storage

        self.client.force_login(self.farmer)
        old_image_name = self.product.image.name
        old_document_name = self.product.document.name
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse('product_update', args=[self.product.pk]),
                self.product_data(document=SimpleUploadedFile('new-guide.pdf', b'%PDF-1.7\nReplacement guide')),
            )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.product.refresh_from_db()
        self.assertEqual(self.product.image.name, old_image_name)
        self.assertNotEqual(self.product.document.name, old_document_name)
        self.assertTrue(default_storage.exists(old_image_name))
        self.assertFalse(default_storage.exists(old_document_name))
        self.assertEqual(self.stored_product_files(), {old_image_name, self.product.document.name})

    def test_failed_database_update_keeps_old_files_and_removes_new_uploads(self):
        from django.core.files.storage import default_storage

        self.client.force_login(self.farmer)
        old_image_name = self.product.image.name
        old_document_name = self.product.document.name
        old_files = {old_image_name, old_document_name}
        original_save_table = Product._save_table

        def save_then_fail(instance, *args, **kwargs):
            original_save_table(instance, *args, **kwargs)
            raise DatabaseError('Simulated database write failure')

        with mock.patch.object(Product, '_save_table', autospec=True, side_effect=save_then_fail):
            with self.assertRaises(DatabaseError):
                self.client.post(
                    reverse('product_update', args=[self.product.pk]),
                    self.product_data(
                        image=self.image_upload('failed-replacement.png'),
                        document=SimpleUploadedFile('failed-guide.pdf', b'%PDF-1.7\nMust be cleaned'),
                    ),
                )

        self.product.refresh_from_db()
        self.assertEqual(self.product.image.name, old_image_name)
        self.assertEqual(self.product.document.name, old_document_name)
        self.assertTrue(default_storage.exists(old_image_name))
        self.assertTrue(default_storage.exists(old_document_name))
        self.assertEqual(self.stored_product_files(), old_files)

    def test_edit_page_shows_filename_link_and_empty_file_input(self):
        self.client.force_login(self.farmer)
        response = self.client.get(reverse('product_update', args=[self.product.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Currently uploaded document')
        self.assertContains(response, 'beans-guide.pdf')
        self.assertContains(response, reverse('product_document', args=[self.product.pk]))
        self.assertContains(response, f'alt=\"Current photo of {self.product.name}\"')
        self.assertContains(response, 'Choose a Replacement Photo')
        self.assertContains(response, 'Remove the current saved photo')
        self.assertContains(response, 'Remove the currently uploaded document')
        self.assertNotContains(response, 'value="products/documents/beans-guide.pdf"')

    def test_new_product_form_explains_optional_uploads(self):
        self.client.force_login(self.farmer)
        response = self.client.get(reverse('product_create'))
        self.assertContains(response, 'JPG, PNG or WebP photos under 5 MB')
        self.assertContains(response, 'PDF under 10 MB')
        self.assertContains(response, 'save without a photo')
        self.assertContains(response, 'save without a document')

    def test_invalid_pdf_error_is_friendly_and_keeps_existing_uploads(self):
        from django.core.files.storage import default_storage

        self.client.force_login(self.farmer)
        old_image_name = self.product.image.name
        old_document_name = self.product.document.name
        response = self.client.post(
            reverse('product_update', args=[self.product.pk]),
            self.product_data(document=SimpleUploadedFile('notes.txt', b'This is not a PDF')),
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Choose a PDF document.')
        self.assertEqual(response.content.count(b'id=\"pdf-upload-error\"'), 1)
        self.assertTrue(default_storage.exists(old_image_name))
        self.assertTrue(default_storage.exists(old_document_name))

    def test_pdf_validator_closes_a_lazily_opened_stored_file(self):
        from agriapp.validators import validate_product_pdf

        self.product.refresh_from_db()
        stored_pdf = self.product.document
        self.assertIsNone(stored_pdf._file)

        validate_product_pdf(stored_pdf)

        # The validator must not leave the Windows storage handle open.
        self.assertTrue(stored_pdf._file is None or stored_pdf._file.closed)

    def test_edit_without_new_files_preserves_existing_image_and_pdf(self):
        self.client.force_login(self.farmer)
        old_image_name = self.product.image.name
        old_name = self.product.document.name
        response = self.client.post(
            reverse('product_update', args=[self.product.pk]), self.product_data()
        )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.product.refresh_from_db()
        self.assertEqual(self.product.image.name, old_image_name)
        self.assertEqual(self.product.document.name, old_name)

    def test_replacing_image_and_pdf_saves_new_files_and_cleans_old_files(self):
        from django.core.files.storage import default_storage

        self.client.force_login(self.farmer)
        old_image_name = self.product.image.name
        old_name = self.product.document.name
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse('product_update', args=[self.product.pk]),
                self.product_data(
                    image=self.image_upload(),
                    document=SimpleUploadedFile('new-beans-guide.pdf', b'%PDF-1.7\nReplacement'),
                ),
            )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.product.refresh_from_db()
        self.assertTrue(self.product.image.name.endswith('new-beans.png'))
        self.assertTrue(self.product.document.name.endswith('new-beans-guide.pdf'))
        self.assertTrue(default_storage.exists(self.product.image.name))
        self.assertTrue(default_storage.exists(self.product.document.name))
        self.assertFalse(default_storage.exists(old_image_name))
        self.assertFalse(default_storage.exists(old_name))

    def test_remove_options_clear_and_delete_existing_files(self):
        from django.core.files.storage import default_storage

        self.client.force_login(self.farmer)
        old_image_name = self.product.image.name
        old_name = self.product.document.name
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse('product_update', args=[self.product.pk]),
                self.product_data(remove_image='on', remove_document='on'),
            )
        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.product.refresh_from_db()
        self.assertFalse(self.product.image)
        self.assertFalse(self.product.document)
        self.assertFalse(default_storage.exists(old_image_name))
        self.assertFalse(default_storage.exists(old_name))

    def test_missing_document_message_and_protected_buyer_download(self):
        self.client.force_login(self.farmer)
        self.product.document = None
        self.product.save()
        response = self.client.get(reverse('product_update', args=[self.product.pk]))
        self.assertContains(response, 'No document uploaded yet.')

        self.product.document = SimpleUploadedFile('beans-guide.pdf', b'%PDF-1.4\nBuyer copy')
        self.product.save()
        self.client.force_login(self.buyer)
        download = self.client.get(reverse('product_document', args=[self.product.pk]))
        self.assertEqual(download.status_code, 200)
        self.assertIn('attachment;', download['Content-Disposition'])
        try:
            self.assertEqual(b''.join(download.streaming_content), b'%PDF-1.4\nBuyer copy')
        finally:
            # FileResponse owns the opened PDF handle; close it before the test
            # removes its temporary media directory (required on Windows).
            download.close()

        # Buyers use the product document route; the raw media URL stays private.
        self.assertEqual(self.client.get(self.product.document.url).status_code, 404)

    def test_anonymous_user_cannot_download_document(self):
        response = self.client.get(reverse('product_document', args=[self.product.pk]))
        self.assertEqual(response.status_code, 302)

    def test_farmer_can_delete_owned_product_with_csrf_and_media_cleanup(self):
        from django.core.files.storage import default_storage

        old_image_name = self.product.image.name
        old_document_name = self.product.document.name
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.farmer)
        delete_url = reverse('product_delete', args=[self.product.pk])
        confirmation = csrf_client.get(delete_url)
        self.assertEqual(confirmation.status_code, 200)
        self.assertContains(confirmation, 'name="csrfmiddlewaretoken"')
        csrf_token = csrf_client.cookies['csrftoken'].value

        with self.captureOnCommitCallbacks(execute=True):
            response = csrf_client.post(delete_url, HTTP_X_CSRFTOKEN=csrf_token)

        self.assertRedirects(response, reverse('product_list') + '?success=deleted')
        self.assertFalse(Product.objects.filter(pk=self.product.pk).exists())
        self.assertFalse(default_storage.exists(old_image_name))
        self.assertFalse(default_storage.exists(old_document_name))

class CommunityPostTests(TestCase):
    """Verify persistent Community posting, ownership, and moderation permissions."""

    @classmethod
    def setUpTestData(cls):
        cls.farmer = User.objects.create_user(username='community_farmer')
        Profile.objects.create(user=cls.farmer, role=Profile.Role.FARMER)
        cls.buyer = User.objects.create_user(username='community_buyer')
        Profile.objects.create(user=cls.buyer, role=Profile.Role.BUYER)
        cls.other_farmer = User.objects.create_user(username='other_community_farmer')
        Profile.objects.create(user=cls.other_farmer, role=Profile.Role.FARMER)
        cls.other_buyer = User.objects.create_user(username='other_community_buyer')
        Profile.objects.create(user=cls.other_buyer, role=Profile.Role.BUYER)
        cls.admin = User.objects.create_superuser(
            username='community_admin', email='community-admin@example.com', password='AdminPass!4826'
        )
        cls.staff_admin = User.objects.create_user(username='community_staff', is_staff=True)
        permissions = Permission.objects.filter(codename__in=(
            'add_communitypost', 'change_communitypost', 'delete_communitypost', 'view_communitypost',
        ))
        cls.staff_admin.user_permissions.add(*permissions)
        cls.unprivileged_staff = User.objects.create_user(username='ordinary_staff', is_staff=True)

    def post_data(self, **overrides):
        data = {
            'topic': CommunityPost.Topic.SOIL_HEALTH,
            'title': 'Improving soil health',
            'message': 'Cover crops have helped retain moisture.',
        }
        data.update(overrides)
        return data

    def make_post(self, author, **overrides):
        data = {
            'author': author,
            'author_name': author.get_username(),
            'topic': CommunityPost.Topic.SOIL_HEALTH,
            'title': 'A saved community discussion',
            'message': 'A useful farming tip.',
        }
        data.update(overrides)
        return CommunityPost.objects.create(**data)

    def test_farmer_can_create_post_and_submitted_author_is_ignored(self):
        self.client.force_login(self.farmer)
        response = self.client.post(reverse('community'), self.post_data(
            author=str(self.other_farmer.pk), author_name='Impersonated member',
        ))
        self.assertRedirects(response, reverse('community'))
        post = CommunityPost.objects.get(title='Improving soil health')
        self.assertEqual(post.author, self.farmer)
        self.assertEqual(post.author_name, self.farmer.get_username())
        feed = self.client.get(reverse('community'))
        self.assertContains(feed, 'Improving soil health')

    def test_buyer_can_create_post(self):
        self.client.force_login(self.buyer)
        response = self.client.post(reverse('community'), self.post_data())
        self.assertRedirects(response, reverse('community'))
        self.assertEqual(CommunityPost.objects.get().author, self.buyer)

    def test_superuser_and_permitted_staff_can_create_posts(self):
        for user in (self.admin, self.staff_admin):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.post(reverse('community'), self.post_data(title=f'Post by {user.username}'))
                self.assertRedirects(response, reverse('community'))
                self.assertTrue(CommunityPost.objects.filter(author=user).exists())

    def test_staff_profile_fallback_does_not_grant_community_member_access(self):
        self.client.force_login(self.unprivileged_staff)
        self.assertEqual(self.client.get(reverse('profile')).status_code, 200)
        profile = Profile.objects.get(user=self.unprivileged_staff)
        self.assertEqual(profile.role, Profile.Role.STAFF)
        response = self.client.post(reverse('community'), self.post_data())
        self.assertEqual(response.status_code, 403)
        self.assertFalse(CommunityPost.objects.filter(author=self.unprivileged_staff).exists())

    def test_anonymous_user_cannot_create_post(self):
        response = self.client.post(reverse('community'), self.post_data())
        expected = reverse('login') + '?' + urlencode({'next': reverse('community')})
        self.assertRedirects(response, expected)
        self.assertEqual(CommunityPost.objects.count(), 0)

    def test_invalid_topic_title_and_whitespace_message_are_rejected(self):
        self.client.force_login(self.farmer)
        invalid_inputs = (
            {'topic': 'made-up-topic'},
            {'title': '   '},
            {'title': 'x' * 201},
            {'message': '  \t  '},
        )
        for invalid in invalid_inputs:
            with self.subTest(invalid=invalid):
                response = self.client.post(reverse('community'), self.post_data(**invalid))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['form'].errors)
        self.assertEqual(CommunityPost.objects.count(), 0)

    def test_posts_persist_and_feed_shows_newest_first(self):
        from datetime import timedelta
        from django.utils import timezone

        older = self.make_post(self.farmer, title='Older discussion')
        newer = self.make_post(self.buyer, title='Newer discussion')
        now = timezone.now()
        CommunityPost.objects.filter(pk=older.pk).update(created_at=now - timedelta(days=1))
        CommunityPost.objects.filter(pk=newer.pk).update(created_at=now)

        response = self.client.get(reverse('community'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Older discussion')
        self.assertContains(response, 'Newer discussion')
        self.assertLess(response.content.index(b'Newer discussion'), response.content.index(b'Older discussion'))
        self.assertEqual(response.context['posts'][0].pk, newer.pk)
        self.assertContains(response, self.farmer.get_username())

    def test_empty_feed_message_is_shown(self):
        self.assertContains(self.client.get(reverse('community')), 'There are no discussions yet')

    def test_form_excludes_author_fields_and_contains_csrf(self):
        self.client.force_login(self.farmer)
        response = self.client.get(reverse('community'))
        import re
        self.assertEqual(set(response.context['form'].fields), {'topic', 'title', 'message'})
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertContains(response, 'Posting as')
        html_ids = re.findall(r'\bid="([^"]+)"', response.content.decode())
        self.assertEqual(len(html_ids), len(set(html_ids)))

    def test_farmer_and_buyer_can_edit_their_own_posts(self):
        for user, title in ((self.farmer, 'Farmer update'), (self.buyer, 'Buyer update')):
            with self.subTest(user=user.username):
                post = self.make_post(user)
                self.client.force_login(user)
                response = self.client.post(
                    reverse('community_post_edit', args=[post.pk]),
                    self.post_data(title=title, message='Updated advice.'),
                )
                self.assertRedirects(response, reverse('community'))
                post.refresh_from_db()
                self.assertEqual(post.title, title)
                self.assertEqual(post.message, 'Updated advice.')

    def test_edit_form_posts_to_edit_route(self):
        post = self.make_post(self.staff_admin)
        self.client.force_login(self.admin)
        response = self.client.get(reverse('community_post_edit', args=[post.pk]))
        self.assertContains(response, f'action="{reverse('community_post_edit', args=[post.pk])}"')
        self.assertContains(response, 'Save changes')

    def test_farmer_and_buyer_cannot_edit_another_users_post(self):
        post = self.make_post(self.other_farmer)
        for user in (self.farmer, self.buyer):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.post(
                    reverse('community_post_edit', args=[post.pk]), self.post_data(title='Unauthorized change')
                )
                self.assertEqual(response.status_code, 403)
        post.refresh_from_db()
        self.assertEqual(post.title, 'A saved community discussion')

    def test_admin_and_permitted_staff_can_edit_any_post(self):
        post = self.make_post(self.farmer)
        for user, title in ((self.admin, 'Admin edit'), (self.staff_admin, 'Staff edit')):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.post(
                    reverse('community_post_edit', args=[post.pk]), self.post_data(title=title)
                )
                self.assertRedirects(response, reverse('community'))
                post.refresh_from_db()
                self.assertEqual(post.title, title)

    def test_invalid_edit_does_not_overwrite_saved_content(self):
        post = self.make_post(self.farmer)
        self.client.force_login(self.farmer)
        response = self.client.post(
            reverse('community_post_edit', args=[post.pk]), self.post_data(message='  ')
        )
        self.assertEqual(response.status_code, 200)
        post.refresh_from_db()
        self.assertEqual(post.message, 'A useful farming tip.')

    def test_farmer_and_buyer_can_delete_their_own_posts(self):
        for user in (self.farmer, self.buyer):
            with self.subTest(user=user.username):
                post = self.make_post(user, title=f'{user.username} discussion')
                self.client.force_login(user)
                response = self.client.post(reverse('community_post_delete', args=[post.pk]))
                self.assertRedirects(response, reverse('community'))
                self.assertFalse(CommunityPost.objects.filter(pk=post.pk).exists())

    def test_farmer_and_buyer_cannot_delete_another_users_post(self):
        post = self.make_post(self.other_farmer)
        for user in (self.farmer, self.buyer):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                response = self.client.post(reverse('community_post_delete', args=[post.pk]))
                self.assertEqual(response.status_code, 403)
        self.assertTrue(CommunityPost.objects.filter(pk=post.pk).exists())

    def test_superuser_and_permitted_staff_can_delete_any_post(self):
        for user in (self.admin, self.staff_admin):
            with self.subTest(user=user.username):
                post = self.make_post(self.farmer, title=f'Post for {user.username}')
                self.client.force_login(user)
                response = self.client.post(reverse('community_post_delete', args=[post.pk]))
                self.assertRedirects(response, reverse('community'))
                self.assertFalse(CommunityPost.objects.filter(pk=post.pk).exists())

    def test_get_shows_confirmation_and_never_deletes(self):
        post = self.make_post(self.farmer)
        self.client.force_login(self.farmer)
        response = self.client.get(reverse('community_post_delete', args=[post.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')
        self.assertTrue(CommunityPost.objects.filter(pk=post.pk).exists())

    def test_delete_requires_csrf_and_post(self):
        post = self.make_post(self.farmer)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.farmer)
        url = reverse('community_post_delete', args=[post.pk])
        self.assertEqual(csrf_client.get(url).status_code, 200)
        self.assertEqual(csrf_client.post(url).status_code, 403)
        self.assertTrue(CommunityPost.objects.filter(pk=post.pk).exists())

    def test_only_owner_or_admin_sees_management_controls(self):
        post = self.make_post(self.other_farmer)
        self.client.force_login(self.buyer)
        response = self.client.get(reverse('community'))
        self.assertNotContains(response, reverse('community_post_edit', args=[post.pk]))
        self.assertNotContains(response, reverse('community_post_delete', args=[post.pk]))

        self.client.force_login(self.admin)
        response = self.client.get(reverse('community'))
        self.assertContains(response, reverse('community_post_edit', args=[post.pk]))
        self.assertContains(response, reverse('community_post_delete', args=[post.pk]))

    def test_anonymous_users_cannot_open_edit_or_delete_routes(self):
        post = self.make_post(self.farmer)
        for route in (
            reverse('community_post_edit', args=[post.pk]),
            reverse('community_post_delete', args=[post.pk]),
        ):
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse('login'), response.url)
        self.assertTrue(CommunityPost.objects.filter(pk=post.pk).exists())

    def test_staff_without_community_permissions_is_not_an_admin(self):
        post = self.make_post(self.farmer)
        self.client.force_login(self.unprivileged_staff)
        self.assertEqual(self.client.post(reverse('community'), self.post_data()).status_code, 403)
        self.assertEqual(
            self.client.post(reverse('community_post_edit', args=[post.pk]), self.post_data()).status_code,
            403,
        )
        self.assertEqual(self.client.post(reverse('community_post_delete', args=[post.pk])).status_code, 403)
        self.assertTrue(CommunityPost.objects.filter(pk=post.pk).exists())

    def test_create_and_edit_require_csrf_tokens(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.farmer)
        self.assertEqual(csrf_client.post(reverse('community'), self.post_data()).status_code, 403)
        post = self.make_post(self.farmer)
        edit_url = reverse('community_post_edit', args=[post.pk])
        self.assertEqual(csrf_client.get(edit_url).status_code, 200)
        self.assertEqual(csrf_client.post(edit_url, self.post_data(title='CSRF bypass')).status_code, 403)
        post.refresh_from_db()
        self.assertEqual(post.title, 'A saved community discussion')

    def test_owner_sees_own_controls(self):
        post = self.make_post(self.farmer)
        self.client.force_login(self.farmer)
        response = self.client.get(reverse('community'))
        self.assertContains(response, reverse('community_post_edit', args=[post.pk]))
        self.assertContains(response, reverse('community_post_delete', args=[post.pk]))

    def test_admin_registration_exposes_moderation_interface(self):
        from django.contrib import admin
        from .admin import CommunityPostAdmin

        self.assertIsInstance(admin.site._registry[CommunityPost], CommunityPostAdmin)



class CommunityInteractionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.farmer = User.objects.create_user(
            username='interaction_farmer', email='farmer-private@example.com', password='FarmerPass!4826',
        )
        Profile.objects.create(user=cls.farmer, role=Profile.Role.FARMER, phone_number='+91 98765 43210')
        cls.buyer = User.objects.create_user(
            username='interaction_buyer', email='buyer-private@example.com', password='BuyerPass!4826',
        )
        Profile.objects.create(user=cls.buyer, role=Profile.Role.BUYER)
        cls.other = User.objects.create_user(username='interaction_other', password='OtherPass!4826')
        Profile.objects.create(user=cls.other, role=Profile.Role.BUYER)
        cls.post = CommunityPost.objects.create(
            author=cls.farmer, author_name=cls.farmer.username,
            topic=CommunityPost.Topic.SOIL_HEALTH,
            title='Interaction test discussion', message='A useful field note.',
        )

    def test_reply_creation_persists_and_appears_after_refresh(self):
        self.client.force_login(self.buyer)
        response = self.client.post(
            reverse('community_reply_create', args=[self.post.pk]), {'message': 'Thanks for sharing this.'},
        )
        self.assertRedirects(response, f"{reverse('community')}#post-{self.post.pk}")
        reply = CommunityReply.objects.get(post=self.post)
        self.assertEqual(reply.author, self.buyer)
        refreshed = self.client.get(reverse('community'))
        self.assertContains(refreshed, 'Thanks for sharing this.')
        self.assertEqual(refreshed.context['posts'][0].replies.count(), 1)

    def test_reply_creation_requires_login_and_valid_message(self):
        url = reverse('community_reply_create', args=[self.post.pk])
        self.assertEqual(self.client.post(url, {'message': 'Reply'}).status_code, 302)
        self.client.force_login(self.buyer)
        self.client.post(url, {'message': '   '})
        self.client.post(url, {'message': 'x' * 2001})
        self.assertEqual(CommunityReply.objects.count(), 0)

    def test_reply_owner_can_edit_but_another_user_cannot(self):
        reply = CommunityReply.objects.create(post=self.post, author=self.buyer, message='Original reply.')
        self.client.force_login(self.buyer)
        self.client.post(reverse('community_reply_edit', args=[reply.pk]), {'message': 'Edited reply.'})
        reply.refresh_from_db()
        self.assertEqual(reply.message, 'Edited reply.')
        self.client.force_login(self.other)
        response = self.client.post(reverse('community_reply_edit', args=[reply.pk]), {'message': 'Hijacked.'})
        self.assertEqual(response.status_code, 403)
        reply.refresh_from_db()
        self.assertEqual(reply.message, 'Edited reply.')

    def test_reply_owner_can_delete_but_another_user_cannot(self):
        reply = CommunityReply.objects.create(post=self.post, author=self.buyer, message='Reply to remove.')
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(reverse('community_reply_delete', args=[reply.pk])).status_code, 403)
        self.client.force_login(self.buyer)
        self.client.post(reverse('community_reply_delete', args=[reply.pk]))
        self.assertFalse(CommunityReply.objects.filter(pk=reply.pk).exists())

    def test_interaction_routes_require_post_and_csrf(self):
        reply = CommunityReply.objects.create(post=self.post, author=self.buyer, message='Saved reply.')
        self.client.force_login(self.buyer)
        for name, args in (
            ('community_reply_create', [self.post.pk]), ('community_reply_edit', [reply.pk]),
            ('community_reply_delete', [reply.pk]), ('community_post_like', [self.post.pk]),
        ):
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 405)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.buyer)
        self.assertEqual(csrf_client.post(
            reverse('community_reply_create', args=[self.post.pk]), {'message': 'No token.'},
        ).status_code, 403)
        self.assertEqual(csrf_client.post(
            reverse('community_post_like', args=[self.post.pk]), {'action': 'like'},
        ).status_code, 403)

    def test_like_unlike_and_status_are_persistent_and_idempotent(self):
        self.client.force_login(self.buyer)
        url = reverse('community_post_like', args=[self.post.pk])
        self.client.post(url, {'action': 'like'})
        self.client.post(url, {'action': 'like'})
        self.assertEqual(CommunityPostLike.objects.filter(post=self.post, user=self.buyer).count(), 1)
        feed = self.client.get(reverse('community'))
        self.assertContains(feed, 'aria-pressed="true"')
        self.assertContains(feed, 'Unlike')
        self.assertEqual(feed.context['posts'][0].like_count, 1)
        self.client.post(url, {'action': 'unlike'})
        self.client.post(url, {'action': 'unlike'})
        self.assertFalse(CommunityPostLike.objects.filter(post=self.post, user=self.buyer).exists())
        feed = self.client.get(reverse('community'))
        self.assertContains(feed, 'aria-pressed="false"')
        self.assertEqual(feed.context['posts'][0].like_count, 0)

    def test_database_constraint_rejects_duplicate_likes(self):
        CommunityPostLike.objects.create(post=self.post, user=self.buyer)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                CommunityPostLike.objects.create(post=self.post, user=self.buyer)

    def test_invalid_like_action_is_rejected(self):
        self.client.force_login(self.buyer)
        response = self.client.post(reverse('community_post_like', args=[self.post.pk]), {'action': 'toggle'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CommunityPostLike.objects.count(), 0)

    def test_deleting_post_cascades_to_replies_and_likes(self):
        reply = CommunityReply.objects.create(post=self.post, author=self.buyer, message='Reply.')
        like = CommunityPostLike.objects.create(post=self.post, user=self.other)
        self.client.force_login(self.farmer)
        self.client.post(reverse('community_post_delete', args=[self.post.pk]))
        self.assertFalse(CommunityPost.objects.filter(pk=self.post.pk).exists())
        self.assertFalse(CommunityReply.objects.filter(pk=reply.pk).exists())
        self.assertFalse(CommunityPostLike.objects.filter(pk=like.pk).exists())

    def test_valid_mentions_link_and_unknown_mentions_remain_plain_text(self):
        self.post.title = f'Note for @{self.buyer.username}'
        self.post.message = f'Hello @{self.buyer.username} and @not_a_registered_user.'
        self.post.save()
        CommunityReply.objects.create(
            post=self.post, author=self.farmer, message=f'Replying to @{self.buyer.username}.',
        )
        response = self.client.get(reverse('community'))
        profile_url = reverse('community_member_profile', args=[self.buyer.username])
        self.assertContains(response, f'href="{profile_url}">@{self.buyer.username}</a>')
        self.assertContains(response, '@not_a_registered_user.')
        self.assertNotContains(response, 'href="/community/members/not_a_registered_user/')

    def test_mentions_are_escaped_and_public_profile_hides_contact_fields(self):
        self.post.message = f'<script>alert(1)</script> @{self.buyer.username}'
        self.post.save()
        response = self.client.get(reverse('community'))
        self.assertContains(response, '&lt;script&gt;alert(1)&lt;/script&gt;')
        profile = self.client.get(reverse('community_member_profile', args=[self.farmer.username]))
        self.assertEqual(profile.status_code, 200)
        self.assertContains(profile, self.farmer.username)
        self.assertNotContains(profile, self.farmer.email)
        self.assertNotContains(profile, self.farmer.profile.phone_number)

    def test_inactive_user_mention_is_not_linked(self):
        self.buyer.is_active = False
        self.buyer.save(update_fields=['is_active'])
        self.post.message = f'@{self.buyer.username} @unknown_member'
        self.post.save()
        response = self.client.get(reverse('community'))
        self.assertContains(response, f'@{self.buyer.username} @unknown_member')
        self.assertNotContains(response, 'href="/community/members/interaction_buyer/')


class MarketplaceSessionCookieTests(TestCase):
    """Verify anonymous marketplace search memory and display preference cookies."""

    @classmethod
    def setUpTestData(cls):
        cls.product = Product.objects.create(
            name='Organic tomatoes', category='Fresh Produce', price=Decimal('80.00'),
            quantity=12, location='Palakkad', description='Fresh local tomatoes.',
        )

    def remember_search(self, **data):
        values = {'q': '', 'category': ''}
        values.update(data)
        return self.client.post(reverse('marketplace_search_memory'), values)

    def test_search_term_is_saved_in_visitor_session(self):
        response = self.remember_search(q='  ripe tomatoes  ')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'saved': True})
        self.assertEqual(self.client.session['agriconnect_marketplace_search_term'], 'ripe tomatoes')
        self.assertNotIn('agriconnect_marketplace_category', self.client.session)

    def test_selected_category_is_saved_in_visitor_session(self):
        response = self.remember_search(category='fresh produce')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.session['agriconnect_marketplace_category'], 'fresh produce')
        self.assertNotIn('agriconnect_marketplace_search_term', self.client.session)

    def test_previous_search_is_restored_and_applied_when_marketplace_is_revisited(self):
        self.remember_search(q='tomatoes', category='fresh produce')

        response = self.client.get(reverse('marketplace'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['remembered_search_term'], 'tomatoes')
        self.assertEqual(response.context['remembered_category'], 'fresh produce')
        self.assertContains(response, 'value="tomatoes"')
        self.assertContains(response, 'value="fresh produce" selected')
        self.assertContains(response, 'Last used search')

    def test_empty_search_and_missing_category_remove_only_empty_preferences(self):
        self.remember_search(q='beans', category='fresh produce')

        self.remember_search(q='', category='fresh produce')
        self.assertNotIn('agriconnect_marketplace_search_term', self.client.session)
        self.assertEqual(self.client.session['agriconnect_marketplace_category'], 'fresh produce')

        self.remember_search(q='beans', category='')
        self.assertEqual(self.client.session['agriconnect_marketplace_search_term'], 'beans')
        self.assertNotIn('agriconnect_marketplace_category', self.client.session)

    def test_invalid_or_removed_category_is_not_kept(self):
        self.remember_search(category='not-a-real-category')
        self.assertNotIn('agriconnect_marketplace_category', self.client.session)

        self.remember_search(category='fresh produce')
        Product.objects.filter(pk=self.product.pk).delete()
        response = self.client.get(reverse('marketplace'))
        self.assertEqual(response.context['remembered_category'], '')
        self.assertNotIn('agriconnect_marketplace_category', self.client.session)

    def test_clear_search_removes_only_marketplace_session_keys(self):
        session = self.client.session
        session['agriconnect_marketplace_search_term'] = 'beans'
        session['agriconnect_marketplace_category'] = 'fresh produce'
        session['unrelated_application_value'] = 'keep me'
        session.save()

        response = self.client.post(reverse('marketplace_search_clear'))

        self.assertRedirects(response, reverse('marketplace'))
        self.assertNotIn('agriconnect_marketplace_search_term', self.client.session)
        self.assertNotIn('agriconnect_marketplace_category', self.client.session)
        self.assertEqual(self.client.session['unrelated_application_value'], 'keep me')

    def test_anonymous_visitors_can_use_search_memory(self):
        response = self.remember_search(q='honey')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.session['agriconnect_marketplace_search_term'], 'honey')
        self.assertEqual(self.client.get(reverse('marketplace')).status_code, 200)

    def test_search_memory_does_not_change_authentication_session(self):
        user = User.objects.create_user(username='session_farmer', password='FarmerPass!4826')
        self.client.force_login(user)
        auth_user_id = self.client.session['_auth_user_id']

        self.remember_search(q='corn', category='fresh produce')

        self.assertEqual(self.client.session['_auth_user_id'], auth_user_id)
        self.assertEqual(self.client.session['agriconnect_marketplace_search_term'], 'corn')

    def test_compact_view_sets_cookie_with_expiry_and_security_attributes(self):
        response = self.client.post(reverse('marketplace_view_preference'), {'view': 'compact'})
        cookie = response.cookies['agriconnect_marketplace_view']

        self.assertRedirects(response, reverse('marketplace'))
        self.assertEqual(cookie.value, 'compact')
        self.assertEqual(cookie['max-age'], 60 * 60 * 24 * 30)
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Lax')
        self.assertFalse(cookie['secure'])

    def test_normal_view_updates_existing_cookie(self):
        self.client.cookies['agriconnect_marketplace_view'] = 'compact'

        response = self.client.post(reverse('marketplace_view_preference'), {'view': 'normal'})

        self.assertEqual(response.cookies['agriconnect_marketplace_view'].value, 'normal')

    def test_invalid_cookie_value_falls_back_to_normal_view(self):
        self.client.cookies['agriconnect_marketplace_view'] = 'unexpected-mode'

        response = self.client.get(reverse('marketplace'))

        self.assertEqual(response.context['view_preference'], 'normal')
        self.assertContains(response, 'marketplace-view-normal')
        self.assertContains(response, 'Normal View')

    def test_saved_compact_cookie_is_applied_by_marketplace(self):
        self.client.cookies['agriconnect_marketplace_view'] = 'compact'

        response = self.client.get(reverse('marketplace'))

        self.assertEqual(response.context['view_preference'], 'compact')
        self.assertContains(response, 'marketplace-view-compact')
        self.assertContains(response, 'Compact View')

    def test_secure_cookie_flag_matches_request_security(self):
        response = self.client.post(
            reverse('marketplace_view_preference'), {'view': 'compact'}, secure=True
        )
        self.assertTrue(response.cookies['agriconnect_marketplace_view']['secure'])

    def test_invalid_view_choice_is_saved_as_normal(self):
        response = self.client.post(reverse('marketplace_view_preference'), {'view': 'wide'})
        self.assertEqual(response.cookies['agriconnect_marketplace_view'].value, 'normal')

    def test_preference_post_requires_csrf_token(self):
        csrf_client = Client(enforce_csrf_checks=True)
        url = reverse('marketplace_view_preference')
        self.assertEqual(csrf_client.post(url, {'view': 'compact'}).status_code, 403)

        page = csrf_client.get(reverse('marketplace'))
        self.assertEqual(page.status_code, 200)
        token = csrf_client.cookies['csrftoken'].value
        response = csrf_client.post(url, {'view': 'compact'}, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.cookies['agriconnect_marketplace_view'].value, 'compact')

    def test_search_memory_post_requires_csrf_token(self):
        csrf_client = Client(enforce_csrf_checks=True)
        url = reverse('marketplace_search_memory')
        self.assertEqual(csrf_client.post(url, {'q': 'beans'}).status_code, 403)
        page = csrf_client.get(reverse('marketplace'))
        token = csrf_client.cookies['csrftoken'].value
        response = csrf_client.post(url, {'q': 'beans'}, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(csrf_client.session['agriconnect_marketplace_search_term'], 'beans')


class HomepageFeaturedProductsTests(TestCase):
    """Ensure homepage featured products are real, currently available listings."""

    @classmethod
    def setUpTestData(cls):
        cls.available = Product.objects.create(
            name='Available local tomatoes', category='Fresh produce', price=Decimal('80.00'),
            quantity=6, location='Palakkad', description='Fresh tomatoes from a local farm.',
        )
        cls.out_of_stock = Product.objects.create(
            name='Sold out honey', category='Farm goods', price=Decimal('150.00'),
            quantity=0, location='Idukki', description='No units currently available.',
        )

    def test_homepage_features_available_marketplace_records(self):
        homepage = self.client.get(reverse('home'))
        marketplace = self.client.get(reverse('marketplace'))
        featured = list(homepage.context['featured_products'])
        marketplace_ids = {product.pk for product in marketplace.context['products']}

        self.assertEqual([product.pk for product in featured], [self.available.pk])
        self.assertEqual(marketplace_ids, {self.available.pk})
        self.assertContains(homepage, 'Available local tomatoes')
        self.assertContains(homepage, 'Rs. 80.00')
        self.assertContains(homepage, 'Palakkad')
        self.assertNotContains(homepage, 'Sold out honey')
        self.assertContains(marketplace, 'Available local tomatoes')

    def test_homepage_shows_an_empty_state_without_inventing_products(self):
        Product.objects.all().delete()

        response = self.client.get(reverse('home'))

        self.assertContains(response, 'There are no products available yet')
        self.assertNotContains(response, 'Vine tomatoes')
        self.assertEqual(list(response.context['featured_products']), [])


@override_settings(ALLOWED_HOSTS=['testserver', '127.0.0.1'])
@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PasswordResetTests(TestCase):
    """Exercise Django's token-based password reset for both public account roles."""

    @classmethod
    def setUpTestData(cls):
        cls.farmer = User.objects.create_user(
            username='reset_farmer', email='farmer-reset@example.com', password='Old-Farmer!2946'
        )
        Profile.objects.create(user=cls.farmer, role=Profile.Role.FARMER)
        cls.buyer = User.objects.create_user(
            username='reset_buyer', email='buyer-reset@example.com', password='Old-Buyer!2946'
        )
        Profile.objects.create(user=cls.buyer, role=Profile.Role.BUYER)

    def setUp(self):
        mail.outbox.clear()

    def request_reset(self, email):
        return self.client.post(reverse('password_reset'), {'email': email})

    def test_login_page_links_to_forgot_password(self):
        response = self.client.get(reverse('login'))
        self.assertContains(response, reverse('password_reset'))
        self.assertContains(response, 'Forgot your password?')

    def test_reset_request_page_loads(self):
        response = self.client.get(reverse('password_reset'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Registered email address')
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_registered_farmer_and_buyer_receive_reset_emails(self):
        farmer_response = self.client.post(
            reverse('password_reset'), {'email': self.farmer.email}, HTTP_HOST='127.0.0.1:8000'
        )
        farmer_done = self.client.get(farmer_response.url)
        self.assertRedirects(farmer_response, reverse('password_reset_done'))
        self.assertContains(farmer_done, 'If an account matches that email address')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.farmer.email])
        self.assertIn('http://127.0.0.1:8000/password-reset/', mail.outbox[0].body)

        buyer_response = self.client.post(
            reverse('password_reset'), {'email': self.buyer.email}, HTTP_HOST='127.0.0.1:8000'
        )
        buyer_done = self.client.get(buyer_response.url)
        self.assertRedirects(buyer_response, reverse('password_reset_done'))
        self.assertContains(buyer_done, 'If an account matches that email address')
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[1].to, [self.buyer.email])
        self.assertIn('http://127.0.0.1:8000/password-reset/', mail.outbox[1].body)

    def test_unknown_email_gets_same_generic_response_without_email(self):
        response = self.request_reset('not-registered@example.com')

        self.assertRedirects(response, reverse('password_reset_done'))
        done_page = self.client.get(response.url)
        self.assertContains(done_page, 'If an account matches that email address')
        self.assertEqual(mail.outbox, [])

    def test_email_reset_link_changes_password_and_cannot_be_reused(self):
        self.request_reset(self.farmer.email)
        self.assertEqual(len(mail.outbox), 1)
        link_match = re.search(r'http://testserver(\S+)', mail.outbox[0].body)
        self.assertIsNotNone(link_match)
        reset_path = link_match.group(1).rstrip('.')

        reset_page = self.client.get(reset_path, follow=True)
        self.assertEqual(reset_page.status_code, 200)
        self.assertTrue(reset_page.context['validlink'])
        confirm_path = reset_page.request['PATH_INFO']
        new_password = 'New-Farmer-Password!8372'
        response = self.client.post(confirm_path, {
            'new_password1': new_password,
            'new_password2': new_password,
        })
        self.assertRedirects(response, reverse('password_reset_complete'))

        self.farmer.refresh_from_db()
        self.assertFalse(self.client.login(username=self.farmer.username, password='Old-Farmer!2946'))
        self.assertTrue(self.client.login(username=self.farmer.username, password=new_password))
        self.assertIsNotNone(authenticate(username=self.farmer.username, password=new_password))

        replay = self.client.get(reset_path, follow=True)
        self.assertFalse(replay.context['validlink'])
        self.assertContains(replay, 'invalid or has expired')

    def test_invalid_reset_token_is_rejected(self):
        uid = urlsafe_base64_encode(force_bytes(self.buyer.pk))
        invalid_path = reverse('password_reset_confirm', kwargs={'uidb64': uid, 'token': 'invalid-token'})

        response = self.client.get(invalid_path)

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['validlink'])
        self.assertContains(response, 'invalid or has expired')

    @override_settings(PASSWORD_RESET_TIMEOUT=-1)
    def test_expired_reset_token_is_rejected(self):
        uid = urlsafe_base64_encode(force_bytes(self.buyer.pk))
        token = default_token_generator.make_token(self.buyer)
        expired_path = reverse('password_reset_confirm', kwargs={'uidb64': uid, 'token': token})

        response = self.client.get(expired_path)

        self.assertFalse(response.context['validlink'])
        self.assertContains(response, 'invalid or has expired')

    def test_password_reset_uses_existing_password_validators(self):
        uid = urlsafe_base64_encode(force_bytes(self.buyer.pk))
        token = default_token_generator.make_token(self.buyer)
        confirm_path = reverse('password_reset_confirm', kwargs={'uidb64': uid, 'token': token})
        reset_page = self.client.get(confirm_path, follow=True)
        self.assertTrue(reset_page.context['validlink'])

        response = self.client.post(reset_page.request['PATH_INFO'], {
            'new_password1': 'password',
            'new_password2': 'password',
        })

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['validlink'])
        self.assertTrue(response.context['form'].errors)
        self.buyer.refresh_from_db()
        self.assertTrue(self.buyer.check_password('Old-Buyer!2946'))


class MarketplaceCatalogTests(TestCase):
    """Check that the marketplace uses Product records rather than demo table data."""

    @classmethod
    def setUpTestData(cls):
        cls.farmer = User.objects.create_user(username='market_grower', email='grower@example.com')
        Profile.objects.create(user=cls.farmer, role=Profile.Role.FARMER)
        cls.available_product = Product.objects.create(
            owner=cls.farmer, name='Fresh local avocados', category='Fresh produce',
            price=Decimal('95.00'), quantity=8, location='Wayanad', description='Ready for sale.',
        )
        cls.out_of_stock_product = Product.objects.create(
            owner=cls.farmer, name='Out of stock pepper', category='Spices',
            price=Decimal('210.00'), quantity=0, location='Idukki', description='Next harvest pending.',
        )

    def test_marketplace_cards_show_real_products_and_no_demo_table(self):
        response = self.client.get(reverse('marketplace'))

        self.assertContains(response, 'Fresh local avocados')
        self.assertContains(response, 'Fresh produce')
        self.assertContains(response, 'Rs. 95.00')
        self.assertContains(response, 'Available: 8')
        self.assertContains(response, 'market_grower')
        self.assertContains(response, 'Wayanad')
        self.assertContains(response, 'availability-table')
        self.assertContains(response, 'data-product-name="fresh local avocados"')
        self.assertContains(response, '<th scope="row">Fresh local avocados</th>')
        self.assertContains(response, '<td>Rs. 95.00</td>')
        self.assertContains(response, '<td>8</td>')
        self.assertContains(response, '<td>market_grower</td>')
        self.assertNotContains(response, 'Sample crop stock and pricing')
        self.assertNotContains(response, 'Sweet corn')
        self.assertEqual(list(response.context['available_products']), [self.available_product])
        self.assertContains(response, 'data-memory-url=')
        self.assertIn(".availability-product-row", (Path(__file__).resolve().parent.parent / 'static' / 'js' / 'script.js').read_text())

    def test_out_of_stock_is_hidden_from_public_browse_but_visible_to_owning_farmer(self):
        public_response = self.client.get(reverse('marketplace'))
        self.assertContains(public_response, 'Fresh local avocados')
        self.assertNotContains(public_response, 'Out of stock pepper')

        self.client.force_login(self.farmer)
        my_products_response = self.client.get(reverse('marketplace') + '?mine=1')
        self.assertContains(my_products_response, 'Out of stock pepper')
        self.assertContains(my_products_response, 'Currently out of stock')
        self.assertNotContains(my_products_response, f'id="quantity-{self.out_of_stock_product.pk}"')
        self.assertNotContains(my_products_response, '<th scope="row">Out of stock pepper</th>')
        self.assertNotIn(self.out_of_stock_product, my_products_response.context['available_products'])

    def test_empty_marketplace_has_clear_state_and_no_demo_rows(self):
        Product.objects.filter(quantity__gt=0).delete()

        response = self.client.get(reverse('marketplace'))

        self.assertContains(response, 'No products are currently available to browse')
        self.assertContains(response, 'availability-table')
        self.assertContains(response, 'colspan="6"')
        self.assertContains(response, 'No products are currently available. In-stock listings will appear here')
        self.assertNotContains(response, 'Out of stock pepper')
        self.assertNotContains(response, 'Crop availability')
        self.assertNotContains(response, 'Sweet corn')


class GmailEmailSettingsTests(SimpleTestCase):
    """Verify Gmail SMTP defaults and the credentials-required console fallback."""

    def test_gmail_host_tls_and_safe_backend_selection(self):
        self.assertEqual(settings.EMAIL_HOST, 'smtp.gmail.com')
        self.assertEqual(settings.EMAIL_PORT, 587)
        self.assertTrue(settings.EMAIL_USE_TLS)
        self.assertTrue(settings.DEFAULT_FROM_EMAIL)

        if project_settings.EMAIL_HOST_USER and project_settings.EMAIL_HOST_PASSWORD:
            self.assertEqual(project_settings.EMAIL_BACKEND, 'django.core.mail.backends.smtp.EmailBackend')
        else:
            self.assertEqual(project_settings.EMAIL_BACKEND, 'django.core.mail.backends.console.EmailBackend')


class PickupLandmarkTests(TestCase):
    """Cover optional pickup landmarks while retaining the product's general location."""

    def setUp(self):
        self.farmer = User.objects.create_user(username='landmark_farmer', password='FarmerPass!4826')
        Profile.objects.create(user=self.farmer, role=Profile.Role.FARMER)
        self.product = Product.objects.create(
            owner=self.farmer, name='Landmark test beans', category='Grains',
            price=Decimal('45.00'), quantity=9, location='Palakkad',
            description='Fresh beans for collection.',
        )

    def product_data(self, **changes):
        data = {
            'name': 'Landmark test beans', 'category': 'Grains', 'price': '45.00',
            'quantity': '9', 'location': 'Palakkad', 'pickup_landmark': '',
            'description': 'Fresh beans for collection.',
        }
        data.update(changes)
        return data

    def test_farmer_can_create_product_with_pickup_landmark(self):
        self.client.force_login(self.farmer)
        response = self.client.post(reverse('product_create'), self.product_data(
            name='Beans near the co-op', pickup_landmark='Opposite Palakkad Co-op gate',
        ))

        self.assertRedirects(response, reverse('product_list') + '?success=created')
        product = Product.objects.get(name='Beans near the co-op')
        self.assertEqual(product.location, 'Palakkad')
        self.assertEqual(product.pickup_landmark, 'Opposite Palakkad Co-op gate')

    def test_farmer_can_edit_landmark_without_overwriting_location(self):
        self.client.force_login(self.farmer)
        self.product.pickup_landmark = 'Near the old post office'
        self.product.save()

        edit_page = self.client.get(reverse('product_update', args=[self.product.pk]))
        self.assertContains(edit_page, 'name="pickup_landmark"')
        self.assertContains(edit_page, 'value="Near the old post office"')
        response = self.client.post(
            reverse('product_update', args=[self.product.pk]),
            self.product_data(pickup_landmark='Beside the community hall'),
        )

        self.assertRedirects(response, reverse('product_list') + '?success=updated')
        self.product.refresh_from_db()
        self.assertEqual(self.product.location, 'Palakkad')
        self.assertEqual(self.product.pickup_landmark, 'Beside the community hall')

    def test_empty_landmark_is_supported_for_existing_and_new_products(self):
        self.assertEqual(self.product.pickup_landmark, '')
        self.client.force_login(self.farmer)
        response = self.client.post(reverse('product_create'), self.product_data(
            name='Beans without landmark', pickup_landmark='',
        ))
        self.assertRedirects(response, reverse('product_list') + '?success=created')
        product = Product.objects.get(name='Beans without landmark')
        self.assertEqual(product.pickup_landmark, '')
        self.assertEqual(product.location, 'Palakkad')

    def test_landmark_is_shown_on_homepage_card_marketplace_card_and_table(self):
        self.product.pickup_landmark = 'Beside Palakkad bus stand'
        self.product.save()

        homepage = self.client.get(reverse('home'))
        marketplace = self.client.get(reverse('marketplace'))

        self.assertContains(homepage, 'Palakkad')
        self.assertContains(homepage, 'Pickup: Beside Palakkad bus stand')
        self.assertContains(marketplace, 'Palakkad')
        self.assertContains(marketplace, 'Pickup: Beside Palakkad bus stand')
        self.assertContains(marketplace, 'Pickup landmark: Beside Palakkad bus stand')

    def test_empty_landmark_displays_existing_location_without_pickup_label(self):
        homepage = self.client.get(reverse('home'))
        marketplace = self.client.get(reverse('marketplace'))

        self.assertContains(homepage, 'Palakkad')
        self.assertContains(marketplace, 'Palakkad')
        self.assertNotContains(homepage, 'Pickup:')
        self.assertNotContains(marketplace, 'Pickup landmark:')

    def test_product_admin_includes_landmark_without_removing_existing_columns(self):
        from .admin import ProductAdmin

        self.assertIn('pickup_landmark', ProductAdmin.list_display)
        self.assertIn('location', ProductAdmin.list_display)
        self.assertIn('pickup_landmark', ProductAdmin.search_fields)
        self.assertIn('location', ProductAdmin.search_fields)
