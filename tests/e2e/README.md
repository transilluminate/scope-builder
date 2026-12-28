# Browser tests

`run.mjs` opens a built page in headless Chrome and walks through it the way a user would. It talks to Chrome over the DevTools Protocol using Node's built-in `fetch` and `WebSocket`, so it needs Node 22 or later and no npm packages.

```sh
python3 build.py                                  # builds dist/krft/index.html
node tests/e2e/run.mjs                            # tests dist/krft/index.html
node tests/e2e/run.mjs local/dist/krft/index.html # the local workshop build, with the full AI export
node tests/e2e/run.mjs --only matrix,builder      # some tests only
```

- **Chrome**: set `CHROME_BIN` to a Chrome or chrome-headless-shell binary. Without it the runner uses Playwright's cached headless shell at `~/Library/Caches/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-mac-arm64/chrome-headless-shell`.
- **Server**: the folder above the trust page (e.g. `dist/`) is served on a random local port, so `../icons`, `about.html`, `legal.html` and browser storage behave as on the site.
- **Isolation**: each test gets a fresh browser context, so no test sees another's draft or matrix edits.
- **Output**: one PASS/FAIL line per check and a summary. Screenshots and downloads go to a new temp folder, printed at the start and end. The exit code is 1 if any check fails, 2 if the page or Chrome can't be found.

## What's covered

| Test | Checks |
|---|---|
| `journeys` | Fresh start in Build; the draft (decisions, profession, profiles, restriction notes) survives a refresh and trips to About and Legal; Document details persist; the Check link carries the profiles; Start over; opening, pasting and leaving a shared scope link; a bad paste; Edit a copy |
| `builder` | Nothing ticked by default; step numbering; "Everything here is reviewed"; the All medicines chip; Show the medicines keeps the steps; no horizontal scroll at phone width |
| `suggestions` | Profile ticks pre-fill Include; suggested levels pre-fill and are marked; your own choice and emptied rows survive unticking and reticking a profile; unticking removes untouched suggestions; blocked rows are never pre-filled; Exceptional profile pre-fills; the matrix shows the suggestion letter |
| `group-titles` | A clinical area's title doesn't move when it opens, at three widths; no training levels among the areas |
| `formulary` | Badges say only "On formulary" or "Not found on formulary", or give the name where it differs; no links to the formulary; the page holds nothing more; Sources explains it |
| `matrix` | Opens from the menu; columns and rows; formulary pills; boxes in a row line up; tap to add and take out; the Changed filter; edits survive a refresh and don't touch the draft; a new column copied from Core; group fill; no horizontal scroll at phone width; CSV download; remove column; Undo |
| `matrix-cycle` | One cell cycles ✓ → S → E → out → ✓, and a suggestion survives a reload |
| `ai-one-liners` | Builds with AI summaries: popovers open, are marked as not checked by a clinician, credit and link a source or say there is none, aren't clipped at desktop or phone width in dark mode (builder and matrix, near the bottom of the screen), close on an outside click, and stay out of the Document |
| `settings` | Display settings apply at once, carry over to every page, keep Casebook's own settings, and larger text fits a phone |
| `no-ai-one-liners` | Any other build: no AI summaries are shown anywhere |

Every test also fails if the page throws a script error or asks for a file that is missing (HTTP 400 or above). The whole dist folder is served, so `../icons` resolve as on the site.

Checks that need data the public build doesn't have yet (suggested levels other than Include, the Exceptional profile) are printed as SKIP rather than failing. The AI tests run when the page has AI summaries; force them either way with `--ai` or `--no-ai`.
