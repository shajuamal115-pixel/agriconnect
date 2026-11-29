from django.contrib import admin
from .models import CommunityPost, Product, Profile


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'price', 'quantity', 'location', 'pickup_landmark', 'owner', 'created_at')
    search_fields = ('name', 'category', 'location', 'pickup_landmark', 'description', 'owner__username')
    list_filter = ('category', 'location', 'created_at')
    readonly_fields = ('created_at',)
    # New tag and review tables remain hidden until their migration is approved and applied.
    exclude = ('tags',)

    def delete_queryset(self, request, queryset):
        """Use the model delete method so attached uploads are cleaned up too."""
        for product in queryset.iterator():
            product.delete()


@admin.register(CommunityPost)
class CommunityPostAdmin(admin.ModelAdmin):
    list_display = ('title', 'topic', 'author_name', 'author', 'created_at', 'updated_at')
    search_fields = ('title', 'message', 'author_name', 'author__username')
    list_filter = ('topic', 'created_at', 'updated_at')
    readonly_fields = ('author', 'author_name', 'created_at', 'updated_at')
    fields = ('topic', 'title', 'message', 'author', 'author_name', 'created_at', 'updated_at')

    def save_model(self, request, obj, form, change):
        """Assign the logged-in moderator as author if creating from Admin."""
        if not change:
            obj.author = request.user
            obj.author_name = request.user.get_username()
        super().save_model(request, obj, form, change)


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'role')
    search_fields = ('user__username', 'user__email')
    list_filter = ('role',)


