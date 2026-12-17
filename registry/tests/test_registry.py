import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from cases.tests.helpers import make_case, make_parcel, make_staff
from registry.models import Application, Location, Owner, Ownership, Parcel


TEMP_MEDIA = tempfile.mkdtemp()


def pdf(name="paper.pdf", body=b"%PDF-1.4 test"):
    return SimpleUploadedFile(name, body, content_type="application/pdf")


def application_data(location, **overrides):
    data = {"full_name": "Uwase Aline", "national_id": "1199080000000123", "phone": "0788000000",
            "location": location.pk, "upi": "1/02/03/04/5678", "size_sqm": 600,
            "land_use": "residential"}
    data.update(overrides)
    return data


def ready_application(location, **kw):
    """A submitted application with its papers attached and every officer check done."""
    from registry.models import ApplicationDocument
    fields = {**application_data(location), "location": location,
              "identity_checked": True, "papers_checked": True, "no_conflict_checked": True, **kw}
    app = Application.objects.create(**fields)
    for doc_type in app.required_documents():
        ApplicationDocument.objects.create(application=app, doc_type=doc_type, scan=pdf(),
                                           scan_sha256="0" * 64)
    return app


class TempMediaMixin:
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class PublicApplicationTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.location = Location.objects.get(district="Gasabo", sector="Kimironko")

    def test_apply_creates_application_with_reference(self):
        response = self.client.post(reverse("registry:apply"), {
            **application_data(self.location), "confirmation": pdf(), "cell_committee": pdf()})
        app = Application.objects.get()
        self.assertRegex(app.reference, r"^APP-\d{4}-\d{5}$")
        self.assertContains(response, app.reference)

    def test_national_id_must_be_16_digits(self):
        response = self.client.post(reverse("registry:apply"),
                                    application_data(self.location, national_id="12345"))
        self.assertEqual(Application.objects.count(), 0)
        self.assertContains(response, "exactly 16 digits")

    def test_track_shows_status(self):
        app = Application.objects.create(**{**application_data(self.location), "location": self.location})
        response = self.client.get(reverse("registry:track_application"), {"reference": app.reference.lower()})
        self.assertContains(response, "Submitted")

    def test_stats_api(self):
        make_case()
        data = self.client.get(reverse("registry:api_stats")).json()
        self.assertEqual(set(data), {"open_cases", "on_hold_cases", "overdue_cases", "paid_to_families"})
        self.assertEqual(data["open_cases"], 1)
        self.assertEqual(data["on_hold_cases"], 1)  # no claimants yet
        self.assertEqual(data["paid_to_families"], 0)

    def test_home_page_explains_rights_and_papers(self):
        page = self.client.get(reverse("registry:home")).content.decode()
        for text in ("Your rights", "Art. 28", "Art. 38", "Papers to bring", "Succession document",
                     "Proof of right", "Payment stuck?", "Ombudsman"):
            self.assertIn(text, page)

    def test_papers_to_bring_match_the_claimant_checklist(self):
        from cases.models import Claim, ClaimDocument
        from registry.views import papers_to_bring
        labels = dict(ClaimDocument.DocType.choices)
        rows = dict(papers_to_bring())
        for who, relationship in (("Registered owner", "owner"), ("Spouse", "spouse"),
                                  ("Child, sibling or other heir", "child"),
                                  ("Anyone else, for example a buyer", "other")):
            expected = [labels[d] for d in Claim(relationship=relationship).required_documents()]
            self.assertEqual(rows["Everyone"] + rows[who], expected, who)

    def test_finished_and_retracted_cases_are_not_open(self):
        for n, stage in enumerate(("paid", "closed", "retracted")):
            make_case(stage=stage, parcel=make_parcel(upi=f"1/01/01/01/{200 + n}"))
        self.assertEqual(self.client.get(reverse("registry:api_stats")).json()["open_cases"], 0)


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class StaffRegistryTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.user = make_staff()
        self.client.login(username="officer", password="pw-12345!")
        self.location = Location.objects.get(district="Gasabo", sector="Kimironko")

    def make_application(self, **kw):
        return ready_application(self.location, **kw)

    def test_approve_creates_owner_parcel_and_full_ownership(self):
        app = self.make_application()
        self.client.post(reverse("registry:application_detail", args=[app.pk]),
                         {"approve": "1", "upi": "1/02/03/04/5678"})
        app.refresh_from_db()
        self.assertEqual(app.status, "approved")
        self.assertEqual(app.processed_by, self.user)
        self.assertEqual(app.parcel.upi, "1/02/03/04/5678")
        ownership = Ownership.objects.get(parcel=app.parcel)
        self.assertEqual((ownership.owner.national_id, ownership.share_percent), ("1199080000000123", 100))

    def test_approve_reuses_existing_owner(self):
        Owner.objects.create(full_name="Uwase Aline", national_id="1199080000000123")
        app = self.make_application()
        self.client.post(reverse("registry:application_detail", args=[app.pk]),
                         {"approve": "1", "upi": "1/02/03/04/5678"})
        self.assertEqual(Owner.objects.count(), 1)

    def test_duplicate_upi_is_refused(self):
        make_parcel(upi="1/02/03/04/5678")
        app = self.make_application()
        response = self.client.post(reverse("registry:application_detail", args=[app.pk]),
                                    {"approve": "1", "upi": "1/02/03/04/5678"})
        self.assertContains(response, "already registered")
        app.refresh_from_db()
        self.assertEqual(app.status, "submitted")

    def test_reject_records_reason(self):
        app = self.make_application()
        self.client.post(reverse("registry:application_detail", args=[app.pk]),
                         {"reject": "1", "reason": "Boundary overlap"})
        app.refresh_from_db()
        self.assertEqual((app.status, app.rejection_reason), ("rejected", "Boundary overlap"))

    def test_parcel_shares_must_total_100(self):
        a = Owner.objects.create(full_name="A", national_id="1198080000000001")
        b = Owner.objects.create(full_name="B", national_id="1198080000000002")
        data = {"upi": "1/01/01/01/1", "location": self.location.pk, "size_sqm": 400,
                "land_use": "residential", "ownerships-TOTAL_FORMS": "2",
                "ownerships-INITIAL_FORMS": "0", "ownerships-MIN_NUM_FORMS": "1",
                "ownerships-MAX_NUM_FORMS": "1000",
                "ownerships-0-owner": a.pk, "ownerships-0-share_percent": "60",
                "ownerships-1-owner": b.pk, "ownerships-1-share_percent": "30"}
        response = self.client.post(reverse("registry:parcel_add"), data)
        self.assertContains(response, "add up to 90%")
        self.assertEqual(Parcel.objects.count(), 0)
        data["ownerships-1-share_percent"] = "40"
        self.client.post(reverse("registry:parcel_add"), data)
        self.assertEqual(Parcel.objects.get().owners.count(), 2)

    def test_deleting_used_location_is_blocked(self):
        make_parcel()
        used = Location.objects.get(district="Bugesera", sector="Nyamata")
        response = self.client.post(reverse("registry:location_delete", args=[used.pk]), follow=True)
        self.assertContains(response, "other records still use it")
        self.assertTrue(Location.objects.filter(pk=used.pk).exists())


class RwandaSectorsTests(TestCase):
    def test_all_30_districts_and_416_sectors_are_loaded(self):
        self.assertEqual(Location.objects.count(), 416)
        self.assertEqual(Location.objects.values("district").distinct().count(), 30)
        self.assertEqual(Location.objects.filter(district="Bugesera").count(), 15)
        self.assertTrue(Location.objects.filter(district="Nyarugenge", sector="Nyamirambo").exists())

    def test_application_form_groups_sectors_by_district(self):
        from registry.forms import ApplicationForm
        groups = dict(ApplicationForm().fields["location"].choices[1:])
        self.assertEqual(len(groups), 30)
        self.assertEqual(len(groups["Gasabo"]), 15)
