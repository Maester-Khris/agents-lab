# Agent Lab site

A static site that shows one recorded run: a landing page, the run, the verdict, a task pack, a list of runs and the
design decisions, plus how a run works, the threat model and an engineering blog. It has no server and no sign-in. Every number about a
recorded run comes from `src/data/*.json`. The two Cloud Run results on `/how-it-works/` are typed in from
`docs/decisions.md`.

## How it is built

- One HTML file per page. `src/entries/` starts a page, `src/pages/` holds it. To add a page: a folder with an
  `index.html`, an entry, a page, and a line in `PAGES` in `vite.config.js` and in `scripts/check_site.py`.
- The build also renders each page to HTML, so the text is there before, and without, JavaScript.
- `src/scene/glass.js` is the 3D wall on the home page (three.js). It loads after the text, only there. Without WebGL
  a CSS version stays in its place; with reduced motion it draws one still frame.
- `src/components/Sealed.jsx` wraps anything the agents are never shown. "View as: Agent" in the top bar puts a plate of
  ribbed glass over it on every page. Wrap only the value, and leave its label outside, so the page still reads. It is a demonstration, not a secret: the text is in
  the page.
- Colours, type and the four grounds (`on-glass`, `on-paper`, `on-petrol`, `on-deep`) are in `src/styles/base.css`.
  Orange is an accent, never a ground. Fonts are bundled from npm, so no page calls another host.

## The blog

- `src/blog/posts.js` lists the posts: title, summary, description, tags. The index, the page heads and the preview cards
  all read it. The order there is the order on the page.
- To add a post: an entry in `posts.js`, `blog/<slug>/index.html` and `src/entries/blog/<Page>.jsx` (copy another post's),
  the text in `src/pages/blog/<Page>.jsx`, a drawing in `src/components/BlogPlates.jsx`, and a line in `PAGES` in
  `scripts/check_site.py`. Then draw its card: `npm run build && python3 brand/render.py blog && npm run build`.
- A claim goes in `<Claim by={<Receipt …/>}>`, which puts its source beside it. Code shown in a post is in
  `src/blog/excerpts.js`, copied line for line from the repo; `…` on a line of its own marks a cut.
- `node scripts/check_blog.mjs` fails if a quoted line or a named file is no longer in the repo. It does not read the
  prose, so after a change to the harness read the posts again.

## Run it

```
npm install        # once
npm run dev        # local dev server
npm run build      # writes dist/
npm run preview    # serves dist/ locally
```

## Set the site URL

Open `site.config.js` and replace `https://example.invalid` with the address where the site will be served, with no
trailing slash. The build copies it into the canonical, `og:url` and `og:image` tags. Then rebuild. While it still says
`example.invalid`, `scripts/check_site.py` prints a warning, because preview cards need an absolute public address.

## Refresh the data

```
python3 scripts/export_run.py <m1-dir> <task.json>
```

This rewrites `src/data/run.json`, `runs.json`, `task.json` and `public/request-path.patch` from the run records. It
copies only an allow-list of fields and stops if an output contains a local path.

After new data, redraw the icons and the two preview cards, since their numbers come from `run.json`:

```
python3 brand/render.py
```

This needs `npm install`, `google-chrome` (headless) and Pillow. It writes the icons, `favicon.ico` and `public/og/home.png` and
`public/og/verdict.png` (1200x627, under 300 KB). Look at each PNG before you publish. Edit the logo in
`brand/logo.svg` and `public/icon.svg`, and the card layout in
`brand/og.html`. `brand/wall.jpg` is a still of the home page scene.

## Check before sharing

1. `node scripts/check_blog.mjs`, then `npm run build`
2. `python3 scripts/check_site.py dist` (exit code 0 means every tag, icon and image is in place, and no file holds a
   local path)
3. Publish the site, then paste a page address into the LinkedIn Post Inspector
   (https://www.linkedin.com/post-inspector/) and press Inspect. LinkedIn caches previews, so inspect again after any
   change to a card or tag.

A pass proves only what the checks test.
