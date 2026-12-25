"""Submit public Vertex Seven sitemap URLs to IndexNow after deployment."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

HOST = "vertex-seven.com"
ORIGIN = f"https://{HOST}"
SITEMAP = f"{ORIGIN}/sitemap.xml"
ENDPOINT = "https://api.indexnow.org/indexnow"
BATCH_SIZE = 10_000
TIMEOUT = 15
MAX_SITEMAP_BYTES = 8 * 1024 * 1024
MAX_SITEMAPS = 100
NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
KEY = re.compile(r"[A-Za-z0-9-]{8,128}")
STATUS_HELP = {
    400: "invalid request",
    403: "key verification failed; check the public root key file",
    422: "host, URL or key location did not match",
    429: "rate limited; wait before submitting again",
}


class NoRedirects(HTTPRedirectHandler):
    """Do not send credentials/payload to any redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open(request: Request):
    return build_opener(NoRedirects()).open(request, timeout=TIMEOUT)


def _canonical(url: str) -> str:
    if not url or any(character.isspace() or ord(character) < 32 for character in url):
        raise ValueError("sitemap contains an empty or malformed URL")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.netloc != HOST or not parsed.path.startswith("/")
            or parsed.fragment or "#" in url or "\\" in url):
        raise ValueError("sitemap contains a URL outside the canonical HTTPS host or with a fragment")
    return url


def _sitemap_urls() -> list[str]:
    queue = [SITEMAP]
    visited: set[str] = set()
    urls: dict[str, None] = {}
    while queue:
        address = queue.pop()
        if address in visited:
            continue
        visited.add(address)
        if len(visited) > MAX_SITEMAPS:
            raise ValueError(f"sitemap index exceeds {MAX_SITEMAPS} documents")
        try:
            with _open(Request(address, headers={"Accept": "application/xml,text/xml"})) as response:
                data = response.read(MAX_SITEMAP_BYTES + 1)
        except HTTPError as error:
            raise ValueError(f"sitemap fetch returned HTTP {error.code}") from None
        except (URLError, OSError):
            raise ValueError("could not fetch the sitemap (network error or timeout)") from None
        if len(data) > MAX_SITEMAP_BYTES:
            raise ValueError("sitemap exceeds the supported size")
        # The published sitemap is UTF-8; reject DTDs before parsing.
        try:
            xml = data.decode("utf-8-sig")
            if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.IGNORECASE):
                raise ValueError("sitemap cannot contain DTDs or entities")
            root = ET.fromstring(xml)
        except (ET.ParseError, UnicodeError):
            raise ValueError("sitemap is not valid UTF-8 XML") from None
        if root.tag == NS + "sitemapindex":
            children = [_canonical((entry.findtext(NS + "loc") or "").strip())
                        for entry in root.findall(NS + "sitemap")]
            queue.extend(reversed(children))
        elif root.tag == NS + "urlset":
            for entry in root.findall(NS + "url"):
                urls[_canonical((entry.findtext(NS + "loc") or "").strip())] = None
        else:
            raise ValueError("expected a standard XML sitemap or sitemap index")
    if not urls:
        raise ValueError("sitemap contains no URLs to submit")
    return list(urls)


def _submit(urls: list[str], key: str) -> None:
    for offset in range(0, len(urls), BATCH_SIZE):
        payload = {"host": HOST, "key": key, "keyLocation": f"{ORIGIN}/{key}.txt",
                   "urlList": urls[offset:offset + BATCH_SIZE]}
        request = Request(ENDPOINT, data=json.dumps(payload).encode("utf-8"),
                          headers={"Content-Type": "application/json; charset=utf-8"}, method="POST")
        batch = offset // BATCH_SIZE + 1
        try:
            with _open(request) as response:
                status = response.status
        except HTTPError as error:
            status = error.code
        except (URLError, OSError):
            raise ValueError(f"batch {batch}: network error or timeout; receipt unknown") from None
        if status not in (200, 202):
            raise ValueError(f"batch {batch}: HTTP {status} ({STATUS_HELP.get(status, 'unexpected response')})")
        print(f"Batch {batch}: {len(payload['urlList'])} URLs accepted (HTTP {status}"
              f"{'; key verification pending' if status == 202 else ''}).")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Fetch and validate the sitemap without submitting.")
    parser.add_argument("--base-url", default=ORIGIN, help=f"Canonical site origin (must be {ORIGIN}).")
    parser.add_argument("--from-live-sitemap", action="store_true", help="Kept for compatibility; the live sitemap is always used.")
    parser.add_argument("--key", help="Override INDEXNOW_KEY for this invocation.")
    args = parser.parse_args(argv)
    if args.base_url.rstrip("/") != ORIGIN:
        parser.error(f"the sitemap host must be {ORIGIN}")
    key = (args.key if args.key is not None else os.getenv("INDEXNOW_KEY", os.getenv("V7_INDEXNOW_KEY", ""))).strip()
    if not args.dry_run and not KEY.fullmatch(key):
        print("IndexNow: set INDEXNOW_KEY to the site's valid 8–128 character key.", file=sys.stderr)
        return 1
    try:
        urls = _sitemap_urls()
        if args.dry_run:
            batches = (len(urls) + BATCH_SIZE - 1) // BATCH_SIZE
            print(f"Dry run: {len(urls)} unique canonical URLs in {batches} batch(es); nothing submitted.")
        else:
            _submit(urls, key)
    except ValueError as error:
        print(f"IndexNow: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
