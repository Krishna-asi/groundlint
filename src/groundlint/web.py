"""Check cited URLs and extract the text of the pages behind them.

The URLs come from untrusted AI output, so requests to private or local addresses
are refused unless the user explicitly allows them.
"""

from __future__ import annotations

import codecs
import ipaddress
import re
import socket
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from fnmatch import fnmatchcase
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit
from urllib.request import getproxies

import httpx2

from . import __version__
from .htmltext import html_to_text
from .models import LinkResult, LinkStatus, Page, SourceDoc
from .sources import SourceError, pdf_pages, reflow
from .textutil import clean_text, collapse

USER_AGENT = (
    f"Mozilla/5.0 (compatible; groundlint/{__version__}; +https://pypi.org/project/groundlint/)"
)
_ACCEPT = "text/html,application/xhtml+xml,application/pdf,text/plain;q=0.9,*/*;q=0.8"
_MAX_REDIRECTS = 10
_RETRY_STATUS = frozenset({429, 502, 503, 504})
_REFUSED_STATUS = frozenset({401, 403, 407, 429, 451, 999})
_DOI_HOSTS = frozenset({"doi.org", "dx.doi.org"})
# Resolving none of these means the machine is offline, not that a link is dead.
_PROBE_HOSTS = ("example.com", "cloudflare.com", "google.com")
_TEMPORARY_DNS_ERRORS = frozenset({getattr(socket, "EAI_AGAIN", -3), 11002})

# Titles of "not found" pages served with status 200. The phrase must be about a page,
# so that an article called "Why the tooth fairy does not exist" is not one.
_SOFT_404 = re.compile(
    r"\b404\b|^\s*not found\s*$|page (?:was )?not found|"
    r"\b(?:page|article|post|content|file|resource|product)\b.{0,30}?"
    r"(?:(?:can(?:no|[’'])t|could not) be found|does(?:n[’']t| not) exist|"
    r"no longer (?:available|exists))",
    re.IGNORECASE,
)
_CHALLENGE_TITLES = frozenset(
    {"just a moment...", "attention required! | cloudflare", "access denied", "are you a robot?"}
)
_LOOKS_HTML = re.compile(r"\s*<(?:!doctype html|html)", re.IGNORECASE)


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


def _private(url: str) -> LinkResult:
    detail = "private or local address, not requested (--allow-private-urls to check it)"
    return LinkResult(url, LinkStatus.SKIPPED, detail)


def _matches_ignore_pattern(url: str, pattern: str) -> bool:
    """Match a URL against a glob pattern (``*``, ``?``, ``[...]``) or substring."""
    pat = pattern.strip().lower()
    if not pat:
        return False
    lowered = url.lower()
    if any(ch in pat for ch in "*?["):
        if fnmatchcase(lowered, pat):
            return True
        if "://" not in pat:
            if "/" not in pat:
                return fnmatchcase(_host(url), pat)
            return fnmatchcase(lowered.split("://", 1)[-1], pat)
        return False
    return pat in lowered


def _charset(content_type: str, body: bytes) -> str:
    match = re.search(r"charset=[\"']?([\w.:-]+)", content_type, re.IGNORECASE)
    name = match[1] if match else ""
    if not name:
        meta = re.search(rb"<meta[^>]+charset=[\"']?([\w.:-]+)", body[:4096], re.IGNORECASE)
        name = meta[1].decode("ascii") if meta else "utf-8"
    try:
        codecs.lookup(name)
    except LookupError:
        return "utf-8"
    return name


class Fetcher:
    """Fetch cited pages concurrently. ``fetch`` never raises."""

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        max_bytes: int = 8_000_000,
        allow_private: bool = False,
        ignore_urls: Iterable[str] = (),
        transport: httpx2.BaseTransport | None = None,
        resolver: Callable[..., Any] = socket.getaddrinfo,
        max_workers: int = 8,
        retry_delay: float = 1.0,
    ):
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.allow_private = allow_private
        self.ignore_urls = tuple(p.strip() for p in ignore_urls if p.strip())
        self.max_workers = max_workers
        self.retry_delay = retry_delay
        self._resolver = resolver
        # Behind a proxy the proxy resolves names, so local DNS checks would mislead.
        self._proxied = transport is None and bool({"http", "https"} & getproxies().keys())
        self._client = httpx2.Client(
            transport=transport,
            timeout=timeout,
            follow_redirects=False,  # every hop is checked before it is requested
            headers={"User-Agent": USER_AGENT, "Accept": _ACCEPT, "Accept-Language": "en"},
        )
        self._offline: bool | None = None
        self._lock = threading.Lock()
        self._seen: dict[str, LinkResult] = {}

    def __enter__(self) -> Fetcher:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self._client.close()

    def fetch_all(
        self, urls: Iterable[str], on_result: Callable[[LinkResult], None] | None = None
    ) -> dict[str, LinkResult]:
        unique = list(dict.fromkeys(urls))
        # Several files often cite the same page: ask for it once per run.
        results = {url: self._seen[url] for url in unique if url in self._seen}
        if on_result:
            for result in results.values():
                on_result(result)
        pending = [url for url in unique if url not in results]
        if pending:
            pool = ThreadPoolExecutor(max_workers=min(self.max_workers, len(pending)))
            try:
                futures = {pool.submit(self.fetch, url): url for url in pending}
                for future in as_completed(futures):
                    url, result = futures[future], future.result()
                    results[url] = self._seen[url] = result
                    if on_result:
                        on_result(result)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)  # stay responsive to Ctrl+C
        return {url: results[url] for url in unique}

    def fetch(self, url: str) -> LinkResult:
        try:
            result, retry = self._attempt(url)
            if retry:
                time.sleep(self.retry_delay)
                result, _ = self._attempt(url)
        except Exception as exc:  # one odd page must never take down the whole run
            detail = f"could not be checked ({type(exc).__name__})"
            return LinkResult(url, LinkStatus.ERROR, detail)
        return result

    def _ignored(self, url: str, target: str) -> LinkResult | None:
        for pattern in self.ignore_urls:
            if _matches_ignore_pattern(target, pattern):
                return LinkResult(url, LinkStatus.SKIPPED, f"matched --ignore-url ({pattern})")
        return None

    def _attempt(self, url: str) -> tuple[LinkResult, bool]:
        """One try at a URL. The flag says whether a retry is worthwhile."""
        current = url
        deadline = time.monotonic() + self.timeout * 4
        try:
            for _ in range(_MAX_REDIRECTS + 1):
                ignored = self._ignored(url, current)
                if ignored:
                    return ignored, False
                refused = self._precheck(url, current)
                if refused:
                    return refused, False
                with self._client.stream("GET", current) as response:
                    if not self._peer_allowed(response):
                        return _private(url), False
                    if response.has_redirect_location:
                        current = str(response.url.join(response.headers["location"]))
                        continue
                    if response.status_code >= 400:
                        failure = self._failure(url, current, response)
                        return failure, response.status_code in _RETRY_STATUS
                    body, truncated = self._read(response, deadline)
                    return self._page(url, current, response, body, truncated), False
            return LinkResult(url, LinkStatus.ERROR, "too many redirects"), False
        except httpx2.TimeoutException:
            detail = f"timed out after {self.timeout:g}s"
            return LinkResult(url, LinkStatus.ERROR, detail), True
        except httpx2.InvalidURL:
            return LinkResult(url, LinkStatus.BROKEN, "malformed URL"), False
        except httpx2.TransportError as exc:
            if not self._proxied and self._is_offline():
                return LinkResult(url, LinkStatus.SKIPPED, "you appear to be offline"), False
            detail = f"connection failed: {collapse(str(exc))[:120] or type(exc).__name__}"
            return LinkResult(url, LinkStatus.ERROR, detail), False
        except httpx2.HTTPError as exc:
            detail = f"request failed ({type(exc).__name__})"
            return LinkResult(url, LinkStatus.ERROR, detail), False

    def _precheck(self, url: str, current: str) -> LinkResult | None:
        """Refuse bad schemes, unknown domains and private addresses before connecting."""
        malformed = LinkResult(url, LinkStatus.BROKEN, "malformed URL")
        try:
            parts = urlsplit(current)
            host, port = parts.hostname, parts.port
        except ValueError:
            return malformed
        if parts.scheme not in ("http", "https") or not host:
            if current != url:
                return LinkResult(url, LinkStatus.ERROR, "redirects to an unsupported address")
            return malformed
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            return None if self.allow_private or _is_public(host) else _private(url)
        if self._proxied:
            return None
        try:
            addresses = self._resolver(
                host, port or (443 if parts.scheme == "https" else 80), proto=socket.IPPROTO_TCP
            )
        except socket.gaierror as exc:
            if self._is_offline():
                return LinkResult(url, LinkStatus.SKIPPED, "you appear to be offline")
            if exc.errno in _TEMPORARY_DNS_ERRORS:
                return LinkResult(url, LinkStatus.ERROR, "DNS lookup failed temporarily")
            return LinkResult(url, LinkStatus.BROKEN, "the domain does not exist")
        except (UnicodeError, ValueError):
            return malformed
        if not self.allow_private and not all(_is_public(info[4][0]) for info in addresses):
            return _private(url)
        return None

    def _peer_allowed(self, response: httpx2.Response) -> bool:
        """Re-check the address actually connected to (guards against DNS rebinding)."""
        if self.allow_private or self._proxied:
            return True
        stream = response.extensions.get("network_stream")
        address = stream.get_extra_info("server_addr") if stream else None
        return not address or _is_public(address[0])

    def _is_offline(self) -> bool:
        with self._lock:
            if self._offline is None:
                self._offline = not any(self._resolves(host) for host in _PROBE_HOSTS)
            return self._offline

    def _resolves(self, host: str) -> bool:
        try:
            return bool(self._resolver(host, 443, proto=socket.IPPROTO_TCP))
        except OSError:
            return False

    def _failure(self, url: str, current: str, response: httpx2.Response) -> LinkResult:
        code = response.status_code
        described = f"HTTP {code} {response.reason_phrase}".strip()
        doi = _host(url) in _DOI_HOSTS
        at_resolver = _host(current) in _DOI_HOSTS
        if code in (404, 410):
            status, detail = LinkStatus.BROKEN, described
            if doi and at_resolver:
                detail = f"this DOI is not registered ({described})"
        elif code in _REFUSED_STATUS:
            status = LinkStatus.BLOCKED
            detail = f"the site refused automated access ({described})"
            if doi and not at_resolver:
                detail = f"the DOI exists, but the publisher refused automated access ({described})"
        else:
            status, detail = LinkStatus.ERROR, described
        return LinkResult(url, status, detail, code, current)

    def _read(self, response: httpx2.Response, deadline: float) -> tuple[bytes, bool]:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size > self.max_bytes:
                return b"".join(chunks)[: self.max_bytes], True
            if time.monotonic() > deadline:
                return b"".join(chunks), True
        return b"".join(chunks), False

    def _page(
        self, url: str, final: str, response: httpx2.Response, body: bytes, truncated: bool
    ) -> LinkResult:
        result = LinkResult(url, LinkStatus.OK, http_status=response.status_code, final_url=final)
        header = response.headers.get("content-type", "")
        kind = header.split(";")[0].strip().lower()

        if body.startswith(b"%PDF") or kind == "application/pdf":
            if truncated:
                result.detail = f"reachable, but the PDF is over {self.max_bytes // 1_000_000} MB"
                return result
            try:
                pages = pdf_pages(body)
            except SourceError as exc:
                result.detail = f"reachable, but unreadable: {exc}"
                return result
            result.document = SourceDoc(url, "web-pdf", pages, url=final)
            return result

        if kind and not (kind.startswith("text/") or kind.endswith(("json", "xml"))):
            result.detail = f"reachable, but {kind} content cannot be read"
            return result
        content = body.decode(_charset(header, body), errors="replace")
        is_html = "html" in kind or bool(_LOOKS_HTML.match(content))
        title, text = html_to_text(content) if is_html else ("", reflow(content))
        text = clean_text(text).strip()
        result.title = collapse(clean_text(title))

        if len(text) < 3000 and _SOFT_404.search(result.title):
            result.status = LinkStatus.BROKEN
            result.detail = f"the page says it was not found (“{result.title[:80]}”)"
        elif len(text) < 3000 and result.title.lower() in _CHALLENGE_TITLES:
            result.status = LinkStatus.BLOCKED
            result.detail = "the site served a bot-protection page"
        elif not text or (is_html and len(text) < 200):
            result.detail = "reachable, but almost no text could be read (JavaScript-only page?)"
        else:
            result.document = SourceDoc(url, "web", [Page(text)], url=final, title=result.title)
        return result
