from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from cases.models import Case, CaseEvent, Claim

from .helpers import make_case, make_parcel, make_staff

STAFF_URLS = [
    ("cases:dashboard", []), ("cases:case_list", []), ("cases:case_open", []),
    ("cases:project_list", []), ("cases:project_add", []),
    ("registry:application_list", []), ("registry:owner_list", []), ("registry:owner_add", []),
    ("registry:location_list", []), ("registry:parcel_list", []), ("registry:parcel_add", []),
]


class AccessTests(TestCase):
    def test_anonymous_users_are_sent_to_login(self):
        for name, args in STAFF_URLS:
            response = self.client.get(reverse(name, args=args))
            self.assertEqual(response.status_code, 302, name)
            self.assertTrue(response.url.startswith(reverse("login")), name)

    def test_non_staff_users_are_refused(self):
        User.objects.create_user("citizen", password="pw-12345!")
        self.client.login(username="citizen", password="pw-12345!")
        response = self.client.get(reverse("cases:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_staff_can_open_every_page(self):
        make_staff()
        self.client.login(username="officer", password="pw-12345!")
        for name, args in STAFF_URLS:
            self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200, name)


class PublicCaseTrackerPrivacyTests(TestCase):
    def setUp(self):
        self.case = make_case(approved_on=timezone.localdate() - timedelta(days=10), stage="approved")
        self.mine = Claim.objects.create(case=self.case, full_name="Visible Claimant",
                                         national_id="1198080000000555", relationship="child")
        Claim.objects.create(case=self.case, full_name="Secret Relative",
                             national_id="1198080000000666", relationship="sibling")

    def get(self, **params):
        return self.client.get(reverse("cases:track_case"), {"reference": self.case.reference, **params})

    def test_no_names_or_ids_without_matching_national_id(self):
        page = self.get().content.decode()
        self.assertIn(self.case.reference, page)
        self.assertIn("110", page)  # days left
        for secret in ("Visible Claimant", "Secret Relative", "1198080000000555", "1198080000000666"):
            self.assertNotIn(secret, page)

    def test_matching_national_id_shows_only_own_claim(self):
        page = self.get(national_id="1198080000000555").content.decode()
        self.assertIn("Your claim", page)
        self.assertIn("Succession document", page)
        self.assertNotIn("Secret Relative", page)
        self.assertNotIn("1198080000000666", page)

    def test_non_matching_id_gets_generic_message(self):
        page = self.get(national_id="1198080000000999").content.decode()
        self.assertIn("No claim on this case matches", page)

    def test_unknown_reference(self):
        page = self.client.get(reverse("cases:track_case"), {"reference": "CMP-1999-99999"}).content.decode()
        self.assertIn("No case has that reference", page)


class DashboardTests(TestCase):
    def test_retracted_cases_leave_the_dashboard(self):
        make_staff()
        self.client.login(username="officer", password="pw-12345!")
        open_case = make_case(stage="verification")
        retracted = make_case(stage="retracted", parcel=make_parcel(upi="1/01/01/01/201"))
        response = self.client.get(reverse("cases:dashboard"))
        self.assertContains(response, open_case.reference)
        self.assertNotContains(response, retracted.reference)


class StaffCaseWorkflowTests(TestCase):
    def setUp(self):
        self.user = make_staff()
        self.client.login(username="officer", password="pw-12345!")

    def test_opening_a_case_adds_registered_owners_as_claimants(self):
        parcel = make_parcel(upi="1/01/01/01/200",
                             owners=(("A", "1198080000000001", 70), ("B", "1198080000000002", 30)))
        project = make_case().project
        response = self.client.post(reverse("cases:case_open"), {
            "project": project.pk, "parcel": parcel.pk, "valuation_amount": "5000000",
            "approved_on": timezone.localdate().isoformat(),
        })
        case = Case.objects.get(parcel=parcel)
        self.assertRedirects(response, reverse("cases:case_detail", args=[case.reference]))
        self.assertEqual(case.stage, "approved")
        self.assertEqual(sorted(case.claims.values_list("share_percent", flat=True)), [30, 70])
        self.assertTrue(CaseEvent.objects.filter(case=case, action__startswith="Valuation approved").exists())

    def test_ready_stage_is_refused_while_on_hold(self):
        case = make_case(approved_on=timezone.localdate(), stage="verification")
        Claim.objects.create(case=case, full_name="X", national_id="1198080000000777", relationship="owner")
        response = self.client.post(reverse("cases:case_stage", args=[case.reference]), {"stage": "ready"}, follow=True)
        case.refresh_from_db()
        self.assertEqual(case.stage, "verification")
        self.assertContains(response, "Cannot mark ready")

    def test_verify_claim_and_receive_document_are_logged(self):
        case = make_case(approved_on=timezone.localdate(), stage="verification")
        claim = Claim.objects.create(case=case, full_name="X", national_id="1198080000000777", relationship="owner")
        self.client.post(reverse("cases:claim_status", args=[claim.pk]), {"status": "verified"})
        doc = claim.documents.first()
        self.client.post(reverse("cases:document_update", args=[doc.pk]),
                         {"received_on": timezone.localdate().isoformat()})
        claim.refresh_from_db()
        doc.refresh_from_db()
        self.assertEqual(claim.status, "verified")
        self.assertEqual(doc.status, "received")
        actions = list(case.events.values_list("action", flat=True))
        self.assertIn("A claim was marked verified", actions)
        self.assertTrue(any(a.startswith("Document received") for a in actions))

    def test_document_received_date_cannot_be_in_future(self):
        case = make_case()
        claim = Claim.objects.create(case=case, full_name="X", national_id="1198080000000777", relationship="owner")
        doc = claim.documents.first()
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        self.client.post(reverse("cases:document_update", args=[doc.pk]), {"received_on": tomorrow})
        doc.refresh_from_db()
        self.assertEqual(doc.status, "missing")

    def test_payment_only_when_ready(self):
        case = make_case(approved_on=timezone.localdate(), stage="verification", valuation_amount=1000)
        claim = Claim.objects.create(case=case, full_name="X", national_id="1198080000000777",
                                     relationship="owner", status="verified", share_percent=100, bank_account="BK")
        response = self.client.get(reverse("cases:payment_add", args=[claim.pk]))
        self.assertEqual(response.status_code, 302)
        case.stage = "ready"
        case.save()
        response = self.client.post(reverse("cases:payment_add", args=[claim.pk]),
                                    {"amount": "1000", "paid_on": timezone.localdate().isoformat(), "reference": "T1"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(claim.paid_total, 1000)


class LawRulesViewTests(TestCase):
    """Law N° 32/2015, Articles 36-38, through the staff pages."""

    def setUp(self):
        make_staff()
        self.client.login(username="officer", password="pw-12345!")

    def test_extension_cannot_exceed_one_year(self):
        case = make_case(approved_on=timezone.localdate() - timedelta(days=125), stage="verification")
        too_late = case.deadline + timedelta(days=366)
        response = self.client.post(reverse("cases:case_extension", args=[case.reference]), {
            "extension_agreed_on": timezone.localdate().isoformat(),
            "extension_until": too_late.isoformat(),
        }, follow=True)
        self.assertContains(response, "one year after the 120 days end")
        case.refresh_from_db()
        self.assertIsNone(case.extension_until)

    def test_valid_extension_is_saved_and_logged(self):
        case = make_case(approved_on=timezone.localdate() - timedelta(days=125), stage="verification")
        self.client.post(reverse("cases:case_extension", args=[case.reference]), {
            "extension_agreed_on": timezone.localdate().isoformat(),
            "extension_until": (case.deadline + timedelta(days=90)).isoformat(),
            "extension_penalty_paid_on": timezone.localdate().isoformat(),
        })
        case.refresh_from_db()
        self.assertTrue(case.extension_in_force)
        self.assertTrue(case.events.filter(action="Extension agreed (Art. 37)").exists())

    def test_lapsed_case_cannot_be_paid(self):
        case = make_case(approved_on=timezone.localdate() - timedelta(days=130), stage="ready")
        claim = Claim.objects.create(case=case, full_name="X", national_id="1198080000000777",
                                     relationship="other", status="verified", share_percent=100,
                                     bank_account="BK")
        response = self.client.get(reverse("cases:payment_add", args=[claim.pk]), follow=True)
        self.assertContains(response, "lapsed (Art. 36)")
        self.assertFalse(Claim.objects.get(pk=claim.pk).payments.exists())

    def test_payment_records_the_art_38_destination(self):
        case = make_case(approved_on=timezone.localdate(), stage="ready", valuation_amount=1000,
                         co_owner_dispute=True)
        claim = Claim.objects.create(case=case, full_name="X", national_id="1198080000000777",
                                     relationship="other", status="verified")
        self.client.post(reverse("cases:payment_add", args=[claim.pk]), {
            "amount": "1050", "paid_on": timezone.localdate().isoformat(), "reference": "TRZ-1"})
        claim.refresh_from_db()
        self.assertEqual(claim.payments.get().destination, "treasury_dispute")

    def test_retracting_a_case_sets_the_date(self):
        case = make_case(approved_on=timezone.localdate(), stage="verification")
        self.client.post(reverse("cases:case_stage", args=[case.reference]), {"stage": "retracted"})
        case.refresh_from_db()
        self.assertEqual((case.stage, case.retracted_on), ("retracted", timezone.localdate()))
