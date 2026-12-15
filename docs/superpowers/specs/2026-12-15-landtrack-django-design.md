# LandTrack v2 — Django Land Dispute & Compensation Tracker: Design

Date: 2026-12-15

## 1. Intent

LandTrack is a two-person university project (ITE3162 Interactive Web Design). Version 1 was a land
registration prototype built with HTML/CSS/JS, using JSON + AJAX to fake a database. The project report
(`LandTrack_Project_Report-1.pdf`) proposes growing it into a **Land Dispute and Compensation Tracker** for
Rwanda: when land is expropriated for a public project, show who claims each parcel, which papers are
missing, why payment is on hold, and how many of the 120 legal days are left.

This design covers two deliverables:

1. **A working Django application** (front end and back end, real database) that implements both the
   v1 registration features and the new tracker features. It is what the students will demo and submit.
2. **A corrected project report** that fixes the weaknesses found in review and matches what was built.

Success looks like: the app runs locally with one command after setup, demo data loads with one command,
every feature in the report can be shown live, and the report describes the system accurately.

## 2. Goals, non-goals, anti-goals

**Goals**
- Rebuild the v1 features: public Apply and Track, and admin Owners, Locations, Parcels and Applications.
- Add the tracker features: claimants per case, document checklist per claimant, automatic hold flag
  with a plain-language reason, a 120-day clock, a case timeline, and a district dashboard sorted
  oldest/overdue first.
- Fix the three "honest limits" from v1: data now persists (SQLite), passwords are hashed (Django auth),
  and admin access is controlled by a real session login, not the URL.
- Use the course's style: standard Django project and apps, models, function-based views, templates,
  forms, and Bootstrap. Show the course's One-to-One, One-to-Many and Many-to-Many relationships.

**Non-goals**
- Integration with LAIS, Irembo or LDMS. The UPI field makes linking possible later, but nothing is connected.
- Real payments, SMS or email notifications, valuation calculations, or court workflows.
- Deployment to a public server. It runs locally with the development server.
- A REST API. The only JSON endpoint is the Home-page statistics, kept to show AJAX.

**Anti-goals (a failure even if it "works")**
- Showing claimants' names, national IDs or family relationships on public pages.
- Code the students cannot explain: no clever abstractions, class-based-view hierarchies or extra libraries.
- A report that claims features or legal facts the app or the sources don't support.

## 3. Constraints

- Python 3.12, with Django 5.x installed in a project virtual environment (`.venv`, git-ignored) and pinned
  in `requirements.txt`. No other runtime dependencies.
- SQLite database (git-ignored). Bootstrap 5 is loaded from a CDN, so the demo machine needs internet;
  without it the pages still work but are unstyled.
- `SECRET_KEY` and `DEBUG` are read from environment variables, with clearly labeled development defaults.
- **Commits:** the user approves every commit. Commit messages must not credit Claude (no Co-Authored-By).

## 4. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **1. Django renders the pages: templates, models, forms, auth, SQLite** | Least code, matches Lecture 4 and the relationship notes, fixes every security limit. Less "single-page app" feel. | **Chosen by the user** |
| 2. Django REST Framework API + v1-style HTML/JS pages using AJAX | Reuses the v1 pattern and covers Lectures 7–8, but needs about twice the code and harder authentication, and the v1 source isn't in the repo. | Rejected |
| 3. A separate SPA framework (React etc.) | Not taught in the course. | Dropped |

## 5. Architecture

```
Browser ──HTTP──> Django (urls → views → templates)
                     │   forms validate input; auth checks staff login
                     └── models ──> SQLite
Home page JS ──AJAX (fetch)──> /api/stats/ (JSON)
```

Project layout:

```
manage.py
landtrack/            # project config: settings, urls
registry/             # v1 domain: Location, Owner, Parcel, Ownership, Application
cases/                # new domain: Project, Case, Claim, ClaimDocument, Payment, CaseEvent
templates/            # base.html, public/, staff/, registration/login.html
static/               # css/landtrack.css, js/home-stats.js
docs/report/          # corrected report (HTML source + exported PDF)
```

Each app keeps its own models, forms, views, urls, admin and tests. Both public and staff views live in the
app that owns the data. Shared layout lives in `templates/`.

## 6. Data model

Relationship types match the course notes:
- **Many-to-Many:** Parcel ↔ Owner, through `Ownership` (about 49% of parcels are jointly owned).
- **One-to-Many:** Location → Parcels, Project → Cases, Case → Claims, Claim → Documents, Case → Events.
- **One-to-One:** Claim ↔ Payment.

### registry app

- **Location**: `district` (choice of Rwanda's 30 districts), `sector` (text). Unique together.
- **Owner**: `national_id` (16 digits, unique, validated), `full_name`, `phone` (optional).
- **Parcel**: `upi` (unique; format like `1/02/03/04/1234`, validated loosely as digits and slashes),
  `location` FK, `size_sqm`, `land_use` (residential / agricultural / commercial / other),
  `owners` M2M → Owner through Ownership.
- **Ownership**: `parcel` FK, `owner` FK, `share_percent` (1–100). Unique (parcel, owner).
- **Application** (public registration request): `reference` (auto, e.g. `APP-2026-00042`), applicant
  `full_name`, `national_id`, `phone`, `location` FK, `size_sqm`, `land_use`, `status`
  (submitted / approved / rejected), `rejection_reason`, `processed_by` FK User (null), `created_at`,
  `processed_at`, `parcel` FK (null, set on approval).
  - **Approval:** the officer enters the official UPI. The system creates or reuses the Owner (matched by
    national ID), creates the Parcel and an Ownership at 100%, and links them to the application. All of
    this happens in one database transaction.

### cases app

- **Project** (public works that expropriate land): `name`, `project_owner` (e.g. "REG", "City of Kigali"),
  `district`, `purpose` (road / school / energy / water / other).
- **Case**: `reference` (auto, e.g. `CMP-2026-00007`), `project` FK, `parcel` FK, `valuation_amount` (RWF),
  `approved_on` (date or null), `stage`, `created_at`. Unique (project, parcel).
  - **Stages:** `valuation` → `approved` → `verification` → `ready` → `paid` → `closed`.
  - `deadline` = `approved_on + 120 days`. `days_left` and `is_overdue` are computed. The clock exists only
    once `approved_on` is set.
  - **The clock is never paused.** The legal deadline runs from approval, and a dispute explains a delay
    but doesn't stop the clock. The report must cite the law and flag this as something to verify; it is
    one constant, easy to change.
  - **Late penalty:** shown as 5% of `valuation_amount` once a case is overdue and unpaid. It's labeled
    "estimated 5% late penalty" and is a display-only figure.
- **Claim**: `case` FK, `full_name`, `national_id`, `relationship` (registered owner / spouse / child /
  sibling / other heir / other), `share_percent` (null until agreed), `bank_account` (optional), `phone`,
  `status` (pending / verified / rejected), `created_at`.
- **ClaimDocument**: `claim` FK, `doc_type` (national ID copy / land title or UPI extract / succession
  document / marriage certificate / bank details), `status` (received / missing), `received_on` (date,
  required when received). When a claim is created, one "missing" row is created for each required
  document type.
- **Payment** (One-to-One with Claim): `amount`, `paid_on`, `reference`.
- **CaseEvent**: `case` FK, `action` (short text), `note`, `done_by` FK User (null for system events),
  `created_at`. Created automatically when a case is opened, its stage changes, a claim is added, verified
  or rejected, a document is received, or a payment is recorded.

### Hold rule (`Case.hold_reasons()`)

The rule returns a list of plain-language reasons. An empty list means the case is ready to pay:
- `N claim(s) not verified` (status pending)
- `N document(s) missing` (only verified or pending claims count)
- `N verified claimant(s) without bank details`
- `Shares of verified claimants add up to X%, not 100%`
- `No claimants registered yet`

Rejected claims are ignored. The page shows something like "On hold: 3 claims not verified, 1 document
missing". A case can't move to `ready` while it has hold reasons (the view refuses and shows why), and it
can't move to `paid` until every verified claim has a payment.

## 7. Pages

All pages extend `base.html` (Bootstrap navbar, flash messages, footer). There are 2 public zones and 1 staff zone.

### Public (no login)
1. **Home** `/`: project intro and live statistics (parcels, applications, open cases, overdue cases) loaded
   by `fetch('/api/stats/')`. This keeps AJAX from v1.
2. **Apply** `/apply/`: the registration form. On success it shows the reference number.
3. **Track application** `/track/`: enter a reference to see the status badge, dates and rejection reason if any.
4. **Track compensation case** `/case/`: enter a case reference to see the project, district, stage,
   approved date, days left or overdue, the hold summary (counts only), and a timeline of actions with
   dates (no staff names).
   - **Privacy:** no claimant names, national IDs or relationships. If the visitor also enters their national
     ID and it matches a claim on that case, they also see their own claim status and their own document
     checklist. No match gives a generic "no claim found" message.

### Staff (login required; `is_staff`)
5. **Login / logout**: Django auth with hashed passwords. No credentials appear in any URL.
6. **Dashboard** `/staff/`: counts (parcels, owners, pending applications, open cases, overdue cases),
   overdue cases first, then open cases sorted by oldest approval, and a district filter.
7. **Applications** `/staff/applications/`: list with a status filter. A detail page offers approve (enter
   UPI) or reject (enter reason). `processed_by` is set automatically.
8. **Owners / Locations / Parcels** `/staff/owners/` etc.: list, add and delete, with linked dropdowns. The
   parcel form lets staff add owners with shares. Deletion asks for confirmation on its own page and is
   blocked with a message when records are still referenced.
9. **Projects** `/staff/projects/`: list and add.
10. **Cases** `/staff/cases/`: list with filters (district, stage, overdue). Staff can open a case by choosing
    a project and parcel. Opening a case pre-fills one pending claim for each registered owner of the
    parcel, and staff can add other claimants.
11. **Case detail** `/staff/cases/<ref>/`: header with the clock badge (green over 30 days left, amber
    30 or fewer, red overdue) and the hold reasons. It has a claimants table with status actions
    (verify/reject), share and bank details, a document checklist per claimant (mark received with a
    date), stage change, payment recording, and the full timeline including staff names.

Django's built-in `/admin/` stays enabled for superusers as a fallback.

## 8. Demo data

`python manage.py seed_demo` resets and fills the database with realistic fictional data: about 6 districts,
15 owners, 20 parcels (several jointly owned), 8 applications in mixed statuses, 3 projects, and 6 cases
covering every state (on hold, ready, overdue, paid, valuation not approved yet). It also creates the demo
staff account `officer` / `LandTrack2026!`, printed by the command and documented in the README as
development-only. All names and IDs are invented.

## 9. Testing

Django `TestCase` tests, run with `python manage.py test`:
- Model rules: deadline and days left, overdue, every hold reason, share totals, and the stage-change guards.
- Application approval creates or reuses the owner, the parcel and a 100% ownership, all inside one
  transaction.
- Public privacy: case tracking never shows names or IDs, and the national-ID lookup shows only the
  matching claim.
- Access: every staff URL redirects anonymous users to login and rejects non-staff users.
- Forms: national ID format, UPI uniqueness, and `received_on` required when a document is marked received.
- `/api/stats/` returns the expected JSON keys and counts.

## 10. Corrected report

The new report is written as `docs/report/LandTrack_Project_Report_v2.html` (the same 3-page, A4,
navy/green look as the original) and exported to PDF with headless Chrome. The original PDF on the
Desktop is not touched. Fixes:

1. **Data model:** UPI on parcel; Ownership with shares (M2M); Project above Case; claims attached to the
   **case**; a ClaimDocument table replaces the `documents_ok` boolean; a Payment table (1-to-1) makes
   the 5% penalty and the paid state trackable. It shows all three relationship types.
2. **Development plan and architecture:** these now say what was really built. The Django version with a
   real database is done, so the localStorage bridge is no longer needed. The diagram shows v1 vs v2
   honestly; the v2 pages are Django templates, not "the same pages".
3. **Privacy section:** what the public, a matching claimant, and staff can each see, with a reference to
   Rwanda's personal data protection law (Law N° 058/2021).
4. **Legal citations:** cite Law N° 32/2015 on expropriation in the public interest directly for the
   120-day limit and the 5% penalty, instead of only KT Press. State that the clock is not paused during
   disputes and mark it as an assumption to confirm. Exact article numbers are marked for the students to
   verify, not invented.
5. **Who enters data:** one line saying district land officers enter cases and claims; citizens only read.
6. **Limits section:** update the "honest limits" to the new real ones (no LAIS link, local deployment only,
   penalty is an estimate).
7. **Tone:** rename "Why This Project Stands Out" to "Summary of Contributions".
8. Keep all of the existing sourced facts and references unchanged. Nothing new is invented.

## 11. Left to the builder

- Exact visual styling within Bootstrap, using the report's navy/green palette.
- Exact wording of messages, page copy and the demo data.
- How the reference numbers are generated (any readable, unique format).
- Template partials and helper functions, as long as the code stays simple enough for students to explain.
