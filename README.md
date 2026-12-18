# CoreCraft Event Ticketing

FastAPI + SQLAlchemy + SQLite/PostgreSQL API with a simple HTML/CSS/JavaScript frontend. Swagger is available at `/docs`.

## Local setup

1. Python 3.11+.
2. `py -m venv .venv`
3. PowerShell: `.venv\\Scripts\\Activate.ps1`
4. `pip install -r requirements.txt`
5. Install/start Redis locally, then copy `.env.example` to `.env`. Change `SECRET_KEY` and `ADMIN_BOOTSTRAP_KEY` before creating an admin. The requested demo organizer password is `rahul1234`; an admin can change it. Do not deploy with demo secrets.
6. Run `uvicorn app.main:app --reload`, open http://127.0.0.1:8000.

A fresh normalized database is created at `ticketing_v2.sqlite`; previous demo databases are not migrated automatically. Redis is used for OTP/session/cache and distributed rate limiting. In development only, an in-process fallback keeps the demo usable if Redis is not running. Set `APP_ENV=production` to require Redis and strong non-demo secrets at startup. Configure Postgres through `DATABASE_URL` for multi-process production.

## Customer flow

Customers browse without an account. Checkout asks for name, email, and phone; email is the customer table primary key. Each purchase requires an `Idempotency-Key`. The checkout button is disabled while submitting, and the database also guarantees a retry with the same key and payload returns the original booking. Reusing a key for different data returns 409.

The UI displays a six-digit OTP after booking. There is one active OTP per email at a time; bookings made during that minute reuse it. After successful verification, the OTP is consumed and the opaque JWT allows ticket access for 24 hours. The OTP itself expires after one minute; it is not sent by email/SMS in this demo, so the customer must note it. Five failed OTP attempts per email/IP per minute are rejected. Successful verification returns a signed JWT with only an opaque session id and role, no email or customer details. The JWT contains an opaque session id only and is held in tab-scoped `sessionStorage` so refresh does not lose access; no customer profile data is stored in browser storage. Ticket data and customer details are cached in Redis for 24 hours; the normalized SQL database remains the source of truth. Cancellation refreshes that cache.

The ?See your tickets? OTP section stays visible on the default page, and the tab-scoped JWT preserves verified ticket details across navigation/reload for 24 hours. Customers can see sales deadlines, pay reservation balances, and cancel before event day. Cancellation follows the policy: within six hours of purchase, 90% of the paid amount; later and before event day, 70%; on event day, cancellation is blocked. Payment-provider refunds are recorded in the refund ledger but need a provider integration to move money.

## Organizer and admin

Organizer login uses the shared password `rahul1234` for this demo. The password is Argon2-hashed in the database; admins can change it. Anyone who knows the shared password gets organizer access, so deployments should replace it and consider per-organizer accounts. Password rotation immediately invalidates previously issued organizer JWTs.

Organizer customer email/phone and sold/reserved counts are returned only by the organizer details endpoint and are loaded after clicking ?See customer details?. Admin registration requires `ADMIN_BOOTSTRAP_KEY`; admin login uses the email/password created there. The admin page only manages the shared organizer password. The bootstrap key is never returned by the API.

## Data integrity and abuse controls

- `customers.email` is the customer primary key. `users` contains only admins and the single shared organizer identity. `bookings` references customers, events, and optional promos. `tickets` stores each seat with `type` and `situation` (`available`, `reserved`, `sold`); `promo_redemptions`, `refunds`, and `idempotency_records` are normalized related tables.
- Checkout, promo-use consumption, booking, idempotency record, and seat-state updates commit in one SQL transaction. SQLite uses `BEGIN IMMEDIATE`; PostgreSQL uses `SELECT ... FOR UPDATE` on the event and promo rows. Cancellation and reservation payment lock their booking/event and update ticket rows atomically.
- A Redis Lua token bucket limits every API source IP to 40 requests/second (burst capacity 40), returning HTTP 429 with `Retry-After`. Redis makes the bucket shared across app workers. Behind a reverse proxy, configure trusted client IP handling at the proxy/network layer; do not accept arbitrary client-supplied forwarding headers.
- An expiry worker runs every 15 seconds. Reservations hold seats and expire at the earlier of 48 hours after reservation or 24 hours before sales close; no reserve is allowed in the final 24 hours. An expired 20% deposit is forfeited.
- Promo usage counts successful booking transactions, not ticket quantity or unique people. Use is consumed at booking and is not restored after cancellation.
- Organizer earnings use collected payments less a 10% platform fee. Prices are whole BDT, stored as integers to avoid floating point arithmetic. A price of `5000` means BDT 5,000 per ticket.

## Tests and concurrency proof

Run unit/API tests: `python -m unittest discover -s tests`.
Start the API, then run `python scripts/race_test.py`. It creates an event with five General seats priced at BDT 5,000 each and issues 55 simultaneous one-ticket General purchase attempts. Expected: 5 purchases, zero General seats left, the remaining attempts rejected by capacity (409) or rate limit (429), and VIP stock unchanged. The script asserts seat totals and prices; all results are printed.

## Decisions and next steps

The shared organizer secret and browser-displayed OTP are demo choices requested for this task. For production, use per-organizer accounts, deliver OTP through a verified email/SMS channel, add payment provider webhooks, Alembic migrations, durable reservation jobs, audit logs, and HTTPS-only secure deployment. SQLite's pessimistic writer lock protects the demo database; use PostgreSQL row locks for concurrent multi-instance operation.
