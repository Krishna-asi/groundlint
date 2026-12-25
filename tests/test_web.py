import socket
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest

from conftest import FAQ_HTML, FAQ_URL, make_fetcher, resolve_public
from groundlint.models import LinkStatus
from groundlint.web import html_to_text

URL = "https://site.example/page"


def fetch(response: httpx2.Response | Callable, url: str = URL, **options: object):
    pages = response if callable(response) else {url: response}
    return make_fetcher(pages, **options).fetch(url)


def test_page_text_and_title_are_extracted() -> None:
    result = fetch(httpx2.Response(200, html=FAQ_HTML), FAQ_URL)
    assert result.status is LinkStatus.OK and result.title == "General Python FAQ"
    text = result.document.pages[0].text
    assert "a BBC comedy series from the 1970s" in text
    assert "Index | Modules" not in text and "¶" not in text and "[1]" not in text


@pytest.mark.parametrize(
    ("code", "status"),
    [(404, "broken"), (410, "broken"), (403, "blocked"), (429, "blocked"), (500, "error")],
)
def test_http_status_classification(code: int, status: str) -> None:
    result = fetch(httpx2.Response(code))
    assert result.status.value == status and result.http_status == code


def test_temporary_failures_are_retried_once() -> None:
    calls = []

    def flaky(request: httpx2.Request) -> httpx2.Response:
        calls.append(1)
        return httpx2.Response(503) if len(calls) == 1 else httpx2.Response(200, text="Fine. " * 9)

    assert fetch(flaky).status is LinkStatus.OK and len(calls) == 2


def test_timeouts_and_redirect_loops() -> None:
    def slow(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ReadTimeout("slow", request=request)

    assert "timed out" in fetch(slow).detail
    loop = httpx2.Response(302, headers={"location": URL})
    assert fetch(loop).detail == "too many redirects"


@pytest.mark.parametrize(
    "target",
    ["http://127.0.0.1/admin", "http://169.254.169.254/latest", "http://[::1]/", "file:///etc/x"],
)
def test_redirects_into_private_places_are_refused(target: str) -> None:
    requested = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requested.append(str(request.url))
        return httpx2.Response(302, headers={"location": target})

    result = fetch(handler)
    assert requested == [URL] and result.status in (LinkStatus.SKIPPED, LinkStatus.ERROR)


def test_names_resolving_to_private_addresses_are_not_requested() -> None:
    def internal(host: str, port: int, **kwargs: object) -> list:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", port))]

    result = fetch(httpx2.Response(200), resolver=internal)
    assert result.status is LinkStatus.SKIPPED and "private" in result.detail
    allowed = fetch(httpx2.Response(200, text="ok"), resolver=internal, allow_private=True)
    assert allowed.status is LinkStatus.OK


def test_unknown_domain_is_broken_but_offline_is_skipped() -> None:
    def no_such_host(host: str, port: int, **kwargs: object) -> list:
        if host == "site.example":
            raise socket.gaierror(socket.EAI_NONAME, "unknown")
        return resolve_public(host, port)

    def offline(host: str, port: int, **kwargs: object) -> list:
        raise socket.gaierror(socket.EAI_NONAME, "unknown")

    assert fetch(httpx2.Response(200), resolver=no_such_host).status is LinkStatus.BROKEN
    assert fetch(httpx2.Response(200), resolver=offline).status is LinkStatus.SKIPPED


def test_soft_404_and_javascript_only_pages() -> None:
    for title in ("Page not found", "Not Found", "This page doesn't exist", "Error 404"):
        gone = f"<title>{title}</title><p>Sorry.</p>"
        assert fetch(httpx2.Response(200, html=gone)).status is LinkStatus.BROKEN, title
    essay = "<title>Why the tooth fairy does not exist</title><p>A short essay.</p>"
    assert fetch(httpx2.Response(200, html=essay)).status is LinkStatus.OK
    app = "<title>App</title><div id=root></div><script>render()</script>"
    result = fetch(httpx2.Response(200, html=app))
    assert result.status is LinkStatus.OK and result.document is None
    assert "JavaScript" in result.detail


def test_pdf_and_unreadable_content(make_pdf: Callable[..., Path]) -> None:
    body = make_pdf("Numbers inside a PDF.").read_bytes()
    pdf = fetch(httpx2.Response(200, content=body, headers={"content-type": "application/pdf"}))
    assert pdf.document and pdf.document.kind == "web-pdf"
    assert pdf.document.pages[0].number == 1
    image = fetch(httpx2.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"}))
    assert image.status is LinkStatus.OK and image.document is None
    huge = fetch(httpx2.Response(200, content=body, headers={"content-type": "application/pdf"}),
                 max_bytes=10)  # fmt: skip
    assert huge.document is None and "over" in huge.detail


def test_doi_wording() -> None:
    url = "https://doi.org/10.1/x"
    assert "not registered" in fetch(httpx2.Response(404), url).detail

    def publisher(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "doi.org":
            return httpx2.Response(302, headers={"location": "https://publisher.example/a"})
        return httpx2.Response(403)

    blocked = fetch(publisher, url)
    assert blocked.status is LinkStatus.BLOCKED and "DOI exists" in blocked.detail


def test_fetch_all_reports_each_url_once() -> None:
    seen = []
    fetcher = make_fetcher({URL: httpx2.Response(404)})
    results = fetcher.fetch_all([URL, URL], on_result=seen.append)
    assert list(results) == [URL] and len(seen) == 1


def test_a_page_cited_by_several_files_is_requested_once() -> None:
    requests, seen = [], []

    def page(request: httpx2.Request) -> httpx2.Response:
        requests.append(1)
        return httpx2.Response(404)

    fetcher = make_fetcher(page)
    first = fetcher.fetch_all([URL])
    assert fetcher.fetch_all([URL], on_result=seen.append) == first
    assert len(requests) == 1 and len(seen) == 1  # progress still counts it


def test_broken_markup_does_not_crash() -> None:
    title, text = html_to_text("<title>t</title><p>kept<div <<<>>> </nav></p>")
    assert title == "t" and "kept" in text


@pytest.mark.parametrize(
    "pattern",
    [
        "site.example",
        "https://site.example/*",
        "*.example",
        "site.example/page*",
        "*SITE.EXAMPLE*",
    ],
)
def test_ignore_urls_skips_matching_links_without_requesting_them(pattern: str) -> None:
    requested: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requested.append(str(request.url))
        return httpx2.Response(404)

    result = fetch(handler, URL, ignore_urls=(pattern,))
    assert result.status is LinkStatus.SKIPPED
    assert "--ignore-url" in result.detail
    assert requested == []


def test_ignore_urls_leaves_unmatched_links_checked_and_skips_ignored_redirects() -> None:
    requested: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requested.append(str(request.url))
        if request.url.host == "doi.org":
            return httpx2.Response(302, headers={"location": "https://blocked.example/article"})
        return httpx2.Response(404)

    unmatched = fetch(handler, URL, ignore_urls=("other.example",))
    assert unmatched.status is LinkStatus.BROKEN
    assert requested == [URL]

    requested.clear()
    redirected = fetch(handler, "https://doi.org/10.1/x", ignore_urls=("*blocked.example*",))
    assert redirected.status is LinkStatus.SKIPPED
    assert requested == ["https://doi.org/10.1/x"]
