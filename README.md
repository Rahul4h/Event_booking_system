# CoreCraft Event Ticketing

FastAPI, SQLite, and plain HTML/CSS/JavaScript ticketing demo.

## Setup

1. Python 3.11+ recommended.
2. `py -m venv .venv`
3. PowerShell: `.venv\\Scripts\\Activate.ps1`
4. `pip install -r requirements.txt`
5. Copy `.env.example` to `.env` and set a strong `SECRET_KEY`.
6. Start: `uvicorn app.main:app --reload`
7. Browse http://127.0.0.1:8000. Swagger docs: `/docs`.

SQLite is initialized automatically. Register an organizer using the UI. Create the first admin with `python -m app.create_admin`. Admin creation is not public. Prices are integer minor currency units.

## Verification

Run policy tests: `python -m unittest discover -s tests`.
Start the API, then run `python scripts/race_test.py`. It submits 55 concurrent one-ticket VIP requests against a newly created five-seat event; it asserts five accepted and 50 rejected. `httpx` is included in requirements.

## Decisions

- Capacity is partitioned between VIP and General and the total must equal their sum. Each seat has a `tickets` row with `type` (`vip`/`general`) and `situation` (`available`/`reserved`/`sold`); a booking groups one or more seat rows. Confirmed sales and reservations both consume capacity. SQLite `BEGIN IMMEDIATE` serializes writers and prevents overselling in this single-database deployment.
- Reserve charges 20% of the discounted amount. The remaining 80% is due before the final sales day. Reservations are unavailable in the final 24 hours and expire at the earlier of 48 hours after reservation or 24 hours before sales close. An expiry worker runs every 30 seconds while the service is running. Expired deposits are not refunded.
- Promo usage counts successful booking transactions, independent of ticket quantity or customer. Codes are checked for event, ticket category, expiry, active state, and remaining uses. Redemption is recorded with the booking and not restored after refund.
- One refund request per booking. Cancel within six hours of purchase: 90% of amount paid. Later, before event day: 70%. On event day: 0%. Refund entries are approved ledger entries; payment-provider money movement is not connected.
- Organizer summary shows collected amounts, 10% platform fee, and net after fee. Reservations count as reserved; their deposit is included in collected gross.
- Public signup creates organizer or customer accounts. Admins are provisioned using the local bootstrap command. Argon2 hashes passwords; API access uses bearer JWTs and role checks.
- With more time: PostgreSQL row locks, durable job queue, payment webhooks/idempotency, migrations, audit trail, integration tests, and secure deployment settings. SQLite is appropriate for this demo's single instance.

## Publish

Initialize a Git repository and push this folder to a public GitHub repository. Keep `.env` and database files out of Git.
