# Agent Lab site

A static site that shows one recorded run: a landing page, the run, the verdict, a task pack, a list of runs and the
design decisions. It has no server and no sign-in. Every number on a page comes from `src/data/*.json`.

## Run it

```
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

This needs `google-chrome` (headless) and Pillow. It writes the icons, `favicon.ico` and `public/og/home.png` and
`public/og/verdict.png` (1200x627, under 300 KB). Look at each PNG before you publish. Edit the logo in
`brand/logo.svg` and `public/icon.svg`, and the card layout in `brand/og.html`.

## Check before sharing

1. `npm run build`
2. `python3 scripts/check_site.py dist` (exit code 0 means every tag, icon and image is in place, and no file holds a
   local path)
3. Publish the site, then paste a page address into the LinkedIn Post Inspector
   (https://www.linkedin.com/post-inspector/) and press Inspect. LinkedIn caches previews, so inspect again after any
   change to a card or tag.

A pass proves only what the checks test.
