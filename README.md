# LandTrack: Land Dispute and Compensation Tracker

A Django web application for Rwanda that combines **land registration** (LandTrack v1) with
**compensation case tracking**. When land is taken for a public project, it shows who claims each
parcel, which papers are missing, why payment is on hold, and how many of the 120 legal days are left.

ITE3162 Interactive Web Design group project.

## Features

**Public pages (no login)**
- **Home:** written for families. A case lookup, the 120 days of the law drawn as a ruler, live
  statistics loaded with AJAX from `/api/stats/` (open cases, on hold, past the limit, money paid),
  the owner's rights under Law 32/2015, the papers each kind of claimant must bring (generated from
  the same rule as the claimant checklist), and what to do when a payment is stuck.
- **Register land:** first registration of a parcel that was mapped (has a UPI) but has no title.
  The applicant gives the UPI and attaches the papers Irembo lists for first land registration: the
  parcel number confirmation sheet and the land ownership information document from the cell land
  committee, plus a civil status certificate and a notarized spouse agreement if married. Files are
  checked (type and size), fingerprinted and stored privately. The applicant receives a reference.
- **Track application:** see whether a request is submitted, approved or rejected, which papers were
  received or are missing, and which officer checks are done. No personal data is shown.
- **Track compensation:** see a case's stage, the 120-day clock, why payment is on hold, and its
  timeline. No claimant names or IDs are shown; a claimant who enters their own national ID sees only
  their own claim and papers.

**Staff pages (login required)**
- **Dashboard:** counts, plus open cases with the most urgent first (overdue, then fewest days left),
  filterable by district.
- **Cases:** open a case for a parcel. Its registered owners become the first claimants. Then add
  other claimants (spouse, children, heirs), verify or reject claims (a rejection needs a reason, which
  the claimant sees on the tracker), tick off each claimant's papers,
  record bank details and shares, change the stage, and record payments.
- **Scanned documents:** attach a PDF, JPG or PNG (up to 5 MB) to each claimant's paper so it
  can't be lost. Scans are stored privately in `private_media/` (not in git), and only signed-in
  staff can open them. Citizens see that a copy is kept, but can't download it.
- **Itemised valuation:** list what is on the land (land, buildings, crops, trees, other) with the
  valuer's name, IRPV number and reference-price edition. The case total is the sum of the lines, and
  it is locked once payments start.
- **Balances and payment statements:** a claimant can be paid in instalments. Each claimant shows
  assessed, paid and balance owed, and overpayment is refused. A printable statement lists the
  valuation, every payment and the balance, and warns "Not paid in full" so nobody signs for money
  they did not get. Claimants see the same balance on the public tracker.
- **Papers receipt:** a printable receipt of the papers each claimant handed in, with the date, the
  officer who received them, and the scan's SHA-256 fingerprint. If a stored scan is later replaced
  or altered, the receipt shows "file changed".
- **Applications:** the officer opens each paper, adds papers brought to the office, and ticks three
  checks (identity against the original ID, papers match the applicant and the UPI, nobody else or
  the State claims the parcel); who ticked them and when is saved. "Approve" stays blocked until every
  paper is attached and every check is done. Warnings flag a duplicate application, a UPI given twice
  or already registered, and an applicant who already owns land in that sector. Rejecting needs a
  reason. The officer is saved as "processed by".
- **Parcels, Owners, Locations, Projects:** add, list and delete. Records still in use cannot be deleted.

**Rules from Law N° 32/2015 on expropriation in the public interest** (articles from the Official
Gazette n° 35 of 31/08/2015, English text)
- **Fair compensation** = value of land and assets + 5% disturbance allowance (Art. 28).
- **120-day clock** from approval by the District/City of Kigali Council or the Ministry (Art. 36).
  The expropriator's approval of the valuation report (Art. 31) is stored separately.
- **Lapse:** unpaid after 120 days with no extension in force, the expropriation is shown as *null and
  void unless otherwise agreed* (Art. 36). Payments and "Ready for payment" are then blocked.
- **Extension (Art. 37):** staff record an agreed extension. It only starts once the 5% of fair
  compensation is paid, and it cannot go past one year after the 120 days. Retraction owes 5%, or 10%
  if it comes after an extension.
- **Where the money goes (Art. 38):** each verified claimant is paid to their own account, or to a
  case-wide destination: the co-owners' joint account, the mortgage bank's account, a blocked account
  for abandoned property, or the public treasury (co-owners in dispute, or no account given within 30
  days). A dispute or a missing account no longer blocks a case forever.
- **After payment:** owners have 120 days to relocate (Art. 36). The case warns if works started
  before full payment (Art. 35).
- **Papers (Art. 26):** married claimants and spouses must provide a civil status certificate and
  proof of their matrimonial regime. Owners need the title, heirs a succession document, and "Other"
  claimants (for example a buyer whose transfer was never registered) a proof of right such as a sale
  contract or a local leader's attestation. The checklist follows the claimant: ticking "Married" adds the
  marriage papers, and unticking it removes them again unless they were already received or scanned.
- "Ready for payment" is refused while claims are unverified or papers are missing. "Paid" requires
  every verified claimant to have received their full assessed amount.
- Every action is written to the case timeline.

The authoritative Kinyarwanda text of the law was not checked. Reading Art. 36 and 37 together
(lapse, unless the parties agree to continue after paying 5%) is our interpretation.

## Data model

| Relationship | Where |
|---|---|
| Many-to-Many | Parcel ↔ Owner, through `Ownership` (with share %) |
| One-to-Many | Location → Parcels, Project → Cases, Case → Claims, Claim → Documents, Claim → Payments, ValuationReport → Items, Case → Events |
| One-to-One | Case ↔ ValuationReport |

Apps: `registry` (Location, Owner, Parcel, Ownership, Application) and `cases` (Project, Case,
Claim, ClaimDocument, ValuationReport, ValuationItem, Payment, CaseEvent).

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
