#!/usr/bin/env python3
"""Render the icons, favicon and preview cards into public/.

Needs google-chrome (headless), Pillow and `npm install` (for the font). brand/wall.jpg is a still of the home page scene. Card numbers come from src/data/run.json,
the site name from site.config.js. Run from anywhere: python3 brand/render.py

With `blog` it renders only the blog's cards. Titles come from src/blog/posts.js and the drawings from the built index
page, so build first: npm run build && python3 brand/render.py blog && npm run build
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "brand"
PUBLIC = ROOT / "public"
FONT = ROOT / "node_modules/@fontsource-variable/mona-sans/files/mona-sans-latin-standard-normal.woff2"
PETROL = "#062A2E"
MAX_CARD_BYTES = 300 * 1024


def site_name():
    text = (ROOT / "site.config.js").read_text()
    m = re.search(r"name:\s*'([^']+)'", text)
    if not m:
        sys.exit("site.config.js: no name found")
    return m.group(1)


def chrome_shot(html, out, width, height, transparent=False):
    cmd = [
        "google-chrome", "--headless=new", "--no-sandbox", "--disable-gpu",
        "--hide-scrollbars", "--force-device-scale-factor=1",
        # Own profile: never hand off to a Chrome the person already has open.
        f"--user-data-dir={tempfile.mkdtemp(prefix='render-chrome-')}",
        "--virtual-time-budget=8000",
        f"--window-size={width},{height}",
        f"--screenshot={out}",
    ]
    if transparent:
        cmd.append("--default-background-color=00000000")
    cmd.append(html.as_uri())
    subprocess.run(cmd, check=True, capture_output=True, timeout=90)
    # Headless chrome can add a few rows to the window; keep exactly width x height.
    img = Image.open(out)
    if img.size != (width, height):
        img = img.crop((0, 0, width, height))
        img.save(out)


def icon_page(tmp, name, size, logo_scale, background):
    inner = round(size * logo_scale)
    html = tmp / f"{name}.html"
    html.write_text(
        f"<!doctype html><meta charset=utf-8><style>*{{margin:0}}html,body{{width:{size}px;height:{size}px;"
        f"background:{background};overflow:hidden}}body{{display:grid;place-items:center}}"
        f"img{{width:{inner}px;height:{inner}px;display:block}}</style><img src=logo.svg alt=''>"
    )
    return html


def number(n, digits=0):
    return f"{n:.{digits}f}"


def card_values():
    run = json.loads((ROOT / "src/data/run.json").read_text())
    task = json.loads((ROOT / "src/data/task.json").read_text())
    v = run["verdict"]
    if v.get("baseline_ms") is None or v.get("candidate_ms") is None or v.get("gain") is None:
        sys.exit("run.json has no complete verdict; cannot draw the cards")
    return {
        "@NAME@": site_name(),
        "@METRIC@": re.sub(r"_ms$", "", task["check"]["metric"]),
        "@BASE@": number(v["baseline_ms"]),
        "@CAND@": number(v["candidate_ms"]),
        "@GAINPCT@": number(v["gain"] * 100),
    }


def squeeze(path):
    """Keep a card under the size limit by reducing colours if needed."""
    if path.stat().st_size <= MAX_CARD_BYTES:
        return
    img = Image.open(path).convert("RGB").quantize(colors=256)
    img.save(path, optimize=True)
    if path.stat().st_size > MAX_CARD_BYTES:
        sys.exit(f"{path.name} is still over {MAX_CARD_BYTES} bytes")


def blog_cards():
    built = ROOT / "dist/blog/index.html"
    if not built.exists():
        sys.exit("dist/blog/index.html is missing: run npm run build first")
    plates = re.findall(r'<svg class="plate".*?</svg>', built.read_text(), re.S)
    script = "import { POSTS } from './src/blog/posts.js'; console.log(JSON.stringify(POSTS.map((p) => [p.slug, p.title])))"
    out = subprocess.run(["node", "--input-type=module", "-e", script], cwd=ROOT, check=True, capture_output=True, text=True)
    posts = json.loads(out.stdout)
    if len(plates) != len(posts):
        sys.exit(f"{len(plates)} drawings for {len(posts)} posts: build again")
    cards = [("blog", "What building an agent harness taught us", "".join(plates), "all")]
    cards += [(f"blog-{slug}", title.replace("Cloud Run", "Cloud&nbsp;Run"), plate, "") for (slug, title), plate in zip(posts, plates)]
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        shutil.copy(BRAND / "logo.svg", tmp / "logo.svg")
        shutil.copy(FONT, tmp / "mona-sans.woff2")
        for name, title, drawing, css in cards:
            html = (BRAND / "blog-card.html").read_text()
            for token, val in (("@TITLE@", title), ("@NAME@", site_name()), ("@CLASS@", css), ("@PLATES@", drawing)):
                html = html.replace(token, val)
            page = tmp / f"{name}.html"
            page.write_text(html)
            target = PUBLIC / "og" / f"{name}.png"
            chrome_shot(page, target, 1200, 627)
            squeeze(target)
    print(f"rendered {len(cards)} blog cards into", PUBLIC / "og")


def main():
    (PUBLIC / "og").mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        shutil.copy(BRAND / "logo.svg", tmp / "logo.svg")
        shutil.copy(BRAND / "wall.jpg", tmp / "wall.jpg")
        shutil.copy(FONT, tmp / "mona-sans.woff2")

        # Icons: rounded logo on transparent, full-bleed petrol for apple, padded for maskable.
        chrome_shot(icon_page(tmp, "i192", 192, 1.0, "transparent"), PUBLIC / "icon-192.png", 192, 192, True)
        chrome_shot(icon_page(tmp, "i512", 512, 1.0, "transparent"), PUBLIC / "icon-512.png", 512, 512, True)
        chrome_shot(icon_page(tmp, "i180", 180, 1.0, PETROL), PUBLIC / "apple-touch-icon.png", 180, 180)
        # Maskable: logo inside the central 60% safe zone, background filled edge to edge.
        chrome_shot(icon_page(tmp, "m512", 512, 0.6, PETROL), PUBLIC / "icon-maskable-512.png", 512, 512)

        # favicon.ico from sharp renders at 16 and 32 (larger render, downscaled by Pillow).
        chrome_shot(icon_page(tmp, "f64", 64, 1.0, "transparent"), tmp / "f64.png", 64, 64, True)
        big = Image.open(tmp / "f64.png").convert("RGBA")
        big.save(PUBLIC / "favicon.ico", sizes=[(16, 16), (32, 32)])

        # Preview cards.
        values = card_values()
        template = (BRAND / "og.html").read_text()
        for key, out in (("home", "home.png"), ("verdict", "verdict.png")):
            html = template
            for token, val in values.items():
                html = html.replace(token, val)
            # Only the <body> tag; the same text also appears in the CSS selector.
            body_tag = '<body data-card="home">'
            if body_tag not in html:
                sys.exit("brand/og.html: <body data-card=...> tag not found")
            html = html.replace(body_tag, f'<body data-card="{key}">', 1)
            page = tmp / f"og-{key}.html"
            page.write_text(html)
            target = PUBLIC / "og" / out
            chrome_shot(page, target, 1200, 627)
            squeeze(target)

    (PUBLIC / "site.webmanifest").exists() or print("note: public/site.webmanifest is missing")
    print("rendered icons, favicon.ico and og cards into", PUBLIC)


if __name__ == "__main__":
    blog_cards() if sys.argv[1:] == ["blog"] else main()
