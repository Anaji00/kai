# KAI Wellness Retreats

**Website, booking platform, and staff operations portal for KAI Wellness Retreats.**  
*Founded by Kareena Islam, BSN, RN & Armaan Islam • Travel logistics by Grand Travel & Cruise*

---

## Overview

KAI Wellness Retreats hosts small-group wellness retreats (12 to 14 guests) in coastal destinations including Cozumel, Puerto Vallarta and the Riviera Maya.

This repository contains the three parts of the KAI system:
1. **Public Website**: Where guests learn about upcoming retreats, read about Kareena and Armaan, browse *Beyond The Retreats* (newsletter & press), and request a reservation.
2. **Staff Portal (`/portal`)**: An internal workspace where the team manages guest bookings, room assignments, flight arrivals, and dietary notes in one place.
3. **Ask KAI**: An internal assistant (text and voice) that helps staff look up guests, write emails, work out deposits and update records. It only answers people who are signed in.

---

## How Guest & Staff Safety Work

1. **Human Review on Outgoing Messages**  
   The assistant never emails, texts, or charges a guest automatically. Every message waits under **To approve** (`/portal/drafts`) until someone on the team reads it and approves it.

2. **Health & Activity Screening**  
   Before scheduling activities like sound baths, breathwork, or heat/cold sessions, the system checks the guest's intake notes (allergies, injuries, blood pressure, or medications) and flags anything that needs attention from Kareena. A nurse clearance covers only what was disclosed when it was given: anything new brings the hold back. Kitchen and hotel lists show food and allergy words only, never health notes.

3. **Safe Simultaneous Edits**  
   If two people edit the same guest record at once, the portal prevents silent overwrites and prompts before saving over newer changes.

4. **Places and Payments**  
   A full or closed retreat refuses new bookings. Places are counted from real bookings, on the website and in the portal alike. Payments are recorded as they come in, and a change is refused if the amount on screen is out of date.

5. **Private Guest Links**  
   A guest's private link works once, within 24 hours, and opens a 72-hour session. Taking the link back also ends that session. Never open one on a guest's behalf: it uses it up.

---

## Key Pages

### Public Website
* **Retreats (`/retreats`)**: Upcoming and past retreats, including Dreams Cape Cozumel (April 2027), Marival Armony in Puerto Vallarta (Fall 2027) and El Dorado Seaside Palms in the Riviera Maya.
* **The Hearts Behind KAI (`/about`)**: Kareena and Armaan Islam's story, background, and the *Living BIG — Be In Gratitude* philosophy.
* **Beyond The Retreats (`/newsletter`)**: Newsletter signup, reflections from Kareena and Armaan, and press features from *TravelAge West*, *Travel Weekly*, and *Click2Houston*.
* **Reserve (`/book`)**: Booking request and guest health/dietary intake form.
* **Guest Itinerary (`/my-retreat`)**: Day-by-day retreat schedule and travel details for confirmed guests.

### Staff Portal (`/portal`)
* **Guests & Bookings (`/portal/crm`)**: *Today* (what needs doing now), *Guests* (every booking in one table you can edit in place), *Retreats* (rooms, roommates, diets, places) and *Billing*. Press `/` to search, `Ctrl K` to jump anywhere.
* **Paste confirmation**: Paste a VAX or hotel confirmation and check what KAI read before it is saved.
* **Incoming Inquiries (`/portal`)**: New requests from the website and from call notes, with a guide for the first call.
* **To approve (`/portal/drafts`)**, **Emails (`/portal/emails`)**, **Group texts (`/portal/campaigns`)**: Read, edit and approve what goes out. A group text goes only to the group chosen: booked guests, the waitlist, past guests, or everyone with an open trip.
* **Calendar (`/portal/calendar`)**: Retreat dates, calls (Houston time) and flight arrivals.
* **Destinations & Vendors (`/portal/travel-logistics`, `/portal/vendors`, `/portal/leads`)**: Weather, routes, restaurants and practical information per retreat, suppliers, and studios that could send guests.
* **Guest List & Room Check (`/portal/reconciliation`)**: Compares a hotel's guest list with the bookings.
* **Settings (`/portal/staff`)**: Staff accounts and connected services.
* **Printable Sheets**: Airport pickup lists, kitchen allergy lists, rooming lists, and guest invoices.

Staff screens use everyday words. Health and yoga terms appear only where they are the subject, such as a health hold or a class.

---

## Getting Started

### Prerequisites
* **Node.js** 20.9+
* **Python** 3.11+

### 1. Install Dependencies

```bash
git clone https://github.com/Anaji00/kai.git
cd kai

# Python backend environment
python -m venv venv
venv\Scripts\activate      # Windows
# source venv/bin/activate # macOS / Linux
pip install -r backend/requirements.txt

# Frontend packages
npm install

# Settings: copy the example and set at least ADMIN_PASSWORD and AUTH_SECRET_KEY
copy .env.example .env     # Windows
# cp .env.example .env     # macOS / Linux
```

### 2. Run Locally

Open two terminals:

**Terminal 1 — Backend API (`http://127.0.0.1:8972`):**
```bash
npm run backend
```

**Terminal 2 — Next.js App (`http://localhost:3536`):**
```bash
npm run dev
```

Then open:
* Public site: [http://localhost:3536](http://localhost:3536)
* Staff portal: [http://localhost:3536/portal](http://localhost:3536/portal)

---

For local work, set `ENVIRONMENT="development"` in `.env` and leave the live email, WhatsApp and `DATABASE_URL` settings empty, so nothing reaches real guests or the live records. `python -m backend.sidecar.services.synthetic_data_seeder` adds made-up guests to try things with. Never run it against the live database.

---

## Verification

```bash
npx tsc --noEmit
npm run lint
npm run build
```

The backend tests use their own throwaway databases. Run one file per process:

```bash
python -m pytest backend/sidecar/test_remediation_track1.py -q
```

| Test file | Covers |
|---|---|
| `test_remediation_track1.py` | health holds, guest links, sign-in, deposits and capacity |
| `test_remediation_track2.py` | sending, reminders, merging guests, splitting and deleting bookings |
| `test_remediation_track3.py` | messages from the guest window, call notes, retreat dates and airports |
| `test_remediation_track4.py` | group texts, Houston times, staff wording, uploads, clash of two edits |

The end-to-end scripts need Docker and a running stack:

```bash
docker build -f Dockerfile.backend -t kai-backend:e2e .
docker build -f Dockerfile.frontend -t kai-frontend:e2e .
scripts/e2e/stack.sh up          # prints the E2E_* values to export
python scripts/e2e/journeys.py   # guests and staff, over HTTP
python scripts/e2e/browser.py    # real pages; needs: pip install playwright && playwright install chromium
scripts/e2e/stack.sh down
```

---

## Desktop App (Windows)

```bash
python desktop/build_exe.py --zip                  # builds the site, then the app
python -m desktop.launcher --headless-smoke-test   # starts it without a window and checks it
```

---

## Contact

* **Kareena Islam, BSN, RN**: `kareena@grandtravelcruise.com`
* **Armaan Islam**: `armaan@grandtravelcruise.com`
* **Travel Agency Partner**: [Grand Travel & Cruise](https://grandtravelcruise.com/)
