#!/usr/bin/env python3
"""Check a built site before sharing it.

Usage: check_site.py <dist>
Exits 1 with one line per problem. Warns (without failing) when the site URL is a placeholder.
"""
import json
import struct
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

PAGES = ["index.html", "runs/index.html", "run/index.html", "verdict/index.html",
         "task-pack/index.html", "decisions/index.html",
         "how-it-works/index.html", "threat-model/index.html", "blog/index.html",
         "blog/graded-apart/index.html",
         "blog/nine-runs/index.html",
         "blog/two-doors/index.html",
         "blog/stop-before-the-call/index.html",
         "blog/killed-and-resumed/index.html",
         "blog/one-job-two-permissions/index.html"]
OG_PROPS = ["og:title", "og:type", "og:description", "og:url", "og:image",
            "og:image:width", "og:image:height", "og:image:alt"]
ICONS = {"favicon.ico": None, "icon.svg": None, "apple-touch-icon.png": (180, 180),
         "icon-192.png": (192, 192), "icon-512.png": (512, 512),
         "icon-maskable-512.png": (512, 512)}
BANNED = ["/home/", "/tmp/", "%SITE_", "base_url"]
CARD_SIZE = (1200, 627)


class Head(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title, self.meta, self.links = None, {}, {}
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "title":
            self._in_title = True
            self.title = ""
        elif tag == "meta":
            key = a.get("property") or a.get("name")
            if key:
                self.meta[key] = a.get("content") or ""
        elif tag == "link" and a.get("rel"):
            self.links[a["rel"]] = a.get("href") or ""

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def png_size(path):
    head = path.read_bytes()[:24]
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def check_page(dist, rel, problems, urls):
    path = dist / rel
    if not path.is_file():
        problems.append(f"{rel}: page is missing")
        return
    head = Head()
    head.feed(path.read_text(encoding="utf-8", errors="replace"))
    if not (head.title or "").strip():
        problems.append(f"{rel}: no <title>")
    for name in ["description", "twitter:card"] + OG_PROPS:
        if not head.meta.get(name, "").strip():
            problems.append(f"{rel}: missing meta {name}")
    if not head.links.get("canonical", "").strip():
        problems.append(f"{rel}: missing canonical link")
    image = head.meta.get("og:image", "")
    if rel.startswith("blog/"):  # the blog's heads are filled in by the build, so check what came out
        folder = rel.removesuffix("/index.html")
        wants = {"og:type": "website" if folder == "blog" else "article"}
        for prop in ("og:image", "twitter:image"):
            wants[prop] = f"/og/{folder.replace('/', '-')}.png"
        for prop, want in wants.items():
            if not head.meta.get(prop, "").endswith(want):
                problems.append(f"{rel}: {prop} is {head.meta.get(prop)}, expected {want}")
    if image:
        parsed = urlparse(image)
        if not (parsed.scheme in ("http", "https") and parsed.netloc):
            problems.append(f"{rel}: og:image is not an absolute URL ({image})")
        else:
            urls.add(f"{parsed.scheme}://{parsed.netloc}")
            card = dist / parsed.path.lstrip("/")
            if not card.is_file():
                problems.append(f"{rel}: og:image file is missing in dist ({parsed.path})")
            elif png_size(card) != CARD_SIZE:
                problems.append(f"{rel}: og:image must be a {CARD_SIZE[0]}x{CARD_SIZE[1]} PNG ({parsed.path})")
    for prop, want in (("og:image:width", CARD_SIZE[0]), ("og:image:height", CARD_SIZE[1])):
        val = head.meta.get(prop, "")
        if val and val != str(want):
            problems.append(f"{rel}: {prop} is {val}, expected {want}")


def check_files(dist, problems):
    for name, size in ICONS.items():
        path = dist / name
        if not path.is_file():
            problems.append(f"{name}: missing")
        elif size and name.endswith(".png") and png_size(path) != size:
            problems.append(f"{name}: must be a {size[0]}x{size[1]} PNG")
    manifest = dist / "site.webmanifest"
    if not manifest.is_file():
        problems.append("site.webmanifest: missing")
    else:
        try:
            json.loads(manifest.read_text(encoding="utf-8"))
        except ValueError as err:
            problems.append(f"site.webmanifest: does not parse ({err})")
    if not (dist / "request-path.patch").is_file():
        problems.append("request-path.patch: missing")


def check_banned(dist, problems):
    for path in sorted(p for p in dist.rglob("*") if p.is_file()):
        data = path.read_bytes()
        for word in BANNED:
            if word.encode() in data:
                problems.append(f"{path.relative_to(dist)}: contains {word!r}")


def main(argv):
    if len(argv) != 2:
        raise SystemExit("usage: check_site.py <dist>")
    dist = Path(argv[1])
    if not dist.is_dir():
        print(f"{dist}: not a folder")
        return 1
    problems, urls = [], set()
    for rel in PAGES:
        check_page(dist, rel, problems, urls)
    check_files(dist, problems)
    check_banned(dist, problems)
    if any("example.invalid" in u for u in urls):
        print("warning: the site URL is example.invalid; set the real one in site.config.js before sharing")
    for line in problems:
        print(line)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
