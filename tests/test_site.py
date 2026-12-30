"""The project page in docs/ must stay self-contained and point at files that exist."""

import json
import re
from pathlib import Path
from xml.etree import ElementTree

import pytest

DOCS = Path(__file__).resolve().parent.parent / "docs"
URL = "https://krishna-asi.github.io/groundlint/"

# The source distribution ships tests/ without docs/.
if not (DOCS / "index.html").is_file():
    pytest.skip("the project page is not part of this checkout", allow_module_level=True)

PAGE = (DOCS / "index.html").read_text(encoding="utf-8")


def test_local_links_exist() -> None:
    references = re.findall(r'(?:href|src)="([^"]+)"', PAGE)
    local = [r for r in references if not r.startswith(("https://", "#", "data:"))]
    assert local, "the page shows the demo and report images"
    assert [r for r in local if not (DOCS / r).is_file()] == []


def test_anchors_have_targets() -> None:
    ids = set(re.findall(r'id="([^"]+)"', PAGE))
    assert set(re.findall(r'href="#([^"]+)"', PAGE)) <= ids


def test_nothing_is_loaded_from_another_host() -> None:
    loaded = re.findall(r'<(?:img|script|iframe|source)\b[^>]*\bsrc="(https?://[^"]+)"', PAGE)
    assert loaded == []
    assert 'rel="stylesheet"' not in PAGE and "@import" not in PAGE and "url(http" not in PAGE


def test_search_engine_metadata_agrees() -> None:
    assert f'<link rel="canonical" href="{URL}">' in PAGE
    assert f'<meta property="og:url" content="{URL}">' in PAGE
    assert "noindex" not in PAGE
    data = json.loads(PAGE.split('<script type="application/ld+json">')[1].split("</script>")[0])
    assert data["url"] == URL
    sitemap = ElementTree.parse(DOCS / "sitemap.xml")
    namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    assert [loc.text for loc in sitemap.iter(f"{namespace}loc")] == [URL]
