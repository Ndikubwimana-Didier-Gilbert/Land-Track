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
        self.assertEqual(claim.payment.amount, 1000)
