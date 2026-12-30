"""Check handbook figures in the built Pages artifact, not just in Markdown."""
from html.parser import HTMLParser
import os
from pathlib import Path
import re
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "docs/.vitepress/dist"
BASE = os.environ.get("PAGES_BASE", "/").rstrip("/") + "/"

class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = set()
        self.ids = set()
        self.links = set()
        self.has_raw_mermaid = False

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        if attr.get("id"):
            self.ids.add(attr["id"])
        if tag == "a" and attr.get("href"):
            self.links.add(attr["href"])
        css = set(attr.get("class", "").split())
        if css & {"language-mermaid", "lang-mermaid"}:
            self.has_raw_mermaid = True
        if tag == "img" and attr.get("src"):
            self.images.add(unquote(urlsplit(attr["src"]).path))

errors = []
for source in sorted((ROOT / "docs/handbook").rglob("*.md")):
    name = source.relative_to(ROOT / "docs").with_suffix(".html")
    output = DIST / name
    if not output.is_file():
        errors.append(f"{name}: missing built chapter")
        continue
    page = Page()
    page.feed(output.read_text(encoding="utf-8"))
    if page.has_raw_mermaid:
        errors.append(f"{name}: Mermaid is still a code block")
    for asset in re.findall(r"!\[[^\]\n]*\]\((/diagrams/[^)\s]+\.svg)\)", source.read_text(encoding="utf-8")):
        asset = unquote(asset)
        if BASE + asset.lstrip("/") not in page.images:
            errors.append(f"{name}: no rendered image for {asset}")
        try:
            svg = ElementTree.parse(DIST / asset.lstrip("/")).getroot()
            if svg.tag != "{http://www.w3.org/2000/svg}svg" or not list(svg):
                errors.append(f"{asset}: empty or invalid SVG root")
        except (OSError, ElementTree.ParseError) as exc:
            errors.append(f"{asset}: {exc}")

# Resolve real rendered fragments (including Unicode slugs), rather than
# guessing how the Markdown renderer turns headings into anchors.
pages = {}
for output in sorted(DIST.rglob("*.html")):
    page = Page()
    page.feed(output.read_text(encoding="utf-8"))
    pages[output.relative_to(DIST).as_posix()] = page
checked = 0
for name, page in pages.items():
    for href in sorted(page.links):
        url = urlsplit(urljoin("https://rendered.invalid" + BASE + name, href))
        if url.netloc != "rendered.invalid" or not url.fragment or not url.path.startswith(BASE):
            continue
        target = unquote(url.path[len(BASE):])
        if not target or target.endswith("/"):
            target += "index.html"
        elif not target.endswith(".html"):
            target += ".html"
        checked += 1
        if target not in pages or unquote(url.fragment) not in pages[target].ids:
            errors.append(f"{name}: unresolved fragment {href}")
if errors:
    raise SystemExit("\n".join(errors))
print(f"Verified rendered handbook diagrams, Pages base paths, and {checked} local fragment links.")
