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
- **Scanned documents:** attach a PDF, JPG or PNG (up to 5 MB) to each claimant's paper so it
  can't be lost. Scans are stored privately in `private_media/` (not in git), and only signed-in
  staff can open them. Citizens see that a copy is kept, but can't download it.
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
python manage.py migrate           # creates the database and loads Rwanda's locations
python manage.py createsuperuser   # your staff/admin account
python manage.py runserver
```

Open http://127.0.0.1:8000/ and sign in with the account you created ("Staff sign in", top right).
The same account also opens Django's admin at `/admin/`. To give another officer access, create
their user in `/admin/` and tick **Staff status**.

### Data

- **Loaded automatically:** all 30 districts and 416 sectors of Rwanda (migration
  `registry/0002_load_rwanda_sectors`). The source is the National Institute of Statistics of
  Rwanda's 2022 census divisions via citypopulation.de, cross-checked with the open
  [`rwanda`](https://github.com/knowbee/rwanda) dataset.
- **Entered through the app:** owners, parcels, applications, projects, cases, claimants,
  documents and payments. The database starts empty, and nothing is invented.
- The database file `db.sqlite3` is not committed to git, because it holds personal data and
  password hashes.

A good order for a first walk-through:
1. **Projects**: add a project (for example a road).
2. **Owners**: add the owners.
3. **Parcels**: register a parcel, with its UPI and owner shares.
4. **Cases**: open a case for that parcel and give it an approval date to start the 120-day clock.
5. **Track compensation**: search for the case reference.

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
