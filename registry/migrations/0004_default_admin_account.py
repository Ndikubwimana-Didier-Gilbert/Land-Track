"""
Creates a default staff account so the project can be tested right after `migrate`.

    username: admin
    password: LandTrack@2026

This is a student project, not a real government service. In a real deployment this
account must be deleted, or its password changed, before any real data is entered.
"""
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.db import migrations

USERNAME = "admin"
PASSWORD = "LandTrack@2026"


def create_admin(apps, schema_editor):
    # apps.get_model gives the User model as it was at this point of the migrations.
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    if not User.objects.filter(username=USERNAME).exists():
        User.objects.create(
            username=USERNAME,
            password=make_password(PASSWORD),  # stored hashed, never in plain text
            is_staff=True,       # can open the staff pages
            is_superuser=True,   # can also open /admin/
        )


def remove_admin(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    User.objects.filter(username=USERNAME).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0003_application_papers_and_checks"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [migrations.RunPython(create_admin, remove_admin)]
