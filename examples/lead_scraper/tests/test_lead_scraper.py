import csv
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from lead_scraper import BloomWebhook, Lead, LeadScraper, parse_leads, to_csv

PAGE_RESULT = {
    "leads": [
        {
            "company": "Acme Roofing",
            "first_name": "Jane",
            "last_name": "Doe",
            "title": "Owner",
            "email": "Jane@AcmeRoofing.com",
            "phone": "(512) 555-0100",
        },
        {"company": "Acme Roofing", "email": "info@example.com", "phone": "N/A"},
        {"company": "Acme Roofing", "email": "jane@acmeroofing.com", "website": "x"},
    ]
}


class FakeGraph:
    def __init__(self, result):
        self.result = result

    def run(self):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def make_scraper(result, **kwargs):
    return LeadScraper(
        config={"llm": {"model": "fake"}},
        smart_graph_factory=lambda **_: FakeGraph(result),
        search_graph_factory=lambda **_: FakeGraph(result),
        **kwargs,
    )


def test_lead_validation_drops_bad_contacts():
    lead = Lead(email="mailto:Bob@Corp.io", phone="12", first_name="  NA ")
    assert lead.email == "bob@corp.io"
    assert lead.phone is None
    assert lead.first_name is None


def test_parse_leads_handles_content_wrapper_and_junk():
    leads = parse_leads({"content": [{"company": "X"}, "junk", {}]}, "https://x.io")
    assert len(leads) == 1
    assert leads[0].source_url == "https://x.io"


def test_scrape_urls_dedupes_and_merges():
    leads = make_scraper(PAGE_RESULT).scrape_urls(["https://acme.test"])
    assert len(leads) == 1
    jane = leads[0]
    assert jane.email == "jane@acmeroofing.com"
    assert jane.website == "x"  # merged from duplicate
    assert jane.source_url == "https://acme.test"


def test_require_contact_filter():
    result = {"leads": [{"company": "No Contact Inc"}]}
    assert make_scraper(result).scrape_urls(["https://a.test"]) == []
    kept = make_scraper(result, require_contact=False).scrape_urls(["https://a.test"])
    assert len(kept) == 1


def test_failing_site_does_not_break_batch():
    assert make_scraper(RuntimeError("boom")).scrape_urls(["https://a.test"]) == []


def test_search():
    assert len(make_scraper(PAGE_RESULT).search("roofers in Austin")) == 1


def test_csv_has_bloom_headers():
    rows = list(csv.DictReader(io.StringIO(to_csv([Lead(email="a@b.co")], "q4"))))
    assert rows[0]["Email"] == "a@b.co"
    assert rows[0]["Tags"] == "q4"


def test_field_map_override(monkeypatch):
    monkeypatch.setenv("BLOOM_FIELD_MAP", json.dumps({"email": "Email Address"}))
    assert "Email Address" in to_csv([Lead(email="a@b.co")]).splitlines()[0]


@pytest.fixture
def webhook_server():
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.headers.get("Authorization"), json.loads(body)))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/hook", received
    server.shutdown()


def test_webhook_push_per_lead(webhook_server):
    url, received = webhook_server
    leads = [Lead(email="a@b.co"), Lead(email="c@d.co")]
    result = BloomWebhook(url=url, api_key="secret", batch=False).push(leads)
    assert result.sent == 2 and result.failed == 0
    assert received[0][0] == "Bearer secret"
    assert received[1][1]["Email"] == "c@d.co"


def test_webhook_push_batch(webhook_server):
    url, received = webhook_server
    result = BloomWebhook(url=url, batch=True).push([Lead(email="a@b.co")], "hot")
    assert result.sent == 1
    assert received[0][1]["leads"][0]["Tags"] == "hot"


def test_http_api(monkeypatch):
    from fastapi.testclient import TestClient
    from lead_scraper import server

    monkeypatch.setenv("LEAD_SCRAPER_TOKEN", "tok")
    server.app.dependency_overrides[server.get_scraper] = lambda: make_scraper(
        PAGE_RESULT
    )
    client = TestClient(server.app)
    body = {"urls": ["https://acme.test"], "tags": "web"}

    assert client.post("/leads/scrape", json=body).status_code == 401
    ok = client.post(
        "/leads/scrape", json=body, headers={"Authorization": "Bearer tok"}
    )
    assert ok.status_code == 200
    assert ok.json()["count"] == 1
    assert ok.json()["leads"][0]["Company"] == "Acme Roofing"

    bad = client.post("/leads/scrape", json={}, headers={"Authorization": "Bearer tok"})
    assert bad.status_code == 422
    server.app.dependency_overrides.clear()


def test_notes_keep_extra_details():
    lead = Lead(email="a@b.co", notes="Roofing firm", title="Owner", website="acme.co")
    rows = list(csv.DictReader(io.StringIO(to_csv([lead]))))
    assert rows[0]["Notes"] == "Roofing firm | Title: Owner | Website: acme.co"
