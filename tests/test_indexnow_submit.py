"""Exercise the IndexNow CLI with a fake sitemap/HTTP endpoint."""
import importlib.util
import io
import json
from pathlib import Path
from urllib.error import HTTPError

spec = importlib.util.spec_from_file_location("submit_indexnow", Path(__file__).parents[1] / "scripts/submit_indexnow.py")
indexnow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(indexnow)


class Response(io.BytesIO):
    def __init__(self, text="", status=200):
        super().__init__(text.encode())
        self.status = status


def sitemap(*urls):
    return '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(
        f"<url><loc>{url}</loc></url>" for url in urls
    ) + "</urlset>"


def test_dry_run_fetches_index_and_deduplicates_without_key(monkeypatch, capsys):
    monkeypatch.delenv("INDEXNOW_KEY", raising=False)
    child = f"{indexnow.ORIGIN}/nested.xml"
    page = f"{indexnow.ORIGIN}/services"
    fixture = {
        indexnow.SITEMAP: ('<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                           f"<sitemap><loc>{child}</loc></sitemap></sitemapindex>"),
        child: sitemap(page, page),
    }

    def get(request):
        assert request.get_method() == "GET"
        return Response(fixture[request.full_url])

    monkeypatch.setattr(indexnow, "_open", get)
    assert indexnow.main(["--dry-run"]) == 0
    assert "1 unique canonical URLs" in capsys.readouterr().out


def test_submission_batches_and_root_key_location(monkeypatch, capsys):
    monkeypatch.setenv("INDEXNOW_KEY", "example-test-key")
    seen = []
    urls = [f"{indexnow.ORIGIN}/page/{i}" for i in range(10_001)]

    def http(request):
        if request.get_method() == "GET":
            assert request.full_url == indexnow.SITEMAP
            return Response(sitemap(*urls, urls[0]))
        assert request.full_url == "https://api.indexnow.org/indexnow"
        seen.append(json.loads(request.data))
        return Response(status=202 if len(seen) == 1 else 200)

    monkeypatch.setattr(indexnow, "_open", http)
    assert indexnow.main([]) == 0
    assert [len(batch["urlList"]) for batch in seen] == [10_000, 1]
    assert seen[0]["urlList"] + seen[1]["urlList"] == urls
    assert seen[0]["host"] == indexnow.HOST
    assert seen[0]["keyLocation"] == f"{indexnow.ORIGIN}/example-test-key.txt"
    assert "verification pending" in capsys.readouterr().out


def test_off_host_avoids_any_post(monkeypatch, capsys):
    monkeypatch.setenv("INDEXNOW_KEY", "example-test-key")

    def get(request):
        assert request.get_method() == "GET"
        return Response(sitemap(f"{indexnow.ORIGIN}/good", "https://www.vertex-seven.com/wrong"))

    monkeypatch.setattr(indexnow, "_open", get)
    assert indexnow.main([]) == 1
    assert "canonical HTTPS host" in capsys.readouterr().err


def test_rejected_batch_stops_and_reports_without_key(monkeypatch, capsys):
    monkeypatch.setenv("INDEXNOW_KEY", "example-test-key")

    def http(request):
        if request.get_method() == "GET":
            return Response(sitemap(f"{indexnow.ORIGIN}/one", f"{indexnow.ORIGIN}/two"))
        raise HTTPError(request.full_url, 429, "do not echo provider responses", {}, None)

    monkeypatch.setattr(indexnow, "BATCH_SIZE", 1)
    monkeypatch.setattr(indexnow, "_open", http)
    assert indexnow.main([]) == 1
    err = capsys.readouterr().err
    assert "batch 1: HTTP 429" in err
    assert "example-test-key" not in err
