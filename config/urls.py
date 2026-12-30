from django.urls import include, path

from fuel.views import route_map

urlpatterns = [
    path("", route_map, name="home"),
    path("api/", include("fuel.urls")),
]
