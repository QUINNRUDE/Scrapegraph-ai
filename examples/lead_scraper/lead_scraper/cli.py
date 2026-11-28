"""Command line entry point.

python -m lead_scraper --query "dentists in Austin TX" --out leads.csv
python -m lead_scraper --urls https://acme.com/team https://foo.io/contact --push
python -m lead_scraper --url-file sites.txt --format json --tags "q4,cold"
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

from .bloom import BloomWebhook, to_csv, to_json
from .scraper import LeadScraper, dedupe


def main(argv=None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Scrape leads for Bloom AI")
    parser.add_argument("--urls", nargs="*", default=[], help="Pages to scrape")
    parser.add_argument("--url-file", help="Text file, one URL per line")
    parser.add_argument("--query", help='Web search, e.g. "law firms in Miami"')
    parser.add_argument("--max-results", type=int, default=5)
    parser.add_argument("--instructions", default="", help="Extra targeting")
    parser.add_argument("--tags", default="", help="Tags for each lead in Bloom")
    parser.add_argument("--format", choices=["csv", "json"], default="csv")
    parser.add_argument("--out", help="Write to this file (default: stdout)")
    parser.add_argument("--push", action="store_true", help="POST to Bloom webhook")
    parser.add_argument(
        "--keep-no-contact",
        action="store_true",
        help="Keep leads that have no email, phone or LinkedIn",
    )
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)

    urls = list(args.urls)
    if args.url_file:
        urls += Path(args.url_file).read_text().split()
    if not urls and not args.query:
        parser.error("give --urls, --url-file or --query")

    scraper = LeadScraper(
        require_contact=not args.keep_no_contact, max_workers=args.workers
    )
    leads = []
    if urls:
        leads += scraper.scrape_urls(urls, args.instructions)
    if args.query:
        query = f"{args.query}. {args.instructions}".strip(". ")
        leads += scraper.search(query, args.max_results)
    leads = dedupe(leads)

    output = (
        to_csv(leads, args.tags) if args.format == "csv" else to_json(leads, args.tags)
    )
    if args.out:
        Path(args.out).write_text(output)
        print(f"Wrote {len(leads)} leads to {args.out}", file=sys.stderr)
    else:
        sys.stdout.write(output)

    if args.push:
        result = BloomWebhook().push(leads, args.tags)
        print(f"Pushed {result.sent} to Bloom, {result.failed} failed", file=sys.stderr)
        for error in result.errors:
            print(f"  {error}", file=sys.stderr)
        if result.failed:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
