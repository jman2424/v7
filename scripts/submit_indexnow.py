"""Submit public Vertex Seven sitemap URLs to IndexNow after deployment."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from service.public_agentic import INDEXNOW_KEY_RE, active_indexnow_key, sitemap_entries  # noqa: E402

DEFAULT_ENDPOINT = "https://api.indexnow.org/indexnow"
DEFAULT_BASE_URL = "https://vertex-seven.com"


def _validate_https_url(url: str, label: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"{label} must be a valid https:// URL")
    return url.rstrip("/")


def fetch_sitemap_urls(sitemap_url: str, *, timeout: int = 15) -> list[str]:
    """Fetch and parse <loc> entries from a live HTTPS sitemap XML endpoint."""
    parsed = urlsplit(sitemap_url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("sitemap_url must be a valid https:// URL")
    req = Request(sitemap_url, headers={"User-Agent": "V7-IndexNow-Submitter/1.0"})
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310
        xml_bytes = resp.read()
    tree = ElementTree.fromstring(xml_bytes)
    return [el.text.strip() for el in tree.findall("{*}url/{*}loc") if el.text and el.text.strip()]


def build_indexnow_payload(
    base_url: str,
    *,
    key: str | None = None,
    urls: list[str] | None = None,
) -> dict[str, Any]:
    """Construct the IndexNow JSON payload for the configured site origin."""
    origin = _validate_https_url(base_url, "base_url")
    host = urlsplit(origin).hostname
    if not host:
        raise ValueError("base_url must include a hostname")

    resolved_key = (key if key is not None else active_indexnow_key(origin)).strip()
    if not resolved_key or not INDEXNOW_KEY_RE.fullmatch(resolved_key):
        raise ValueError("IndexNow key must be 8-128 alphanumeric or hyphen characters")

    url_list = list(urls) if urls is not None else [entry["loc"] for entry in sitemap_entries(origin)]
    if not url_list:
        raise ValueError("No URLs to submit to IndexNow")

    return {
        "host": host,
        "key": resolved_key,
        "keyLocation": f"{origin}/{resolved_key}.txt",
        "urlList": url_list,
    }


def submit_payload(
    payload: dict[str, Any],
    *,
    endpoint: str = DEFAULT_ENDPOINT,
    timeout: int = 15,
) -> tuple[int, str]:
    """POST the IndexNow JSON payload to the IndexNow API endpoint."""
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("endpoint must be a valid https:// URL")
    body = json.dumps(payload).encode("utf-8")
    req = Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "V7-IndexNow-Submitter/1.0",
        },
    )
    with urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return int(resp.status), resp.read().decode("utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Submit public Vertex Seven URLs to IndexNow.")
    parser.add_argument(
        "--base-url",
        default=os.getenv("BASE_URL", DEFAULT_BASE_URL) or DEFAULT_BASE_URL,
        help="Public HTTPS origin (defaults to BASE_URL or https://vertex-seven.com).",
    )
    parser.add_argument(
        "--key",
        default=os.getenv("V7_INDEXNOW_KEY", ""),
        help="IndexNow key (defaults to V7_INDEXNOW_KEY or deterministic origin key).",
    )
    parser.add_argument(
        "--endpoint",
        default=DEFAULT_ENDPOINT,
        help="IndexNow submission endpoint.",
    )
    parser.add_argument(
        "--from-live-sitemap",
        action="store_true",
        help="Fetch URLs from <base-url>/sitemap.xml instead of local sitemap entries.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the IndexNow JSON payload without sending an HTTP request.",
    )
    args = parser.parse_args(argv)

    origin = _validate_https_url(args.base_url, "base_url")
    urls = fetch_sitemap_urls(f"{origin}/sitemap.xml") if args.from_live_sitemap else None
    payload = build_indexnow_payload(origin, key=args.key or None, urls=urls)

    if args.dry_run:
        print(json.dumps(payload, indent=2))
        return 0

    try:
        status, response_body = submit_payload(payload, endpoint=args.endpoint)
    except HTTPError as exc:
        print(f"IndexNow HTTP error: {exc.code} {exc.reason}", file=sys.stderr)
        return 1
    except URLError as exc:
        print(f"IndexNow network error: {exc.reason}", file=sys.stderr)
        return 1

    print(f"IndexNow submitted {len(payload['urlList'])} URLs -> HTTP {status}")
    if response_body.strip():
        print(response_body.strip())
    return 0 if status in {200, 202} else 1


if __name__ == "__main__":
    raise SystemExit(main())
