from django.urls import include, path
from django.contrib import admin
from django.conf import settings
from django.http import Http404
from django.views.static import serve
from django.views.i18n import JavaScriptCatalog

urlpatterns = [
    path('admin/', admin.site.urls),
    path('i18n/', include('django.conf.urls.i18n')),
    path('jsi18n/', JavaScriptCatalog.as_view(domain='djangojs'), name='javascript-catalog'),
    path('', include('agriapp.urls')),
]

def serve_media_file(request, path):
    """Serve temporary demo uploads while keeping PDFs staff-only on this URL."""
    normalized_path = path.replace('\\', '/').lstrip('/')
    if normalized_path.startswith('products/documents/') and not request.user.is_staff:
        raise Http404
    return serve(request, path, document_root=settings.MEDIA_ROOT)


# File-backed uploads are served by Django for local use and temporary Render demos.
urlpatterns += [path('media/<path:path>', serve_media_file)]
