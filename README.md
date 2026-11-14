# Constain Realty Group — the public site

What the world sees: the brokerage, a page for each realtor, their digital cards, the landing
pages they share and the open-house sign-in. Everything else — transactions, trust, documents,
each agent's book — stays in the office system, which is private and never reachable from here.

## How the two talk

The office (on the Mac mini) always starts the conversation, so this site never reaches into
the house, and the pages stay up whether or not the mini is awake.

    office  --POST /sync/push-->   site     what to show the world, plus any new photos
    office  --GET  /sync/leads-->  site     whoever wrote in; the office files them and says so

Both carry the shared key in `X-Sync-Key`. Nothing else is accepted.

## Deploying it

1. Push this folder to a GitHub repository.
2. On Render: **New → Blueprint**, point it at the repo, accept `render.yaml`.
   It asks for `SYNC_KEY` — paste the key the office shows in **Settings → The website**.
   The plan is `starter` because the site keeps a small disk at `/var/data`: that is where the
   published copy and the photos live, so a deploy or a restart does not empty the site.
3. When it is live, open `https://<name>.onrender.com/healthz` — it should answer `ok`.
4. In the office: **Settings → The website** → address of the site + the same key → **Publish now**.
   The site fills up immediately.

## The domain

In GoDaddy, for `constainrealty.com`:

| Record | Name  | Value |
|--------|-------|-------|
| CNAME  | `www` | the hostname Render gives you |
| A      | `@`   | the IP Render gives you for the apex |
| CNAME  | `nora`| the hostname Render gives you |

Add each realtor's subdomain the same way, and add it in Render under **Custom Domains** so the
certificate covers it. The site reads the subdomain and serves that realtor's page at the root.
Nothing else in the zone changes: the Microsoft 365 records that carry the email are not touched.

## Running it here

    SYNC_KEY=whatever SITE_DB=/tmp/site.db SITE_PHOTOS=/tmp/photos python app.py

Then from the office folder: `./venv/bin/python publish.py`
