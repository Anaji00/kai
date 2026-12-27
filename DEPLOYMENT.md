# Deploying kaiwellnessretreats.com

One Vercel project runs everything:

```
Browser ──► Vercel
             ├─ Next.js site + /portal (proxy.ts login)
             └─ /api/v1/*  ──rewrite──►  api/index.py (FastAPI as a Python function) ──► Neon Postgres
                                                                                   └─► Groq, Resend
```

No separate API server and no `api.` DNS record. Reuse the secret values from your local `.env`.

## 1. Neon (database)
Easiest path: in the Vercel project, open **Storage → Create Database → Neon** (Vercel Marketplace).
It provisions the database and adds `DATABASE_URL` to the project automatically.

Doing it on neon.tech directly works too. Copy the **pooled** connection string (host contains
`-pooler`, ends in `?sslmode=require`) into `DATABASE_URL`.

## 2. Vercel environment variables
**Settings → Environment Variables**, for Production (and Preview if you use preview deploys):

| Variable | Value |
|---|---|
| `DATABASE_URL` | Neon pooled string (set for you by the Neon integration) |
| `ENVIRONMENT` | `production` |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | first operator account, created at startup; sign in at `/portal/login` |
| `AUTH_SECRET_KEY`, `WEBHOOK_HMAC_SECRET` | 32+ random characters each, from `.env` |
| `WHATSAPP_WEBHOOK_VERIFY_TOKEN` | from `.env` |
| `WHATSAPP_APP_SECRET` | Meta app secret, when WhatsApp goes live |
| `GROQ_API_KEY` | from https://console.groq.com/keys |
| `NEXT_PUBLIC_SITE_URL` | `https://kaiwellnessretreats.com` |
| `KAREENA_ROUTING_EMAIL` | `kareena@grandtravelcruise.com` |
| `ARMAAN_ROUTING_EMAIL` | `armaan@grandtravelcruise.com` |
| `CRON_SECRET` | 32+ random characters. Vercel sends it with the daily reminder run (`/api/cron/milestones`, 14:00 UTC); without it that run is refused |

**Delete `FASTAPI_BACKEND_URL` if you added it earlier.** The site now finds the backend on its own
deployment, and the old value points at an `api.` address that no longer exists.

With `ENVIRONMENT=production`, the API refuses to serve if any secret above is empty or a repo
default. The function log names the missing ones. Add every secret above before you switch `ENVIRONMENT`
to `production`. While it is anything else, webhooks answer 503 until `WEBHOOK_HMAC_SECRET` and
`WHATSAPP_WEBHOOK_VERIFY_TOKEN` are set.

Then **Deployments → Redeploy**.

## 3. Check that records persist
`https://kaiwellnessretreats.com/api/v1/health` must show `"databasePersistent": true`. If it shows `false`,
the function is still using temporary storage: check `DATABASE_URL`, then redeploy.

Tables, the retreat list and the first operator account are created automatically at startup. Startup also
corrects older records once: sample texts written by earlier versions get their current wording, and made-up
reviews and transfers are marked `SAMPLE` and hidden. Text that staff have edited is left alone.
`ADMIN_PASSWORD` is only read when no operator exists, so changing it later does not change the password.

Don't run `synthetic_data_seeder` against the live database: it adds made-up guests and leads to the real CRM.
Use it on a local or preview database only.

## 4. Domains in Vercel
**Settings → Domains:** add `kaiwellnessretreats.com` and `www.kaiwellnessretreats.com`, and set
`www` to redirect to the apex. Note the A-record IP and the www CNAME Vercel displays.

## 5. Squarespace DNS
**Domains → kaiwellnessretreats.com → DNS.**

1. Delete the **Squarespace Defaults** preset (trash icon). This removes all six records:

   | Type | Host | Data |
   |---|---|---|
   | A | @ | 198.185.159.144 |
   | A | @ | 198.185.159.145 |
   | A | @ | 198.49.23.144 |
   | A | @ | 198.49.23.145 |
   | CNAME | www | ext-sq.squarespace.com |
   | HTTPS | @ | `1 . alpn="h2,http/1.1" ipv4hint=...` |

   The **HTTPS** record must go: its `ipv4hint` sends some browsers to Squarespace even after the A
   records change.
2. Under **Custom Records → Add Record**:

   | Type | Host | Data |
   |---|---|---|
   | A | `@` | `76.76.21.21` (or the IP Vercel shows) |
   | CNAME | `www` | the value Vercel shows for www |

3. Leave any MX/TXT (email) records alone.

If the defaults reappear or won't delete, the domain is still attached to a Squarespace website:
disconnect it under **Website → Settings → Domains**, then delete the preset again.

## 6. Verify
- [ ] Vercel shows both domains **Valid Configuration** with certificates.
- [ ] `https://kaiwellnessretreats.com` loads; `www` redirects to it.
- [ ] `https://kaiwellnessretreats.com/api/v1/health` → 200 (Python function is live).
- [ ] `/portal` redirects to `/portal/login`, and after signing in the drafts list loads.
- [ ] `https://kaiwellnessretreats.com/api/v1/drafts/stats` with no session returns 401.
- [ ] `/portal` pages load after signing in, and *Guests & Bookings* shows the right number of open places.
- [ ] A test booking on `/book` succeeds. Delete it afterwards: it takes a place.

The old records had a 4-hour TTL, so some visitors may see Squarespace for up to 4 hours after the switch.

## Limits to know
- Neon's Free plan keeps 6 hours of restore history and stops accepting writes at 1 GB. Move to a paid plan before relying on it for guest records.
- Connect Neon to Production only, or turn on preview branching, so preview deployments can't change live records.
- Each API request has up to 60 s (`maxDuration` in `vercel.json`). Groq replies take a few seconds.
- The first request after idle time cold-starts the function, adding a second or two while it connects to Neon.

## Later (Phase 3)
Resend domain verification adds DKIM (`resend._domainkey`), SPF/MX on `send.` and a `_dmarc` record.
These are additions only and don't affect the site records above.

## Signing webhooks
Every inbound webhook (`/webhooks/hospitality`, `/webhooks/flight-desk`, `/email-in`, `/webhook/whatsapp`) must send:

- `X-KAI-Timestamp`: Unix seconds, within 300 seconds of now
- `X-KAI-Signature-256`: `sha256=` + hex HMAC-SHA256 of `<timestamp>.<raw body>`, keyed with `WEBHOOK_HMAC_SECRET`

Meta's WhatsApp deliveries are accepted through `X-Hub-Signature-256` once `WHATSAPP_APP_SECRET` is set.

## Adding operators
Run with the production `DATABASE_URL`: `python -m backend.create_operator kareena@grandtravelcruise.com "Kareena Islam"`
