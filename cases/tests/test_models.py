from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from cases.models import Case, Claim, ClaimDocument

from .helpers import make_case


def add_claim(case, nid="1198080000000099", status="pending", share=None, bank="", **kw):
    return Claim.objects.create(case=case, full_name="Claimant", national_id=nid,
                                relationship=kw.get("relationship", "owner"),
                                status=status, share_percent=share, bank_account=bank)


def receive_all(claim):
    claim.documents.update(status=ClaimDocument.Status.RECEIVED, received_on=timezone.localdate())


class ClockTests(TestCase):
    def test_no_clock_before_approval(self):
        case = make_case()
        self.assertIsNone(case.deadline)
        self.assertIsNone(case.days_left)
        self.assertFalse(case.is_overdue)

    def test_deadline_is_120_days_after_approval(self):
        approved = timezone.localdate() - timedelta(days=20)
        case = make_case(approved_on=approved, stage="approved")
        self.assertEqual(case.deadline, approved + timedelta(days=120))
        self.assertEqual(case.days_left, 100)
        self.assertEqual(case.clock_colour, "success")

    def test_warning_and_overdue(self):
        case = make_case(approved_on=timezone.localdate() - timedelta(days=95), stage="approved")
        self.assertEqual(case.clock_colour, "warning")
        case.approved_on = timezone.localdate() - timedelta(days=121)
        self.assertTrue(case.is_overdue)
        self.assertEqual(case.days_left, -1)
        self.assertEqual(case.clock_colour, "danger")

    def test_paid_case_is_never_overdue(self):
        case = make_case(approved_on=timezone.localdate() - timedelta(days=300), stage="paid")
        self.assertFalse(case.is_overdue)
        self.assertIsNone(case.estimated_penalty)

    def test_penalty_is_five_percent_when_overdue(self):
        case = make_case(approved_on=timezone.localdate() - timedelta(days=130), stage="approved",
                         valuation_amount=Decimal("10000000"))
        self.assertEqual(case.estimated_penalty, Decimal("500000"))

    def test_reference_is_generated(self):
        case = make_case()
        self.assertRegex(case.reference, r"^CMP-\d{4}-\d{5}$")


class RequiredDocumentTests(TestCase):
    def test_documents_depend_on_relationship(self):
        case = make_case()
        owner = add_claim(case, nid="1198080000000010", relationship="owner")
        spouse = add_claim(case, nid="1198080000000011", relationship="spouse")
        child = add_claim(case, nid="1198080000000012", relationship="child")
        types = lambda c: set(c.documents.values_list("doc_type", flat=True))  # noqa: E731
        self.assertEqual(types(owner), {"id", "title", "bank"})
        self.assertEqual(types(spouse), {"id", "marriage", "bank"})
        self.assertEqual(types(child), {"id", "succession", "bank"})
        self.assertTrue(all(d.status == "missing" for d in owner.documents.all()))


class HoldReasonTests(TestCase):
    def setUp(self):
        self.case = make_case(approved_on=timezone.localdate(), stage="verification")

    def test_no_claimants(self):
        self.assertEqual(self.case.hold_reasons(), ["No claimants registered yet"])

    def test_example_from_report(self):
        for i in range(3):
            c = add_claim(self.case, nid=f"11980800000001{i}0")
            receive_all(c)
        last = add_claim(self.case, nid="1198080000000200", status="verified", share=100, bank="BK 1")
        receive_all(last)
        last.documents.filter(doc_type="title").update(status="missing", received_on=None)
        self.assertEqual(self.case.hold_summary(), "On hold: 3 claims not verified, 1 document missing")

    def test_bank_details_and_shares(self):
        a = add_claim(self.case, nid="1198080000000301", status="verified", share=60)
        b = add_claim(self.case, nid="1198080000000302", status="verified", share=30, bank="BK 2")
        receive_all(a)
        receive_all(b)
        self.assertEqual(self.case.hold_reasons(), [
            "1 verified claimant without bank details",
            "Shares of verified claimants add up to 90%, not 100%",
        ])

    def test_rejected_claims_are_ignored(self):
        ok = add_claim(self.case, nid="1198080000000401", status="verified", share=100, bank="BK")
        receive_all(ok)
        add_claim(self.case, nid="1198080000000402", status="rejected")  # papers missing, but rejected
        self.assertEqual(self.case.hold_reasons(), [])

    def test_ready_requires_no_hold_reasons(self):
        add_claim(self.case)
        self.assertIn("Cannot mark ready", self.case.stage_change_error(Case.Stage.READY))

    def test_paid_requires_payments(self):
        ok = add_claim(self.case, status="verified", share=100, bank="BK")
        receive_all(ok)
        self.assertIsNone(self.case.stage_change_error(Case.Stage.READY))
        self.assertIn("no payment recorded", self.case.stage_change_error(Case.Stage.PAID))

    def test_stage_needs_approval_date(self):
        self.case.approved_on = None
        self.assertIn("approval date", self.case.stage_change_error(Case.Stage.VERIFICATION))
