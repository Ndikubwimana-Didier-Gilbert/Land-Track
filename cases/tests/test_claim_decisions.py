from django.test import TestCase
from django.urls import reverse

from cases.models import Claim, ClaimDocument

from .helpers import make_case, make_staff


class RejectionReasonTests(TestCase):
    def setUp(self):
        make_staff()
        self.client.login(username="officer", password="pw-12345!")
        self.case = make_case()
        self.claim = Claim.objects.create(case=self.case, full_name="Mutoni Grace",
                                          national_id="1199080000000555", relationship="spouse")

    def decide(self, status, reason=""):
        response = self.client.post(reverse("cases:claim_status", args=[self.claim.pk]),
                                    {"status": status, "reason": reason}, follow=True)
        self.claim.refresh_from_db()
        return response

    def test_reject_without_a_reason_is_refused(self):
        response = self.decide("rejected", "   ")
        self.assertEqual(self.claim.status, "pending")
        self.assertContains(response, "Give a reason for rejecting")

    def test_reason_is_saved_and_logged(self):
        self.decide("rejected", "No civil marriage to the owner.")
        self.assertEqual(self.claim.status, "rejected")
        self.assertEqual(self.claim.rejection_reason, "No civil marriage to the owner.")
        event = self.case.events.get(action="A claim was marked rejected")
        self.assertIn("No civil marriage to the owner.", event.note)

    def test_reason_is_cleared_when_the_claim_is_reviewed_again(self):
        self.decide("rejected", "No civil marriage to the owner.")
        self.decide("pending")
        self.assertEqual(self.claim.rejection_reason, "")

    def test_claimant_sees_the_reason_but_the_public_does_not(self):
        self.decide("rejected", "No civil marriage to the owner.")
        self.client.logout()
        url = reverse("cases:track_case")
        own = self.client.get(url, {"reference": self.case.reference, "national_id": "1199080000000555"})
        self.assertContains(own, "Your claim was rejected")
        self.assertContains(own, "No civil marriage to the owner.")
        public = self.client.get(url, {"reference": self.case.reference})
        self.assertNotContains(public, "No civil marriage")


class ProofOfRightTests(TestCase):
    def test_other_claimants_must_prove_their_right(self):
        claim = Claim.objects.create(case=make_case(), full_name="Kamanzi Eric",
                                     national_id="1198580000000666", relationship="other")
        self.assertEqual(set(claim.documents.values_list("doc_type", flat=True)),
                         {ClaimDocument.DocType.NATIONAL_ID, ClaimDocument.DocType.PROOF_OF_RIGHT})

    def test_family_claimants_do_not_need_it(self):
        claim = Claim.objects.create(case=make_case(), full_name="Uwase Aline",
                                     national_id="1198580000000777", relationship="child")
        self.assertFalse(claim.documents.filter(doc_type=ClaimDocument.DocType.PROOF_OF_RIGHT).exists())
