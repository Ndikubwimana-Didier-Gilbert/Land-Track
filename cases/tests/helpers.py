from django.contrib.auth.models import User

from cases.models import Case, Project
from registry.models import Location, Owner, Ownership, Parcel


def make_parcel(upi="1/01/01/01/100", owners=(("Owner One", "1198080000000001", 100),)):
    location, _ = Location.objects.get_or_create(district="Bugesera", sector="Nyamata")
    parcel = Parcel.objects.create(upi=upi, location=location, size_sqm=500, land_use="residential")
    for name, nid, share in owners:
        owner, _ = Owner.objects.get_or_create(national_id=nid, defaults={"full_name": name})
        Ownership.objects.create(parcel=parcel, owner=owner, share_percent=share)
    return parcel


def make_case(**kwargs):
    project = Project.objects.create(name="Test road", project_owner="RTDA",
                                     district="Bugesera", purpose="road")
    parcel = kwargs.pop("parcel", None) or make_parcel()
    return Case.objects.create(project=project, parcel=parcel, **kwargs)


def make_staff(username="officer"):
    return User.objects.create_user(username, password="pw-12345!", is_staff=True)
