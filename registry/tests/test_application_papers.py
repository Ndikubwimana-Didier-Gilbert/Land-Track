import hashlib

from django.test import TestCase, override_settings
from django.urls import reverse

from cases.tests.helpers import make_parcel, make_staff
from registry.models import Application, ApplicationDocument, Location

from .test_registry import TEMP_MEDIA, TempMediaMixin, application_data, pdf, ready_application

D = ApplicationDocument.DocType


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ApplyWithPapersTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.location = Location.objects.get(district="Gasabo", sector="Kimironko")

    def apply(self, **extra):
        return self.client.post(reverse("registry:apply"), {**application_data(self.location), **extra})

    def test_required_papers_are_saved_with_a_fingerprint(self):
        self.apply(confirmation=pdf(body=b"%PDF-1.4 sheet"), cell_committee=pdf())
        app = Application.objects.get()
        sheet = app.documents.get(doc_type=D.CONFIRMATION_SHEET)
        self.assertEqual(sheet.scan_sha256, hashlib.sha256(b"%PDF-1.4 sheet").hexdigest())
        self.assertIsNone(sheet.uploaded_by)  # uploaded by the applicant
        self.assertEqual(app.missing_documents(), [])

    def test_papers_are_required(self):
        response = self.apply(confirmation=pdf())
        self.assertEqual(Application.objects.count(), 0)
        self.assertContains(response, "This field is required")

    def test_married_applicants_attach_marriage_papers(self):
        response = self.apply(confirmation=pdf(), cell_committee=pdf(), is_married="on")
        self.assertEqual(Application.objects.count(), 0)
        self.assertContains(response, "Married applicants must attach this paper", count=2)
        self.apply(confirmation=pdf(), cell_committee=pdf(), is_married="on",
                   civil_status=pdf(), spouse_agreement=pdf())
        self.assertEqual(Application.objects.get().documents.count(), 4)

    def test_fake_files_are_refused(self):
        response = self.apply(confirmation=pdf(body=b"MZ not a pdf"), cell_committee=pdf())
        self.assertEqual(Application.objects.count(), 0)
        self.assertContains(response, "not a real PDF")

    def test_upi_is_required(self):
        response = self.apply(upi="", confirmation=pdf(), cell_committee=pdf())
        self.assertEqual(Application.objects.count(), 0)
        self.assertContains(response, "This field is required")


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class OfficerChecksTests(TempMediaMixin, TestCase):
    def setUp(self):
        self.user = make_staff()
        self.client.login(username="officer", password="pw-12345!")
        self.location = Location.objects.get(district="Gasabo", sector="Kimironko")

    def detail(self, app, data, files=None, follow=True):
        return self.client.post(reverse("registry:application_detail", args=[app.pk]), data, follow=follow)

    def test_approval_is_blocked_until_every_check_is_done(self):
        app = ready_application(self.location, no_conflict_checked=False)
        response = self.detail(app, {"approve": "1", "upi": app.upi})
        self.assertContains(response, "cannot be approved yet")
        self.assertContains(response, "No one else (or the State) claims this parcel")
        app.refresh_from_db()
        self.assertEqual(app.status, "submitted")

    def test_approval_is_blocked_while_a_paper_is_missing(self):
        app = ready_application(self.location)
        app.documents.get(doc_type=D.CELL_COMMITTEE).delete()
        self.detail(app, {"approve": "1", "upi": app.upi})
        app.refresh_from_db()
        self.assertEqual(app.status, "submitted")

    def test_saving_checks_records_who_and_when(self):
        app = ready_application(self.location, identity_checked=False, papers_checked=False,
                                no_conflict_checked=False)
        self.detail(app, {"checks": "1", "identity_checked": "on", "papers_checked": "on",
                          "no_conflict_checked": "on"})
        app.refresh_from_db()
        self.assertTrue(app.identity_checked and app.papers_checked and app.no_conflict_checked)
        self.assertEqual(app.checked_by, self.user)
        self.assertIsNotNone(app.checked_at)

    def test_officer_can_add_a_paper_brought_to_the_office(self):
        app = ready_application(self.location)
        app.documents.get(doc_type=D.CELL_COMMITTEE).delete()
        self.detail(app, {"add_paper": "1", "doc_type": D.CELL_COMMITTEE, "scan": pdf()})
        document = app.documents.get(doc_type=D.CELL_COMMITTEE)
        self.assertEqual(document.uploaded_by, self.user)
        self.assertEqual(app.approval_blockers(), [])

    def test_ready_application_is_approved_with_the_upi_given(self):
        app = ready_application(self.location)
        page = self.client.get(reverse("registry:application_detail", args=[app.pk]))
        self.assertContains(page, 'value="1/02/03/04/5678"')  # approve form pre-filled
        self.detail(app, {"approve": "1", "upi": app.upi})
        app.refresh_from_db()
        self.assertEqual((app.status, app.parcel.upi), ("approved", "1/02/03/04/5678"))

    def test_warnings_for_duplicates_and_registered_upi(self):
        make_parcel(upi="1/02/03/04/5678")
        first = ready_application(self.location)
        ready_application(self.location)
        warnings = first.warnings()
        self.assertIn("The same person has another pending application in this sector.", warnings)
        self.assertIn("Another pending application gives the same UPI 1/02/03/04/5678.", warnings)
        self.assertIn("UPI 1/02/03/04/5678 is already registered in LandTrack.", warnings)

    def test_papers_are_staff_only(self):
        app = ready_application(self.location)
        document = app.documents.first()
        url = reverse("registry:application_scan", args=[document.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_applicant_sees_missing_papers_and_checks_but_no_personal_data(self):
        app = ready_application(self.location, papers_checked=False)
        app.documents.get(doc_type=D.CELL_COMMITTEE).delete()
        self.client.logout()
        page = self.client.get(reverse("registry:track_application"), {"reference": app.reference})
        self.assertContains(page, "Land ownership information document (cell land committee): missing")
        self.assertContains(page, "Identity checked against the original ID")
        self.assertNotContains(page, app.national_id)
