# LandTrack: Land Dispute and Compensation Tracker

A Django web application for Rwanda that combines **land registration** (LandTrack v1) with
**compensation case tracking**. When land is taken for a public project, it shows who claims each
parcel, which papers are missing, why payment is on hold, and how many of the 120 legal days are left.

ITE3162 Interactive Web Design group project.

## Features

**Public pages (no login)**
- **Home:** live statistics loaded with AJAX from `/api/stats/`.
- **Register land:** send a registration request and receive a reference number.
- **Track application:** see whether a request is submitted, approved or rejected.
- **Track compensation:** see a case's stage, the 120-day clock, why payment is on hold, and its
  timeline. No claimant names or IDs are shown; a claimant who enters their own national ID sees only
  their own claim and papers.

**Staff pages (login required)**
- **Dashboard:** counts, plus open cases with the most urgent first (overdue, then fewest days left),
  filterable by district.
- **Cases:** open a case for a parcel. Its registered owners become the first claimants. Then add
  other claimants (spouse, children, heirs), verify or reject claims, tick off each claimant's papers,
  record bank details and shares, change the stage, and record payments.
- **Applications:** approve (giving the parcel its official UPI) or reject. The officer is saved as
  "processed by".
- **Parcels, Owners, Locations, Projects:** add, list and delete. Records still in use cannot be deleted.

**Rules built in**
- The deadline is 120 days after the district approves the valuation. Once overdue and unpaid, the
  page shows an estimated 5% late penalty.
- A case cannot be marked "Ready for payment" while any claim is unverified, any paper is missing, a
  verified claimant has no bank details, or the verified shares don't add up to 100%.
- A case cannot be marked "Paid" until every verified claimant has a payment recorded.
- Every action is written to the case timeline.

## Data model

| Relationship | Where |
|---|---|
| Many-to-Many | Parcel ↔ Owner, through `Ownership` (with share %) |
| One-to-Many | Location → Parcels, Project → Cases, Case → Claims, Claim → Documents, Case → Events |
| One-to-One | Claim ↔ Payment |

Apps: `registry` (Location, Owner, Parcel, Ownership, Application) and `cases` (Project, Case,
Claim, ClaimDocument, Payment, CaseEvent).

## Run it

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo         # fictional demo data + a staff account
python manage.py runserver
```

Open http://127.0.0.1:8000/. Try the case references `CMP-2026-00001` to `CMP-2026-00006`.

- **Staff login (development only):** `officer` / `LandTrack2026!`
- **Django admin:** create a superuser with `python manage.py createsuperuser`, then go to `/admin/`.

`seed_demo` **deletes all LandTrack data** before loading the demo set. Dates are relative to today, so
the demo always shows overdue, close-to-deadline, ready and paid cases. All names and IDs are invented.

Bootstrap and the font load from a CDN, so pages are unstyled without internet access.

## Tests

```bash
python manage.py test
```

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | a development key | Set a real secret outside development |
| `DJANGO_DEBUG` | `1` | Set to `0` in production |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated host names |
