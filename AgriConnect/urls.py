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

def serve_development_media(request, path):
    """Keep PDFs off the public media URL; documents use the authenticated view."""
    normalized_path = path.replace('\\', '/').lstrip('/')
    if normalized_path.startswith('products/documents/') and not request.user.is_staff:
        raise Http404
    return serve(request, path, document_root=settings.MEDIA_ROOT)


# Django serves uploaded media this way only during local development.
if settings.DEBUG:
    urlpatterns += [path('media/<path:path>', serve_development_media)]
