from django.contrib import admin
from django.urls import include, path, re_path
from smartmed import views as v

urlpatterns = [
    path("admin/", admin.site.urls),
    path("healthz/", v.health_view, name="healthz"),
    path("api/", include("smartmed.urls")),
    path("", v.index, name="index"),
    path("manifest.json", v.manifest, name="manifest"),
    path("sw.js", v.service_worker, name="service-worker"),
    re_path(r"^media/(?P<path>.*)$", v.media_file, name="serve-media"),
    re_path(r"^evidence/(?P<path>.*)$", v.serve_evidence, name="serve-evidence"),
]
