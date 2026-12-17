# LandTrack: Land Registration and Compensation Tracker for Rwanda

ITE3162 Interactive Web Design group project. Django web application.

## The problem

> **When the government takes land for a road, school, power line or water project, Rwandan law
> says the owners must be paid within 120 days. Thousands of families wait far longer, and nobody
> can easily answer three questions: who exactly must be paid, what is still missing, and how many
> days are left.**

| | |
|---|---|
| **42,401** | expropriation files still unpaid, worth over **Rwf 15.8 billion** (Office of the Ombudsman, Oct 2024) |
| **60%** | of citizens say they lack information about expropriation (Transparency International Rwanda, May 2024) |
| **~49%** | of Rwanda's 11.9 million registered parcels are jointly owned by spouses, heirs or partners (National Land Authority, 2025) |
| **1,000+** | people may need to be traced and paid to clear just 2 hectares for one road or school (KT Press, May 2026) |

**Why payments get stuck:**
- **Many people claim one small parcel.** A widow, the children, other heirs and a buyer all say they
  are owed money. Until every one is identified and verified, nobody is paid.
- **Papers get lost.** Families hand in marriage certificates and succession papers, get no receipt,
  and months later are told the papers never arrived.
- **Families are left in the dark.** They cannot see how their amount was calculated, why the case is
  waiting, or whether the 120 days have passed. Some sign "paid in full" after receiving only part.
- **The legal deadline slips by unnoticed.** After 120 days the expropriation is void unless both sides
  agree to continue and an extra 5% is paid (Law N° 32/2015, Art. 36–37). Nobody gets a warning.

**The gap.** Every other stage of a parcel's life in Rwanda has a digital system: LAIS for the land
registry, Irembo for applications, Kubaka for building permits, LDMS for boundary disputes. The
compensation stage, from valuation to the money reaching each family member, has **no public evidence
of a shared system**. Each project follows its files on paper. LAIS only records the result,
"Transfer by expropriation", after payment is confirmed.

## The solution

LandTrack gives each compensation case one file that officers update and families can check online:

- **Who must be paid:** the parcel's registered owners become claimants automatically. Officers add
  spouses, children, heirs and buyers, each with a share, and verify or reject them (with a reason).
- **What is missing:** each claimant gets a paper checklist based on their relationship (Art. 26).
  Scans are stored privately, and a printable receipt with a SHA-256 fingerprint proves what was handed in.
- **Why payment is on hold:** the case explains itself, for example *"1 claim not verified; 4 documents
  missing; shares add up to 50%, not 100%"*. It cannot be marked ready for payment until the list is empty.
- **How many days are left:** a 120-day clock with a ruler, an automatic *Lapsed* state, and Art. 37 extensions.
- **Where the money goes:** own account, joint account, mortgage bank, blocked account, or the public
  treasury when there is a dispute or no bank account (Art. 38), so a case never waits forever.
- **What was paid:** itemised valuation, instalment payments, balances, and a printable payment statement.

It also includes **first land registration**: citizens attach the papers Irembo lists, and an officer
must tick three checks (identity, papers, no conflict) before approval is possible.

![Public case tracker](docs/report/img/track.png)

## Try it in 2 minutes

```bash
git clone https://github.com/Ndikubwimana-Didier-Gilbert/Land-Track.git
cd Land-Track
python3 -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```
**We even hosted our django app on pythonanywhere Plaform** https://ndgilbert.pythonanywhere.com/ 

**Run it locally =>** Open http://127.0.0.1:8000/ and click **Staff sign in** (top right):

| Username | Password |
|---|---|
| `admin` | `LandTrack@2026` |

This default staff account is created by `migrate` (migration `registry/0004_default_admin_account`)
so the project can be tested at once. It also opens Django's admin at `/admin/`. It exists only
because this is a student project: delete it or change its password before any real use.

The database starts empty apart from Rwanda's 416 sectors. A quick walk-through: add a **Project**,
an **Owner** and a **Parcel**, open a **Case** for that parcel with an approval date, then search for
the case reference on **Track compensation**.

## How to use it

**Families (no login)**
1. Open **Track compensation** and type the case reference from your district letter (e.g. `CMP-2026-00001`).
2. See the stage, the days left and what is holding payment.
3. Add your national ID to see only your own claim: your papers, share, payments and balance.
4. To register land with no title yet, use **Register land**, then **Track application** with the reference you get.

**Land officers (Staff sign in)**
1. **Dashboard:** open cases, lapsed and most urgent first.
2. **Projects → Cases → Open a case:** choose the parcel; its owners become claimants.
3. Enter the valuation lines and approval dates (this starts the 120-day clock).
4. Add claimants, tick papers as they arrive, attach scans, verify claims.
5. When the yellow **On hold** box is empty, move the case to *Ready for payment*.
6. Record payments and print the payment statement for signature.
7. **Applications:** open the papers, tick the three checks, approve or reject with a reason.

The home page shows the same guide, plus the owners' rights and the papers each kind of claimant must bring.

## Where to find more

| Document | What is in it |
|---|---|
| [Project report (PDF)](docs/report/LandTrack_Project_Report_v2.pdf) | Full problem description, existing systems compared, user guide with screenshots, law rules, data model, tests, limits, references |
| [Report source (HTML)](docs/report/LandTrack_Project_Report_v2.html) | The same report, editable |
| [Screenshots](docs/report/img/) | Home page, tracker, dashboard, case page, payment statement, registration |
| Code comments | Every model, view and form file explains what each part does and why |

## Rules from Law N° 32/2015 that the app enforces

| Article | Rule |
|---|---|
| Art. 26 | Married claimants and spouses bring a civil status certificate and proof of matrimonial regime |
| Art. 27–28 | Fair compensation = value of land and assets + 5% disturbance allowance |
| Art. 31, 33 | Valuation report approval date; 7 days to object |
| Art. 35 | Owners are paid before relocation; the case warns if works started first |
| Art. 36 | Payment within 120 days of approval, or the case is shown as lapsed and payments are blocked |
| Art. 37 | Agreed extension only after 5% is paid, at most one year; retraction owes 5% or 10% |
| Art. 38 | Payment destination for disputes, missing accounts, mortgages and abandoned property |

Articles are from the English text in the Official Gazette n° 35 of 31/08/2015. Reading Art. 36 and 37
together is our interpretation; the Kinyarwanda text was not checked.

## Data model

| Relationship | Where |
|---|---|
| One-to-One | Case ↔ ValuationReport |
| One-to-Many | Location → Parcels, Project → Cases, Case → Claims, Claim → Documents, Claim → Payments, ValuationReport → Items, Case → Events, Application → Papers |
| Many-to-Many | Parcel ↔ Owner, through `Ownership` (with share %) |

Apps: `registry` (locations, owners, parcels, registration requests) and `cases` (projects,
compensation cases, claimants, papers, valuation, payments, timeline).

**Technologies:** Django 5.2, Python 3.12, SQLite, HTML templates with Bootstrap 5.3, JavaScript
`fetch()` (AJAX) for the home page statistics from `/api/stats/`.

## Run it

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate           # creates the database, Rwanda's 416 sectors and the admin account
python manage.py runserver
```

Sign in with `admin` / `LandTrack@2026` (see above), or create your own account with
`python manage.py createsuperuser`. To add another officer, create their user in `/admin/` and tick
**Staff status**.

- The database starts empty apart from the 30 districts and 416 sectors (2022 census divisions).
  Everything else is entered through the app.
- `db.sqlite3` and uploaded scans (`private_media/`) are not in git, because they hold personal data.
- Bootstrap and the font load from a CDN, so pages are unstyled without internet access.

## Tests

```bash
python manage.py test      # 108 tests
```

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | a development key | Set a real secret outside development |
| `DJANGO_DEBUG` | `1` | Set to `0` in production |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated host names |
