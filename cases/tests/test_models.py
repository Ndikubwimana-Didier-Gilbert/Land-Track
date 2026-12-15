"""Model rules, checked against Law N° 32/2015 on expropriation in the public interest."""
from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from cases.models import Case, Claim, ClaimDocument, LegalStatus, Payment

from .helpers import make_case

TODAY = timezone.localdate


def days_ago(n):
    return TODAY() - timedelta(days=n)


def add_claim(case, nid="1198080000000099", status="pending", share=None, bank="", **kw):
    return Claim.objects.create(case=case, full_name="Claimant", national_id=nid,
                                relationship=kw.get("relationship", "owner"),
                                is_married=kw.get("is_married", False),
                                status=status, share_percent=share, bank_account=bank)


def receive_all(claim):
    claim.documents.update(status=ClaimDocument.Status.RECEIVED, received_on=TODAY())


def pay(claim, paid_on, amount=1000):
    return Payment.objects.create(claim=claim, amount=amount, paid_on=paid_on, reference="T")


class MoneyTests(TestCase):
    def test_fair_compensation_adds_5_percent_disturbance_allowance(self):
        """Art. 28: disturbance allowance is 5% of the property value."""
        case = make_case(valuation_amount=Decimal("10000000"))
        self.assertEqual(case.disturbance_allowance, Decimal("500000"))
        self.assertEqual(case.fair_compensation, Decimal("10500000"))

    def test_delay_compensation_is_5_percent_of_fair_compensation(self):
        """Art. 37: 5% of fair compensation (not of the bare valuation)."""
        case = make_case(approved_on=days_ago(130), stage="verification",
                         valuation_amount=Decimal("10000000"))
        self.assertEqual(case.delay_compensation_due, Decimal("525000"))

    def test_nothing_owed_within_the_120_days(self):
        case = make_case(approved_on=days_ago(10), stage="approved",
                         valuation_amount=Decimal("10000000"))
        self.assertIsNone(case.delay_compensation_due)


class ClockAndLegalStatusTests(TestCase):
    def test_no_clock_before_approval(self):
        case = make_case()
        self.assertIsNone(case.deadline)
        self.assertEqual(case.legal_status, LegalStatus.NOT_STARTED)

    def test_deadline_is_120_days_after_council_approval(self):
        """Art. 36."""
        case = make_case(approved_on=days_ago(20), stage="approved")
        self.assertEqual(case.deadline, days_ago(20) + timedelta(days=120))
        self.assertEqual(case.days_left, 100)
        self.assertEqual(case.legal_status, LegalStatus.ON_TIME)

    def test_unpaid_after_120_days_is_lapsed(self):
        """Art. 36: null and void unless otherwise agreed."""
        case = make_case(approved_on=days_ago(121), stage="verification")
        self.assertTrue(case.is_lapsed)
        self.assertEqual(case.legal_status, LegalStatus.LAPSED)
        self.assertIn("null and void", case.stage_change_error(Case.Stage.READY))

    def test_agreed_extension_without_5_percent_does_not_start(self):
        """Art. 37: the 5% must be paid before the extension starts."""
        case = make_case(approved_on=days_ago(130), stage="verification",
                         extension_agreed_on=days_ago(5), extension_until=TODAY() + timedelta(days=60))
        self.assertEqual(case.legal_status, LegalStatus.EXTENSION_UNPAID)
        self.assertTrue(case.is_lapsed)
        self.assertIn("5% delay compensation for the extension is not paid", case.hold_summary())

    def test_paid_extension_reopens_the_clock(self):
        case = make_case(approved_on=days_ago(130), stage="verification",
                         extension_agreed_on=days_ago(5), extension_until=TODAY() + timedelta(days=60),
                         extension_penalty_paid_on=days_ago(2))
        self.assertEqual(case.legal_status, LegalStatus.EXTENDED)
        self.assertFalse(case.is_lapsed)
        self.assertEqual(case.days_left, 60)
        self.assertEqual(case.latest_extension_date, case.deadline + timedelta(days=365))

    def test_extension_that_ran_out_is_lapsed(self):
        case = make_case(approved_on=days_ago(300), stage="verification",
                         extension_agreed_on=days_ago(170), extension_until=days_ago(1),
                         extension_penalty_paid_on=days_ago(170))
        self.assertEqual(case.legal_status, LegalStatus.LAPSED)

    def test_paid_on_time_and_paid_late(self):
        case = make_case(approved_on=days_ago(200), stage="paid")
        claim = add_claim(case, status="verified", share=100, bank="BK")
        pay(claim, paid_on=days_ago(150))  # day 50
        self.assertEqual(case.legal_status, LegalStatus.PAID_ON_TIME)
        claim.payments.update(paid_on=days_ago(10))  # day 190
        self.assertEqual(case.legal_status, LegalStatus.PAID_LATE)

    def test_relocation_deadline_is_120_days_after_last_payment(self):
        """Art. 36: owner relocates within 120 days after payment."""
        case = make_case(approved_on=days_ago(100), stage="paid")
        pay(add_claim(case, status="verified", share=100, bank="BK"), paid_on=days_ago(10))
        self.assertEqual(case.relocation_deadline, days_ago(10) + timedelta(days=120))

    def test_works_before_payment_is_flagged(self):
        """Art. 35: payment comes before relocation."""
        case = make_case(approved_on=days_ago(50), stage="verification", works_started_on=days_ago(5))
        self.assertTrue(case.works_before_payment)

    def test_retraction_owes_5_percent_and_10_after_an_extension(self):
        """Art. 37: 5% on retraction, another 5% if retracted after an agreed extension."""
        case = make_case(approved_on=days_ago(50), stage="retracted",
                         valuation_amount=Decimal("10000000"))
        self.assertEqual(case.legal_status, LegalStatus.RETRACTED)
        self.assertEqual(case.delay_compensation_due, Decimal("525000"))
        case.extension_agreed_on = days_ago(1)
        self.assertEqual(case.delay_compensation_due, Decimal("1050000"))

    def test_reference_is_generated(self):
        self.assertRegex(make_case().reference, r"^CMP-\d{4}-\d{5}$")


class RequiredDocumentTests(TestCase):
    def test_documents_depend_on_relationship_and_marriage(self):
        """Art. 26: married owners need a civil status certificate and matrimonial regime proof."""
        case = make_case()
        types = lambda c: set(c.documents.values_list("doc_type", flat=True))  # noqa: E731
        owner = add_claim(case, nid="1198080000000010", relationship="owner")
        married_owner = add_claim(case, nid="1198080000000011", relationship="owner", is_married=True)
        spouse = add_claim(case, nid="1198080000000012", relationship="spouse")
        child = add_claim(case, nid="1198080000000013", relationship="child")
        self.assertEqual(types(owner), {"id", "title"})
        self.assertEqual(types(married_owner), {"id", "title", "civil_status", "regime"})
        self.assertEqual(types(spouse), {"id", "civil_status", "regime"})
        self.assertEqual(types(child), {"id", "succession"})

    def test_marking_married_later_adds_the_papers(self):
        claim = add_claim(make_case(), relationship="owner")
        claim.is_married = True
        claim.save()
        self.assertTrue(claim.documents.filter(doc_type="regime", status="missing").exists())

    def test_unticking_married_removes_the_empty_marriage_papers(self):
        claim = add_claim(make_case(), relationship="owner", is_married=True)
        claim.is_married = False
        claim.save()
        self.assertEqual(set(claim.documents.values_list("doc_type", flat=True)), {"id", "title"})

    def test_unticking_married_keeps_papers_already_received(self):
        claim = add_claim(make_case(), relationship="owner", is_married=True)
        claim.documents.filter(doc_type="civil_status").update(status="received", received_on=days_ago(2))
        claim.is_married = False
        claim.save()
        self.assertEqual(set(claim.documents.values_list("doc_type", flat=True)), {"id", "title", "civil_status"})

    def test_a_spouse_keeps_the_marriage_papers_when_unticked(self):
        claim = add_claim(make_case(), relationship="spouse", is_married=True)
        claim.is_married = False
        claim.save()
        self.assertEqual(set(claim.documents.values_list("doc_type", flat=True)), {"id", "civil_status", "regime"})


class PaymentDestinationTests(TestCase):
    """Art. 38: where the money goes."""

    def setUp(self):
        self.case = make_case(approved_on=days_ago(10), stage="verification")

    def test_own_account(self):
        claim = add_claim(self.case, status="verified", bank="BK 1")
        self.assertEqual(claim.payment_destination(), Payment.Destination.OWN_ACCOUNT)

    def test_no_account_waits_then_goes_to_treasury_after_30_days(self):
        claim = add_claim(self.case, status="verified")
        self.assertIsNone(claim.payment_destination())
        self.case.accounts_requested_on = days_ago(10)
        self.case.save()
        claim.refresh_from_db()
        self.assertIsNone(claim.payment_destination())
        self.case.accounts_requested_on = days_ago(31)
        self.case.save()
        claim.refresh_from_db()
        self.assertEqual(claim.payment_destination(), Payment.Destination.TREASURY_NO_ACCOUNT)

    def test_case_wide_destinations_win(self):
        claim = add_claim(self.case, status="verified", bank="BK 1")
        for field, value, expected in [
            ("joint_account", "BK JOINT", Payment.Destination.JOINT_ACCOUNT),
            ("abandoned", True, Payment.Destination.BLOCKED_ACCOUNT),
            ("mortgage_bank", "BK Rwanda", Payment.Destination.MORTGAGE_BANK),
            ("co_owner_dispute", True, Payment.Destination.TREASURY_DISPUTE),
        ]:
            setattr(self.case, field, value)
            self.case.save()
            claim.refresh_from_db()
            self.assertEqual(claim.payment_destination(), expected, field)


class HoldReasonTests(TestCase):
    def setUp(self):
        self.case = make_case(approved_on=TODAY(), stage="verification")

    def test_no_claimants(self):
        self.assertEqual(self.case.hold_reasons(), ["No claimants registered yet"])

    def test_example_from_report(self):
        for i in range(3):
            receive_all(add_claim(self.case, nid=f"11980800000001{i}0"))
        last = add_claim(self.case, nid="1198080000000200", status="verified", share=100, bank="BK 1")
        receive_all(last)
        last.documents.filter(doc_type="title").update(status="missing", received_on=None)
        self.assertEqual(self.case.hold_summary(), "On hold: 3 claims not verified, 1 document missing")

    def test_missing_account_holds_only_until_treasury_route_applies(self):
        receive_all(add_claim(self.case, status="verified", share=100))
        self.assertIn("record the date they were asked", self.case.hold_summary())
        self.case.accounts_requested_on = days_ago(31)
        self.assertEqual(self.case.hold_reasons(), [])

    def test_shares_not_100_hold_unless_co_owners_in_dispute(self):
        receive_all(add_claim(self.case, nid="1198080000000301", status="verified", share=60, bank="A"))
        receive_all(add_claim(self.case, nid="1198080000000302", status="verified", share=30, bank="B"))
        self.assertIn("add up to 90%", self.case.hold_summary())
        self.case.co_owner_dispute = True
        self.assertEqual(self.case.hold_reasons(), [])

    def test_rejected_claims_are_ignored(self):
        receive_all(add_claim(self.case, nid="1198080000000401", status="verified", share=100, bank="BK"))
        add_claim(self.case, nid="1198080000000402", status="rejected")
        self.assertEqual(self.case.hold_reasons(), [])

    def test_paid_requires_payments(self):
        receive_all(add_claim(self.case, status="verified", share=100, bank="BK"))
        self.assertIsNone(self.case.stage_change_error(Case.Stage.READY))
        self.assertIn("not received their full assessed amount", self.case.stage_change_error(Case.Stage.PAID))

    def test_stage_needs_approval_date(self):
        self.case.approved_on = None
        self.assertIn("approval date", self.case.stage_change_error(Case.Stage.VERIFICATION))
