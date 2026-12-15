"""Fill the database with fictional demo data.

    python manage.py seed_demo

All names, IDs and bank accounts are invented. Dates are relative to today, so the
120-day clocks always show a mix of safe, close-to-deadline and overdue cases.
"""
from datetime import datetime, time, timedelta

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import connection, transaction
from django.utils import timezone

from cases.models import Case, CaseEvent, Claim, ClaimDocument, Payment, Project
from registry.models import Application, Location, Owner, Ownership, Parcel

DEMO_USER, DEMO_PASSWORD = "officer", "LandTrack2026!"

LOCATIONS = [
    ("Gasabo", "Kimironko"), ("Gasabo", "Bumbogo"), ("Kicukiro", "Masaka"),
    ("Bugesera", "Nyamata"), ("Bugesera", "Rilima"), ("Musanze", "Muhoza"),
    ("Nyagatare", "Karangazi"), ("Kayonza", "Mukarange"),
]

OWNERS = [
    "Uwimana Claudine", "Habimana Jean Bosco", "Mukamana Vestine", "Niyonzima Eric",
    "Ingabire Diane", "Nshimiyimana Patrick", "Uwase Aline", "Bizimana Emmanuel",
    "Mutoni Sandrine", "Hakizimana Theogene", "Nyirahabimana Josephine", "Twagirayezu Felix",
    "Umutoni Grace", "Ndayisaba Olivier", "Kayitesi Solange",
]


def fake_id(n, year=1975):
    """16-digit fictional ID: 1 + birth year + 8 + serial number."""
    return f"1{year + n % 30}8{n:010d}"


def at(days_ago, hour=10):
    day = timezone.localdate() - timedelta(days=days_ago)
    return timezone.make_aware(datetime.combine(day, time(hour, 0)))


class Command(BaseCommand):
    help = "Delete all LandTrack data and load fictional demo data."

    @transaction.atomic
    def handle(self, *args, **options):
        models = (CaseEvent, Payment, ClaimDocument, Claim, Case, Project,
                  Application, Ownership, Parcel, Owner, Location)
        for model in models:
            model.objects.all().delete()
        # Restart numbering so references are always CMP-...-00001 to 00006.
        if connection.vendor == "sqlite":
            tables = ", ".join(f"'{m._meta.db_table}'" for m in models)
            with connection.cursor() as cursor:
                cursor.execute(f"DELETE FROM sqlite_sequence WHERE name IN ({tables})")

        officer, created = User.objects.get_or_create(username=DEMO_USER)
        officer.is_staff = True
        officer.first_name = "Demo officer"
        officer.set_password(DEMO_PASSWORD)
        officer.save()

        locations = [Location.objects.create(district=d, sector=s) for d, s in LOCATIONS]
        owners = [Owner.objects.create(full_name=name, national_id=fake_id(i),
                                       phone=f"0788{i:06d}")
                  for i, name in enumerate(OWNERS, start=1)]

        # 20 parcels; every third one is jointly owned.
        parcels = []
        for i in range(20):
            loc = locations[i % len(locations)]
            parcel = Parcel.objects.create(
                upi=f"{1 + i % 5}/0{1 + i % 3}/0{2 + i % 4}/0{1 + i % 6}/{1000 + i * 37}",
                location=loc, size_sqm=300 + (i * 173) % 2200,
                land_use=["residential", "agricultural", "agricultural", "commercial"][i % 4],
            )
            if i % 3 == 0:
                Ownership.objects.create(parcel=parcel, owner=owners[i % 15], share_percent=50)
                Ownership.objects.create(parcel=parcel, owner=owners[(i + 7) % 15], share_percent=50)
            else:
                Ownership.objects.create(parcel=parcel, owner=owners[i % 15], share_percent=100)
            parcels.append(parcel)

        # Applications in each status.
        for i, status in enumerate(["submitted", "submitted", "submitted", "approved",
                                    "approved", "rejected", "approved", "submitted"]):
            app = Application.objects.create(
                full_name=OWNERS[(i * 4) % 15], national_id=fake_id(100 + i),
                phone=f"07220{i:05d}", location=locations[i % len(locations)],
                size_sqm=450 + i * 90, land_use="residential" if i % 2 else "agricultural",
                status=status,
            )
            if status != "submitted":
                app.processed_by = officer
                app.processed_at = at(20 - i)
                if status == "approved":
                    app.parcel = parcels[i]
                else:
                    app.rejection_reason = "The sector land office found the boundary overlaps a registered parcel."
                app.save()

        road = Project.objects.create(name="Nyamata-Rilima road upgrade", project_owner="RTDA",
                                      district="Bugesera", purpose="road")
        school = Project.objects.create(name="Kimironko secondary school extension",
                                        project_owner="City of Kigali", district="Gasabo",
                                        purpose="school")
        power = Project.objects.create(name="Karangazi power line", project_owner="REG",
                                       district="Nyagatare", purpose="energy")

        def bugesera(n):
            return [p for p in parcels if p.location.district == "Bugesera"][n]

        def gasabo(n):
            return [p for p in parcels if p.location.district == "Gasabo"][n]

        def nyagatare(n):
            return [p for p in parcels if p.location.district == "Nyagatare"][n]

        def make_case(project, parcel, amount, approved_days_ago, opened_days_ago):
            case = Case.objects.create(project=project, parcel=parcel, valuation_amount=amount,
                                       approved_on=(timezone.localdate()
                                                    - timedelta(days=approved_days_ago))
                                       if approved_days_ago is not None else None)
            event(case, "Case opened", opened_days_ago)
            if approved_days_ago is not None:
                case.stage = Case.Stage.APPROVED
                event(case, "Valuation approved: 120-day clock started", approved_days_ago)
            case.save()
            return case

        def event(case, action, days_ago, note=""):
            CaseEvent.objects.create(case=case, action=action, note=note,
                                     done_by=officer, created_at=at(days_ago))

        def claim(case, name, nid, relationship, status="pending", share=None, bank="",
                  docs_received=None, received_days_ago=5):
            c = Claim.objects.create(case=case, full_name=name, national_id=nid,
                                     relationship=relationship, status=status,
                                     share_percent=share, bank_account=bank)
            for doc in c.documents.all():
                if docs_received is None or doc.doc_type in docs_received:
                    doc.status = ClaimDocument.Status.RECEIVED
                    doc.received_on = timezone.localdate() - timedelta(days=received_days_ago)
                    doc.save()
            event(case, f"Claimant added ({c.get_relationship_display()})", received_days_ago + 2)
            if status != "pending":
                event(case, f"A claim was marked {c.get_status_display().lower()}",
                      received_days_ago, note=name)
            return c

        # 1. Overdue and on hold: a family dispute over shares.
        c1 = make_case(road, bugesera(0), 18_400_000, 150, 170)
        o = c1.parcel.ownerships.first().owner
        claim(c1, o.full_name, o.national_id, "owner", "verified", 40, "BK 0040-1123-88", received_days_ago=120)
        claim(c1, "Mukeshimana Odette", fake_id(201), "spouse", "pending", docs_received=["id"], received_days_ago=110)
        claim(c1, "Iradukunda Samuel", fake_id(202), "child", "pending", docs_received=["id", "bank"], received_days_ago=95)
        claim(c1, "Iradukunda Alice", fake_id(203), "child", "pending", docs_received=[], received_days_ago=60)
        c1.stage = Case.Stage.VERIFICATION
        c1.save()
        event(c1, "Stage changed to Verifying claimants", 115)

        # 2. Close to the deadline: one paper still missing.
        c2 = make_case(road, bugesera(1), 9_750_000, 98, 110)
        for own in c2.parcel.ownerships.select_related("owner"):
            claim(c2, own.owner.full_name, own.owner.national_id, "owner", "verified",
                  own.share_percent, f"EQ 77{own.owner.pk:04d}",
                  docs_received=["id", "bank"], received_days_ago=40)
        c2.stage = Case.Stage.VERIFICATION
        c2.save()
        event(c2, "Stage changed to Verifying claimants", 80)

        # 3. Ready for payment: everything is in.
        c3 = make_case(school, gasabo(0), 24_000_000, 45, 60)
        for own in c3.parcel.ownerships.select_related("owner"):
            claim(c3, own.owner.full_name, own.owner.national_id, "owner", "verified",
                  own.share_percent, f"BK 0099-{own.owner.pk:04d}", received_days_ago=20)
        c3.stage = Case.Stage.READY
        c3.save()
        event(c3, "Stage changed to Ready for payment", 3)

        # 4. Paid within the limit.
        c4 = make_case(school, gasabo(1), 6_300_000, 200, 215)
        own = c4.parcel.ownerships.first()
        paid = claim(c4, own.owner.full_name, own.owner.national_id, "owner", "verified", 100,
                     "BPR 401-22-1180", received_days_ago=170)
        Payment.objects.create(claim=paid, amount=6_300_000,
                               paid_on=timezone.localdate() - timedelta(days=95),
                               reference="TRF-2026-55120")
        c4.stage = Case.Stage.PAID
        c4.save()
        event(c4, "Payment recorded", 95, note=f"{paid.full_name}: 6300000 RWF")
        event(c4, "Stage changed to Paid", 95)

        # 5. Valuation not yet approved: the clock has not started.
        c5 = make_case(power, nyagatare(0), None, None, 12)
        for own in c5.parcel.ownerships.select_related("owner"):
            claim(c5, own.owner.full_name, own.owner.national_id, "owner",
                  share=own.share_percent, docs_received=[], received_days_ago=10)

        # 6. Just approved: plenty of time left.
        c6 = make_case(power, nyagatare(1), 3_150_000, 9, 30)
        own = c6.parcel.ownerships.first()
        claim(c6, own.owner.full_name, own.owner.national_id, "owner", share=100,
              docs_received=["id"], received_days_ago=7)

        self.stdout.write(self.style.SUCCESS(
            f"Demo data loaded: {Parcel.objects.count()} parcels, {Owner.objects.count()} owners, "
            f"{Application.objects.count()} applications, {Case.objects.count()} cases."))
        self.stdout.write(f"Staff login (development only): {DEMO_USER} / {DEMO_PASSWORD}")
        self.stdout.write("Try the public tracker with: " + ", ".join(
            Case.objects.order_by("pk").values_list("reference", flat=True)))
