"""Main URL file: sends each address to the right app, like the class project."""
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    # Django's built-in login and logout views; the page is templates/registration/login.html.
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    # include() adds all URLs of an app (registry/urls.py and cases/urls.py).
    path("", include("registry.urls")),
    path("", include("cases.urls")),
]
