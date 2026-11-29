from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods, require_POST
from pathlib import Path


MARKETPLACE_SEARCH_TERM_SESSION_KEY = 'agriconnect_marketplace_search_term'
MARKETPLACE_CATEGORY_SESSION_KEY = 'agriconnect_marketplace_category'
MARKETPLACE_VIEW_COOKIE_NAME = 'agriconnect_marketplace_view'
MARKETPLACE_VIEW_COOKIE_MAX_AGE = 60 * 60 * 24 * 30  # 30 days
MARKETPLACE_VIEW_OPTIONS = {'normal', 'compact'}

from .forms import AgriConnectLoginForm, CommunityPostForm, ProductForm, ProfileForm, SignupForm
from .models import CommunityPost, Product, Profile


def _has_role(user, role):
    """Check a public account's profile without assuming every User has one."""
    return user.is_authenticated and Profile.objects.filter(user=user, role=role).exists()


def _is_staff_admin(user, permission):
    """Treat superusers as admins and staff as admins only with the needed permission."""
    return user.is_superuser or (user.is_staff and user.has_perm(f'agriapp.{permission}_product'))


def _can_manage_product(user, product, permission):
    """Allow a Farmer to manage their own listing or an authorized site admin to manage any."""
    is_owner_farmer = _has_role(user, Profile.Role.FARMER) and product.owner_id == user.pk
    return is_owner_farmer or _is_staff_admin(user, permission)


def home(request):
    """Show the newest in-stock products from the marketplace on the homepage."""
    featured_products = Product.objects.filter(quantity__gt=0).select_related('owner').order_by('-created_at')[:4]
    return render(request, 'index.html', {'featured_products': featured_products})


def marketplace(request):
    """Show saved products and restore this visitor's marketplace preferences."""
    products = Product.objects.order_by('-created_at')
    showing_my_products = request.GET.get('mine') == '1' and _has_role(request.user, Profile.Role.FARMER)
    if showing_my_products:
        # Farmers can still manage their own out-of-stock listings.
        products = products.filter(owner=request.user)
    else:
        # Public catalog and homepage both show only products that can currently be purchased.
        products = products.filter(quantity__gt=0)
    products = products.select_related('owner')
    categories = list(Product.objects.order_by('category').values_list('category', flat=True).distinct())

    # Drop a remembered category if it no longer exists in the product catalog.
    valid_categories = {category.lower() for category in categories}
    remembered_category = request.session.get(MARKETPLACE_CATEGORY_SESSION_KEY, '')
    if remembered_category not in valid_categories:
        request.session.pop(MARKETPLACE_CATEGORY_SESSION_KEY, None)
        remembered_category = ''

    # Cookie contents are untrusted input. Use only the supported display modes.
    saved_view = request.COOKIES.get(MARKETPLACE_VIEW_COOKIE_NAME, 'normal')
    view_preference = saved_view if saved_view in MARKETPLACE_VIEW_OPTIONS else 'normal'

    success_messages = {
        'created': _('Product created successfully.'),
        'updated': _('Product updated successfully.'),
        'deleted': _('Product deleted successfully.'),
    }
    return render(request, 'marketplace.html', {
        'products': products,
        'available_products': products.filter(quantity__gt=0),
        'categories': categories,
        'showing_my_products': showing_my_products,
        'can_add_product': _has_role(request.user, Profile.Role.FARMER) or _is_staff_admin(request.user, 'add'),
        'success_message': success_messages.get(request.GET.get('success', '')),
        'remembered_search_term': request.session.get(MARKETPLACE_SEARCH_TERM_SESSION_KEY, ''),
        'remembered_category': remembered_category,
        'view_preference': view_preference,
    })


def product_detail(request, pk):
    product = get_object_or_404(Product.objects.select_related('owner'), pk=pk)
    profile = Profile.objects.filter(user_id=product.owner_id).first() if product.owner_id else None
    is_buyer = _has_role(request.user, Profile.Role.BUYER)
    show_phone = bool(request.user.is_authenticated and is_buyer and profile and profile.share_phone and profile.phone_number)
    return render(request, 'product_detail.html', {
        'product': product, 'farmer_profile': profile, 'show_farmer_phone': show_phone,
        'contact_login_url': f"{reverse('login')}?next={reverse('product_detail', args=[product.pk])}",
        'is_buyer': is_buyer,
        'farmer_language_label': dict((code, _(label)) for code, label in Profile.Language.choices).get(profile.communication_language) if profile else '',
    })


@login_required(login_url='login')
def profile_edit(request):
    profile, created = Profile.objects.get_or_create(
        user=request.user,
        defaults={'role': Profile.Role.STAFF} if request.user.is_staff else {},
    )
    if request.method == 'POST':
        form = ProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            messages.success(request, _('Your profile was updated.'))
            return redirect('profile')
    else:
        form = ProfileForm(instance=profile)
    role_labels = {
        Profile.Role.FARMER: _('Farmer'),
        Profile.Role.BUYER: _('Buyer'),
        Profile.Role.STAFF: _('Staff'),
    }
    return render(request, 'profile.html', {'form': form, 'profile': profile, 'profile_role_label': role_labels[profile.role]})


@require_POST
def marketplace_search_memory(request):
    """Remember the visitor's latest submitted search and category in their session."""
    search_term = request.POST.get('q', '').strip()[:150]
    category = request.POST.get('category', '').strip().lower()
    valid_categories = {
        item.lower() for item in Product.objects.values_list('category', flat=True).distinct()
    }

    if search_term:
        request.session[MARKETPLACE_SEARCH_TERM_SESSION_KEY] = search_term
    else:
        request.session.pop(MARKETPLACE_SEARCH_TERM_SESSION_KEY, None)

    if category in valid_categories:
        request.session[MARKETPLACE_CATEGORY_SESSION_KEY] = category
    else:
        request.session.pop(MARKETPLACE_CATEGORY_SESSION_KEY, None)

    return JsonResponse({'saved': True})


@require_POST
def marketplace_search_clear(request):
    """Clear only AgriConnect's remembered marketplace search keys."""
    request.session.pop(MARKETPLACE_SEARCH_TERM_SESSION_KEY, None)
    request.session.pop(MARKETPLACE_CATEGORY_SESSION_KEY, None)
    return redirect('marketplace')


@require_POST
def marketplace_view_preference(request):
    """Save a validated marketplace layout choice in a browser cookie."""
    requested_view = request.POST.get('view', 'normal')
    view_preference = requested_view if requested_view in MARKETPLACE_VIEW_OPTIONS else 'normal'
    response = redirect('marketplace')
    response.set_cookie(
        MARKETPLACE_VIEW_COOKIE_NAME,
        view_preference,
        max_age=MARKETPLACE_VIEW_COOKIE_MAX_AGE,
        httponly=True,
        samesite='Lax',
        secure=request.is_secure(),
        path='/',
    )
    return response


def signup(request):
    """Create a public Farmer or Buyer account, never a staff or admin account."""
    if request.user.is_authenticated:
        return redirect('product_list')
    if request.method == 'POST':
        form = SignupForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, _('Your account was created. Please log in.'))
            return redirect('login')
    else:
        form = SignupForm()
    return render(request, 'signup.html', {'form': form})


def login_view(request):
    """Authenticate users through Django's built-in password system."""
    if request.user.is_authenticated:
        return redirect('product_list')
    if request.method == 'POST':
        form = AgriConnectLoginForm(request=request, data=request.POST)
        if form.is_valid():
            login(request, form.get_user())
            messages.success(request, _('You are now logged in.'))
            next_url = request.POST.get('next') or request.GET.get('next')
            if not next_url or not url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
            ):
                next_url = reverse('product_list')
            return redirect(next_url)
        messages.error(request, _('The username or password was not accepted.'))
    else:
        form = AgriConnectLoginForm(request=request)
    return render(request, 'login.html', {'form': form})


@require_POST
def logout_view(request):
    """Log out only through a CSRF-protected POST form."""
    logout(request)
    messages.info(request, _('You have been logged out.'))
    return redirect('home')


@login_required(login_url='login')
def product_create(request):
    """Only Farmers and staff with add-product permission can create listings."""
    if not _has_role(request.user, Profile.Role.FARMER) and not _is_staff_admin(request.user, 'add'):
        raise PermissionDenied
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            product = form.save(commit=False)
            product.owner = request.user
            product.save()
            return redirect(f"{reverse('product_list')}?success=created")
    else:
        form = ProductForm()
    return render(request, 'product_form.html', {'form': form, 'page_title': _('Add a product')})


@login_required(login_url='login')
def product_update(request, pk):
    """Only the owning Farmer or an authorized staff admin can edit a listing."""
    product = get_object_or_404(Product, pk=pk)
    if not _can_manage_product(request.user, product, 'change'):
        raise PermissionDenied
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            return redirect(f"{reverse('product_list')}?success=updated")
    else:
        form = ProductForm(instance=product)
    return render(request, 'product_form.html', {
        'form': form,
        'page_title': _('Edit product'),
        'product': product,
        'product_document_filename': Path(product.document.name).name if product.document else '',
    })


@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def product_delete(request, pk):
    """Only the owning Farmer or an authorized admin may delete, using POST."""
    product = get_object_or_404(Product, pk=pk)
    if not _can_manage_product(request.user, product, 'delete'):
        raise PermissionDenied
    if request.method == 'POST':
        product.delete()
        return redirect(f"{reverse('product_list')}?success=deleted")
    return render(request, 'product_confirm_delete.html', {'product': product})


@login_required(login_url='login')
def product_document(request, pk):
    """Send a product PDF as an attachment through the authenticated product page."""
    product = get_object_or_404(Product, pk=pk)
    if not product.document:
        raise Http404('No document is available for this product.')

    try:
        document_file = product.document.open('rb')
    except (FileNotFoundError, OSError):
        raise Http404('The product document could not be found.')

    response = FileResponse(
        document_file,
        as_attachment=True,
        filename=Path(product.document.name).name,
        content_type='application/pdf',
    )
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def _is_community_member(user):
    """Farmers and Buyers can participate in Community discussions."""
    return _has_role(user, Profile.Role.FARMER) or _has_role(user, Profile.Role.BUYER)


def _is_community_admin(user, permission):
    """Match product moderation policy using CommunityPost model permissions."""
    return user.is_superuser or (user.is_staff and user.has_perm(f'agriapp.{permission}_communitypost'))


def _can_manage_community_post(user, post, permission):
    """Allow a member to manage their own post or a permitted moderator any post."""
    owns_post = _is_community_member(user) and post.author_id == user.pk
    return owns_post or _is_community_admin(user, permission)


def _community_page_context(request, form=None):
    """Build the persistent feed and per-post moderation controls."""
    user = request.user
    is_member = _is_community_member(user)
    can_change_all = _is_community_admin(user, 'change')
    can_delete_all = _is_community_admin(user, 'delete')
    posts = list(CommunityPost.objects.select_related('author').all())
    topic_totals = dict(CommunityPost.objects.values_list('topic').annotate(total=Count('pk')))
    topic_labels = {
        'soil-health': _('Soil health'), 'pest-management': _('Pest management'),
        'market-access': _('Market access'), 'water-saving': _('Water saving'),
        'other': _('Other farming topic'),
    }
    community_topics = [
        (topic_labels[value], topic_totals.get(value, 0)) for value, _label in CommunityPost.Topic.choices
    ]
    for post in posts:
        post.topic_label = topic_labels[post.topic]
        is_owner = user.is_authenticated and post.author_id == user.pk and is_member
        post.can_edit = is_owner or can_change_all
        post.can_delete = is_owner or can_delete_all

    return {
        'posts': posts,
        'community_topics': community_topics,
        'form': form,
        'can_post': is_member or _is_community_admin(user, 'add'),
    }


def community(request):
    """Show persistent discussions and accept authenticated member posts."""
    if request.method == 'POST':
        if not request.user.is_authenticated:
            return redirect(f"{reverse('login')}?next={reverse('community')}")
        if not _is_community_member(request.user) and not _is_community_admin(request.user, 'add'):
            raise PermissionDenied

        form = CommunityPostForm(request.POST)
        if form.is_valid():
            post = form.save(commit=False)
            post.author = request.user
            # AgriConnect currently displays account usernames as member names.
            post.author_name = request.user.get_username()
            post.save()
            messages.success(request, _('Your discussion was posted.'))
            return redirect('community')
    else:
        form = CommunityPostForm() if (
            _is_community_member(request.user) or _is_community_admin(request.user, 'add')
        ) else None

    return render(request, 'community.html', _community_page_context(request, form))


@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def community_post_edit(request, pk):
    """Edit a discussion only as its Farmer/Buyer author or an authorized admin."""
    post = get_object_or_404(CommunityPost, pk=pk)
    if not _can_manage_community_post(request.user, post, 'change'):
        raise PermissionDenied

    if request.method == 'POST':
        form = CommunityPostForm(request.POST, instance=post)
        if form.is_valid():
            form.save()
            messages.success(request, _('Your discussion was updated.'))
            return redirect('community')
    else:
        form = CommunityPostForm(instance=post)

    context = _community_page_context(request)
    context.update({'form': form, 'editing_post': post, 'can_post': True})
    return render(request, 'community.html', context)


@login_required(login_url='login')
@require_http_methods(['GET', 'POST'])
def community_post_delete(request, pk):
    """Confirm deletion with GET and delete only with an authorized POST."""
    post = get_object_or_404(CommunityPost, pk=pk)
    if not _can_manage_community_post(request.user, post, 'delete'):
        raise PermissionDenied

    if request.method == 'POST':
        post.delete()
        messages.success(request, _('Your discussion was deleted.'))
        return redirect('community')

    return render(request, 'community_post_confirm_delete.html', {'post': post})
