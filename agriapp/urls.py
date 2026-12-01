from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import views

urlpatterns = [
    path('', views.home, name='home'),
    path('signup/', views.signup, name='signup'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('password-reset/', auth_views.PasswordResetView.as_view(
        template_name='password_reset_form.html',
        email_template_name='password_reset_email.html',
        subject_template_name='password_reset_subject.txt',
        success_url=reverse_lazy('password_reset_done'),
    ), name='password_reset'),
    path('password-reset/done/', auth_views.PasswordResetDoneView.as_view(
        template_name='password_reset_done.html',
    ), name='password_reset_done'),
    path('password-reset/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(
        template_name='password_reset_confirm.html',
        success_url=reverse_lazy('password_reset_complete'),
    ), name='password_reset_confirm'),
    path('password-reset/complete/', auth_views.PasswordResetCompleteView.as_view(
        template_name='password_reset_complete.html',
    ), name='password_reset_complete'),
    path('marketplace/', views.marketplace, name='marketplace'),
    path('products/<int:pk>/', views.product_detail, name='product_detail'),
    path('profile/', views.profile_edit, name='profile'),
    path('profile/image/', views.profile_image_upload, name='profile_image_upload'),
    path('profile/image/remove/', views.profile_image_remove, name='profile_image_remove'),
    path('marketplace/search-memory/', views.marketplace_search_memory, name='marketplace_search_memory'),
    path('marketplace/search-memory/clear/', views.marketplace_search_clear, name='marketplace_search_clear'),
    path('marketplace/view-preference/', views.marketplace_view_preference, name='marketplace_view_preference'),
    # Keep the existing marketplace name and provide the Lab 4 product-list name.
    path('marketplace/', views.marketplace, name='product_list'),
    path('marketplace/add/', views.product_create, name='product_create'),
    path('marketplace/<int:pk>/edit/', views.product_update, name='product_update'),
    path('marketplace/<int:pk>/delete/', views.product_delete, name='product_delete'),
    path('marketplace/<int:pk>/document/', views.product_document, name='product_document'),
    path('products/<int:pk>/reviews/', views.product_review_create, name='product_review_create'),
    path('reviews/<int:pk>/edit/', views.product_review_edit, name='product_review_edit'),
    path('reviews/<int:pk>/delete/', views.product_review_delete, name='product_review_delete'),
    path('community/', views.community, name='community'),
    path('community/members/<str:username>/', views.community_member_profile, name='community_member_profile'),
    path('community/posts/<int:pk>/replies/', views.community_reply_create, name='community_reply_create'),
    path('community/replies/<int:pk>/edit/', views.community_reply_edit, name='community_reply_edit'),
    path('community/replies/<int:pk>/delete/', views.community_reply_delete, name='community_reply_delete'),
    path('community/posts/<int:pk>/like/', views.community_post_like, name='community_post_like'),
    path('community/posts/<int:pk>/edit/', views.community_post_edit, name='community_post_edit'),
    path('community/posts/<int:pk>/delete/', views.community_post_delete, name='community_post_delete'),
]
