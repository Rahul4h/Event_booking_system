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

The “See your tickets” OTP section stays visible on the default page, and the tab-scoped JWT preserves verified ticket details across navigation/reload for 24 hours. Customers can see sales deadlines, pay reservation balances, and cancel before event day. Cancellation follows the policy: within six hours of purchase, 90% of the paid amount; later and before event day, 70%; on event day, cancellation is blocked. Payment-provider refunds are recorded in the refund ledger but need a provider integration to move money.

## Organizer and admin

Organizer login uses the shared password `rahul1234` for this demo. The password is Argon2-hashed in the database; admins can change it. Anyone who knows the shared password gets organizer access, so deployments should replace it and consider per-organizer accounts. Password rotation immediately invalidates previously issued organizer JWTs.

Organizer customer email/phone and sold/reserved counts are returned only by the organizer details endpoint and are loaded after clicking “See customer details”. Admin registration requires `ADMIN_BOOTSTRAP_KEY`; admin login uses the email/password created there. The admin page only manages the shared organizer password. The bootstrap key is never returned by the API.

## Data integrity and abuse controls

- `customers.email` is the customer primary key. `users` contains only admins and the single shared organizer identity. `bookings` references customers, events, and optional promos. `tickets` stores each seat with `type` and `situation` (`available`, `reserved`, `sold`); `promo_redemptions`, `refunds`, and `idempotency_records` are normalized related tables.
- Checkout, promo-use consumption, booking, idempotency record, and seat-state updates commit in one SQL transaction. SQLite uses `BEGIN IMMEDIATE`; PostgreSQL uses `SELECT ... FOR UPDATE` on the event and promo rows. Cancellation and reservation payment lock their booking/event and update ticket rows atomically.
- A Redis Lua token bucket limits every API source IP to 40 requests/second (burst capacity 40), returning HTTP 429 with `Retry-After`. Redis makes the bucket shared across app workers. Behind a reverse proxy, configure trusted client IP handling at the proxy/network layer; do not accept arbitrary client-supplied forwarding headers.
- An expiry worker runs every 15 seconds. Reservations hold seats and expire at the earlier of 48 hours after reservation or 24 hours before sales close; no reserve is allowed in the final 24 hours. An expired 20% deposit is forfeited.
- Promo usage counts successful booking transactions, not ticket quantity or unique people. Use is consumed at booking and is not restored after cancellation.
- Organizer earnings use collected payments less a 10% platform fee. Prices are whole BDT, stored as integers to avoid floating point arithmetic. A price of `5000` means BDT 5,000 per ticket.

## Code structure and SOLID boundaries

- `app/main.py` owns application startup/shutdown, middleware, static serving, and router registration.
- `app/api/` owns HTTP routes, dependency wiring, and request/response mapping. Routes delegate use cases rather than running SQL workflows inline.
- `app/services/` owns application use cases: booking/payment/cancellation, event/promo management, authentication, organizer reports, and reservation/cache coordination. Use cases raise `ApplicationError`; the app translates it to HTTP responses.
- `app/schemas.py` owns validated request models; `app/security.py` owns token/password/OTP primitives; `app/policies.py` owns pure business rules.
- `app/models.py` owns normalized ORM tables; `app/db.py` owns engine/session setup; `app/cache.py` owns Redis state and its development fallback.

This separates HTTP, application workflows, policy, persistence, and infrastructure so each can change behind a narrower boundary. SQLAlchemy sessions are passed into services by the API dependency layer, and services do not import FastAPI routers. This is a pragmatic SOLID-oriented structure; for larger growth, split the broad booking use-case module by aggregate and add repository interfaces only where they make persistence replaceable or simpler to test.

### ACID review

For booking, reservation payment, cancellation/refund, and promo usage, SQL is the source of truth and related inventory, booking, promo redemption, refund, and idempotency writes are committed in one transaction. SQLite starts an immediate write transaction; PostgreSQL locks the event and applicable promo/booking rows. Database check constraints now reject invalid event capacities/prices, promo limits/discounts, booking amounts/states, and refund values even if a request-level check is bypassed. Idempotency uniqueness protects retries. Redis cache updates happen after the SQL commit and can be rebuilt from SQL; Redis is not part of the database transaction, so this is eventual cache consistency rather than a distributed ACID transaction.

`create_all()` creates these constraints for a new database but does not alter an existing database schema. Back up existing data and apply a reviewed schema migration before upgrading a deployed database; Alembic migrations are a production follow-up.

## Tests and concurrency proof

Run unit/API tests: `python -m unittest discover -s tests`.
Start the API, then run `python scripts/race_test.py`. It creates an event with five General seats priced at BDT 5,000 each and issues 55 simultaneous one-ticket General purchase attempts. Expected: 5 purchases, zero General seats left, the remaining attempts rejected by capacity (409) or rate limit (429), and VIP stock unchanged. The script asserts seat totals and prices; all results are printed.

## Decisions and next steps

Assumptions

• High Traffic & Limited Capacity: Assuming a maximum of 1,000 available seats with approximately 10,000 users attempting to book concurrently.

• Repeated Refund Requests: Users may repeatedly submit refund requests for the same booking.

• Unauthorized Entry Attempts: Individuals may attempt to enter the venue without a valid booked ticket.

• Abandoned Reservations: Users might reserve a seat and never complete the final booking.

• Invalid Inputs: Users may submit fake or random names and invalid strings in place of proper email addresses.

• Promo Code Abuse: Users may attempt to apply promo codes even after the usage limit has been reached.

• Accidental Double Payments: Users may accidentally submit duplicate payments due to retries or network delays.

Design Decisions

• Traffic & Concurrency Control: To manage simultaneous booking requests from thousands of users, a rate limiter is used alongside database locking to prevent race conditions when two users request the same seat at the exact same time.

• Refund Validation: Before processing any refund, the system verifies whether the request is valid and calculates the exact refund amount the user is eligible to receive.

• Ticket Ownership Verification: If a dispute arises between two users over the same ticket, OTP verification is used to confirm the rightful owner.

• Reservation Policy: Because users might reserve seats without completing the purchase, a 20% upfront deposit is required at the time of reservation, and the reservation option is disabled on the final day.

• Promo Code Validation: Every promo code is checked for validity and remaining usage limits before a discount is applied.

• Idempotent Payments: Idempotency keys are implemented on payment endpoints to ensure users are never charged twice for the same transaction.

Future Enhancements (If Given More Time)




• Payment Gateway Integration: Integrate a real payment gateway to handle live transactions securely.


• Assigned Seat Numbers: Allow users to book specific, numbered seats so ownership disputes can be resolved immediately.

• Email Verification: Enforce proper email verification during registration or booking to prevent fake accounts and invalid inputs.


• Load Balancing: Implement a load balancer to smoothly distribute traffic during popular, high-demand shows with limited seating.


- **Identity and access:** replace the shared organizer password with individual accounts, least-privilege roles, MFA for admins/organizers, password reset and rotation flows, and short-lived access tokens with revocable refresh sessions. Consider secure, HttpOnly, SameSite cookies with CSRF protection instead of JavaScript-readable tokens; sessionStorage reduces persistence but does not protect against XSS.
- **OTP delivery and abuse controls:** send OTPs through a verified email/SMS provider, never return them from production booking APIs, add resend cooldowns and per-account/device/network limits, and monitor verification failures. Keep OTPs hashed at rest where feasible and ensure logs never include OTPs or tokens.
- **Application and browser security:** enforce HTTPS and HSTS, configure a strict Content Security Policy and other security headers, validate allowed CORS origins, use trusted-proxy configuration for client IPs, and add request-size limits and security-focused dependency updates/scanning. Keep secrets in a managed secret store and rotate them; remove demo credentials and bootstrap paths from deployed environments.
- **Payments and refunds:** integrate a payment provider using signed, replay-protected webhooks, idempotent payment/refund operations, reconciliation, and a durable ledger. Never treat a browser redirect as proof of payment; verify provider events server-side.
- **Data protection and operations:** minimize customer data, define retention/deletion rules, encrypt backups and sensitive data at rest, restrict database/Redis network access, and test restore procedures. Add structured audit trails for admin actions, security alerts, metrics, and centralized redacted logs.
- **Reliability and deployment:** add Alembic migrations, durable background jobs for reservation expiry, health/readiness checks, graceful shutdown, automated backups, and a documented incident response process. Run multiple app workers behind a configured reverse proxy with PostgreSQL and Redis, and verify locking, rate limits, and recovery behavior in that deployment.
- **Verification:** add integration tests for authorization boundaries, OTP throttling, promo abuse, payment webhook replay, refund idempotency, and concurrent transactions; run dependency, static-analysis, and container-image scans in CI. Perform an independent security review before handling real payments or customer data.
