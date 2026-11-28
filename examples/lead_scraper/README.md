# Lead Scraper for Bloom AI

Finds business leads (company, contact name, title, email, phone, website,
LinkedIn) with ScrapeGraphAI and gets them into Bloom AI in one of three ways:

| Way into Bloom | Use when |
| --- | --- |
| **CSV import** (`--out leads.csv`) | You upload contacts by hand in Bloom |
| **Webhook push** (`--push` / `push_to_bloom`) | Bloom, or a Zapier/Make/n8n hook in front of it, accepts a JSON POST |
| **HTTP API** (`POST /leads/scrape`) | A Bloom AI agent or workflow calls it as a custom action/tool |

## Setup

```bash
cd examples/lead_scraper
pip install -r requirements.txt
playwright install chromium
cp .env.example .env    # then fill in your LLM key and Bloom webhook
```

The LLM reads each page. `openai/gpt-4o-mini` is cheap and accurate; for free
local runs set `LEAD_LLM_MODEL=ollama/llama3.2` with Ollama running.

## Use it from the command line

```bash
# Search the web for leads
python -m lead_scraper --query "roofing companies in Austin TX" --max-results 5 --out leads.csv

# Scrape known sites (team / about / contact pages work best)
python -m lead_scraper --urls https://acme.com/team https://foo.io/contact --format json

# From a file of URLs, tag them, and push straight to Bloom
python -m lead_scraper --url-file sites.txt --tags "outbound,q4" --push

# Narrow who counts as a lead
python -m lead_scraper --query "Miami law firms" --instructions "only partners and founders"
```

Leads without an email, phone or LinkedIn are dropped unless you pass
`--keep-no-contact`. Duplicates (same email or phone) are merged.

## Connect to Bloom

### Option A: Zapier / Make / n8n in front of Bloom

Zapier's Bloom app (bloom.io) only offers triggers, not a "Create Contact"
action, so Zapier alone cannot write leads into Bloom. A catch hook is still
useful for sending leads somewhere Bloom reads from (a Google Sheet, a lead
form, another CRM it syncs with):

1. Create a Zap with trigger **Webhooks by Zapier → Catch Hook** and copy its URL.
2. Add the action that feeds your Bloom setup and map the fields
   (`Email`, `First Name`, `Last Name`, `Phone`, `Company`, `Job Title`, `Tags`...).
3. Put the hook URL in `.env` as `BLOOM_WEBHOOK_URL` and run with `--push`.
   Keep `BLOOM_BATCH=false` so each lead triggers its own Zap run.

If you only need contacts in Bloom, the CSV import above is the most direct route.

### Option B: Bloom's own webhook or API

Set `BLOOM_WEBHOOK_URL` to the endpoint and `BLOOM_API_KEY` to your key (sent
as `Authorization: Bearer ...`). If the endpoint takes a list, set
`BLOOM_BATCH=true` to send `{"leads": [...], "count": N}` in one request.
If Bloom's field names differ, rename them:

```bash
BLOOM_FIELD_MAP='{"title": "Position", "notes": "Description", "full_name": ""}'
```

An empty string drops that field.

### Option C: Let a Bloom AI agent call the scraper

```bash
LEAD_SCRAPER_TOKEN=pick-a-long-secret uvicorn lead_scraper.server:app --host 0.0.0.0 --port 8000
```

Host it somewhere Bloom can reach (Render, Railway, Fly.io, a VPS), then add a
custom action/HTTP tool in Bloom:

- **URL:** `POST https://your-host/leads/scrape`
- **Header:** `Authorization: Bearer pick-a-long-secret`
- **Body:**

```json
{
  "query": "dental clinics in Denver CO",
  "urls": [],
  "max_results": 5,
  "instructions": "owners or office managers only",
  "tags": "bloom-agent",
  "push_to_bloom": false
}
```

The response is `{"count": N, "leads": [{"Email": ..., "Company": ...}, ...]}`
using the same Bloom field names as the CSV. `POST /leads/scrape.csv` returns
the CSV instead. If the tool setup asks for an OpenAPI schema, use
`https://your-host/openapi.json`. Scrapes take 10 to 60 seconds per site, so
give the action a long timeout.

## Use it from Python

```python
from lead_scraper import LeadScraper, BloomWebhook, to_csv

scraper = LeadScraper()
leads = scraper.search("solar installers in San Diego", max_results=5)
leads += scraper.scrape_urls(["https://example-solar.com/about"])
open("leads.csv", "w").write(to_csv(leads, tags="solar"))
BloomWebhook().push(leads, tags="solar")
```

## Tests

```bash
pip install pytest httpx
python -m pytest tests -q
```

The tests use stand-in graphs and a local webhook server, so they need no API key.

## Responsible use

Only scrape sites whose terms allow it, respect `robots.txt`, and follow the
email and privacy laws that apply to your outreach (CAN-SPAM, GDPR, CASL).
The scraper keeps only contact details that are published on the page and
throws out placeholder addresses. It never guesses emails.
