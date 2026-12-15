import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cases.models import Claim, ClaimDocument
from cases.validators import MAX_SCAN_BYTES

from .helpers import make_case, make_staff

PDF = b"%PDF-1.4\n% test file\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20

TEMP_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class ScanUploadTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        make_staff()
        self.client.login(username="officer", password="pw-12345!")
        self.case = make_case()
        self.claim = Claim.objects.create(case=self.case, full_name="Uwase Aline",
                                          national_id="1198080000000777", relationship="spouse")
        self.doc = self.claim.documents.get(doc_type="civil_status")

    def upload(self, name, content, doc=None):
        doc = doc or self.doc
        return self.client.post(reverse("cases:document_update", args=[doc.pk]), {
            "received_on": timezone.localdate().isoformat(),
            "scan": SimpleUploadedFile(name, content),
        }, follow=True)

    def test_pdf_upload_marks_received_and_logs_it(self):
        self.upload("Marriage Uwase.pdf", PDF)
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, ClaimDocument.Status.RECEIVED)
        self.assertTrue(self.doc.scan)
        self.assertNotIn("Uwase", self.doc.scan.name)  # random file name, no personal data
        self.assertTrue(self.doc.scan.name.endswith(".pdf"))
        self.assertTrue(self.case.events.filter(action__contains="scan attached").exists())

    def test_png_upload_is_accepted(self):
        self.upload("id.png", PNG)
        self.doc.refresh_from_db()
        self.assertTrue(self.doc.scan)

    def test_wrong_extension_is_refused(self):
        response = self.upload("virus.exe", b"MZ\x90\x00")
        self.assertContains(response, "Upload a PDF, JPG or PNG file.")
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, ClaimDocument.Status.MISSING)

    def test_renamed_file_is_refused(self):
        response = self.upload("fake.pdf", b"MZ\x90\x00 not a pdf")
        self.assertContains(response, "not a real PDF file")
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.scan)

    def test_large_file_is_refused(self):
        response = self.upload("big.pdf", PDF + b"0" * MAX_SCAN_BYTES)
        self.assertContains(response, "larger than 5 MB")

    def test_staff_can_open_scan(self):
        self.upload("m.pdf", PDF)
        response = self.client.get(reverse("cases:document_scan", args=[self.doc.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertEqual(b"".join(response.streaming_content), PDF)
        self.assertIn(self.case.reference, response["Content-Disposition"])

    def test_anonymous_cannot_open_scan(self):
        self.upload("m.pdf", PDF)
        self.client.logout()
        response = self.client.get(reverse("cases:document_scan", args=[self.doc.pk]))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.startswith(reverse("login")))

    def test_no_scan_gives_404(self):
        response = self.client.get(reverse("cases:document_scan", args=[self.doc.pk]))
        self.assertEqual(response.status_code, 404)

    def test_mark_missing_deletes_the_file(self):
        self.upload("m.pdf", PDF)
        self.doc.refresh_from_db()
        storage, name = self.doc.scan.storage, self.doc.scan.name
        self.client.post(reverse("cases:document_update", args=[self.doc.pk]), {"status": "missing"})
        self.doc.refresh_from_db()
        self.assertFalse(self.doc.scan)
        self.assertFalse(storage.exists(name))

    def test_replacing_a_scan_deletes_the_old_file(self):
        self.upload("a.pdf", PDF)
        self.doc.refresh_from_db()
        old = self.doc.scan.name
        self.upload("b.png", PNG)
        self.doc.refresh_from_db()
        self.assertNotEqual(self.doc.scan.name, old)
        self.assertFalse(self.doc.scan.storage.exists(old))

    def test_deleting_the_case_deletes_files(self):
        self.upload("m.pdf", PDF)
        self.doc.refresh_from_db()
        storage, name = self.doc.scan.storage, self.doc.scan.name
        self.case.delete()
        self.assertFalse(storage.exists(name))

    def test_public_tracker_shows_copy_on_file_but_no_link(self):
        self.upload("m.pdf", PDF)
        self.client.logout()
        page = self.client.get(reverse("cases:track_case"), {
            "reference": self.case.reference, "national_id": "1198080000000777"}).content.decode()
        self.assertIn("Copy kept (fingerprint)", page)
        self.doc.refresh_from_db()
        self.assertIn(self.doc.short_fingerprint, page)
        self.assertNotIn(reverse("cases:document_scan", args=[self.doc.pk]), page)
