import shutil
import tempfile
from decimal import Decimal

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from cases.models import Case, Claim, Payment, ValuationItem, ValuationReport

from .helpers import make_case, make_staff

TODAY = timezone.localdate


def verified_claim(case, nid="1198080000000777", share=100, bank="BK 1"):
    return Claim.objects.create(case=case, full_name="Uwase Aline", national_id=nid,
                                relationship="other", status="verified", share_percent=share,
                                bank_account=bank)


class ValuationItemTests(TestCase):
    def setUp(self):
        make_staff()
        self.client.login(username="officer", password="pw-12345!")
        self.case = make_case(approved_on=TODAY(), stage="verification")

    def add(self, category, description, amount):
        return self.client.post(reverse("cases:valuation_item_add", args=[self.case.reference]),
                                {"category": category, "description": description, "amount": amount})

    def test_items_set_the_case_total(self):
        self.add("land", "600 m² plot", "6000000")
        self.add("building", "Brick house", "3000000")
        self.add("trees", "40 avocado trees", "400000")
        self.case.refresh_from_db()
        self.assertEqual(self.case.valuation_amount, Decimal("9400000"))
        self.assertEqual(self.case.fair_compensation, Decimal("9870000"))  # + 5% (Art. 28)
        self.assertEqual(self.case.events.filter(action__startswith="Valuation item added").count(), 3)

    def test_removing_an_item_updates_the_total(self):
        self.add("land", "Plot", "1000")
        self.add("crops", "Beans", "500")
        item = ValuationItem.objects.get(description="Beans")
        self.client.post(reverse("cases:valuation_item_delete", args=[item.pk]))
        self.case.refresh_from_db()
        self.assertEqual(self.case.valuation_amount, Decimal("1000"))

    def test_valuation_is_locked_once_payments_start(self):
        self.add("land", "Plot", "1000")
        Payment.objects.create(claim=verified_claim(self.case), amount=100, paid_on=TODAY(), reference="T")
        response = self.add("crops", "Beans", "500")
        self.case.refresh_from_db()
        self.assertEqual(self.case.valuation_amount, Decimal("1000"))
        self.assertContains(self.client.get(response.url), "can no longer change")

    def test_valuation_basis_is_recorded(self):
        self.client.post(reverse("cases:valuation_report_update", args=[self.case.reference]), {
            "valuer_name": "Mugisha Eric", "valuer_irpv_number": "IRPV-0123", "price_edition": "2021"})
        report = ValuationReport.objects.get(case=self.case)
        self.assertEqual((report.valuer_irpv_number, report.price_edition), ("IRPV-0123", "2021"))


class BalanceTests(TestCase):
    """Partial payments must be visible (the Rutsiro 'signed as paid in full' problem)."""

    def setUp(self):
        make_staff()
        self.client.login(username="officer", password="pw-12345!")
        # Fair compensation = 1,000,000 + 5% = 1,050,000
        self.case = make_case(approved_on=TODAY(), stage="ready", valuation_amount=1000000)
        self.a = verified_claim(self.case, "1198080000000001", share=60)
        self.b = verified_claim(self.case, "1198080000000002", share=40)

    def pay(self, claim, amount):
        return self.client.post(reverse("cases:payment_add", args=[claim.pk]), {
            "amount": str(amount), "paid_on": TODAY().isoformat(), "reference": "TRF"}, follow=True)

    def test_assessed_paid_and_balance(self):
        self.assertEqual(self.a.assessed_amount, Decimal("630000"))
        self.pay(self.a, 200000)
        self.assertEqual(self.a.paid_total, Decimal("200000"))
        self.assertEqual(self.a.balance, Decimal("430000"))
        self.assertFalse(self.a.fully_paid)

    def test_balance_can_be_paid_later(self):
        self.pay(self.a, 200000)
        self.pay(self.a, 430000)
        self.assertTrue(self.a.fully_paid)
        self.assertEqual(self.a.payments.count(), 2)

    def test_overpayment_is_refused(self):
        response = self.pay(self.a, 700000)
        self.assertContains(response, "more than the claimant")
        self.assertFalse(self.a.payments.exists())

    def test_case_cannot_be_marked_paid_while_a_balance_remains(self):
        self.pay(self.a, 630000)
        self.pay(self.b, 100000)
        self.assertIn("not received their full assessed amount", self.case.stage_change_error(Case.Stage.PAID))
        self.pay(self.b, 320000)
        self.assertIsNone(self.case.stage_change_error(Case.Stage.PAID))

    def test_fully_paid_claimant_cannot_be_paid_again(self):
        self.pay(self.a, 630000)
        response = self.client.get(reverse("cases:payment_add", args=[self.a.pk]), follow=True)
        self.assertContains(response, "already received their full assessed amount")

    def test_payment_statement_shows_the_balance(self):
        self.pay(self.a, 200000)
        page = self.client.get(reverse("cases:claim_receipt", args=[self.a.pk])).content.decode()
        self.assertIn("630,000 RWF", page)
        self.assertIn("430,000 RWF", page)
        self.assertIn("Not paid in full", page)

    def test_claimant_sees_their_balance_on_the_public_tracker(self):
        self.pay(self.a, 200000)
        self.client.logout()
        page = self.client.get(reverse("cases:track_case"), {
            "reference": self.case.reference, "national_id": "1198080000000001"}).content.decode()
        self.assertIn("430,000 RWF", page)
        self.assertIn("Do not sign that you were paid in full", page)

    def test_receipts_are_staff_only(self):
        self.client.logout()
        for name in ("cases:claim_receipt", "cases:documents_receipt"):
            response = self.client.get(reverse(name, args=[self.a.pk]))
            self.assertEqual(response.status_code, 302, name)


TEMP_MEDIA = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class DocumentReceiptTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        self.user = make_staff()
        self.client.login(username="officer", password="pw-12345!")
        self.claim = verified_claim(make_case())
        self.doc = self.claim.documents.get(doc_type="id")

    def upload(self, content=b"%PDF-1.4 original"):
        self.client.post(reverse("cases:document_update", args=[self.doc.pk]), {
            "received_on": TODAY().isoformat(), "scan": SimpleUploadedFile("id.pdf", content)})
        self.doc.refresh_from_db()

    def test_fingerprint_and_receiver_are_recorded(self):
        import hashlib
        self.upload()
        self.assertEqual(self.doc.scan_sha256, hashlib.sha256(b"%PDF-1.4 original").hexdigest())
        self.assertEqual(self.doc.received_by, self.user)
        self.assertTrue(self.doc.scan_matches_fingerprint())

    def test_receipt_detects_a_changed_file(self):
        self.upload()
        page = self.client.get(reverse("cases:documents_receipt", args=[self.claim.pk])).content.decode()
        self.assertIn(self.doc.short_fingerprint, page)
        self.assertIn("file unchanged", page)
        with open(self.doc.scan.path, "wb") as f:  # someone swaps the file on disk
            f.write(b"%PDF-1.4 tampered")
        page = self.client.get(reverse("cases:documents_receipt", args=[self.claim.pk])).content.decode()
        self.assertIn("file changed", page)

    def test_mark_missing_clears_the_fingerprint(self):
        self.upload()
        self.client.post(reverse("cases:document_update", args=[self.doc.pk]), {"status": "missing"})
        self.doc.refresh_from_db()
        self.assertEqual((self.doc.scan_sha256, self.doc.received_by), ("", None))
