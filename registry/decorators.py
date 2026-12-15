from django.contrib import messages
from django.contrib.auth.decorators import user_passes_test
from django.db.models import ProtectedError
from django.shortcuts import redirect, render

# Only logged-in land office staff may use the staff zone. Anyone else is sent to the login page.
staff_required = user_passes_test(lambda u: u.is_active and u.is_staff)


def confirm_delete(request, obj, list_url, what):
    """Shared 'are you sure?' page for deleting a record.

    Records still used elsewhere (for example a location that has parcels) are protected
    by the database, so we show a friendly message instead of crashing.
    """
    if request.method == "POST":
        try:
            obj.delete()
            messages.success(request, f"{what} deleted.")
        except ProtectedError:
            messages.error(request, f"Cannot delete this {what.lower()}: other records still use it.")
        return redirect(list_url)
    return render(request, "staff/confirm_delete.html",
                  {"object": obj, "what": what, "cancel_url": list_url})
