# Q11 — Verification of Gemini's 3 named repos

Checked live: 2026-12-12 ~05:20 +07 (pages crawled 2026-12-11 22:20 UTC).
Method: GitHub API via `browser.open` where it worked, GitHub web pages
via `browser.open`, and `browser.search` (multiple phrasings per repo).
Every URL below is one actually fetched/searched in this session.

## Summary

| Repo | Exists? | Verdict |
|---|---|---|
| MoritzH42/TFT-Overlay | **UNCONFIRMED** — not found | DROP from coach references. No GitHub trace found in search; API check blocked (403, not 404). |
| j-h-a-n/tft-overlay | **UNCONFIRMED** — not found | DROP from coach references. No trace at all in search; API check blocked (403, not 404). |
| RiotGames/developer-relations | **EXISTS** — confirmed | KEEP only as "RSO sample apps exist", NOT as a TFT/overlay source. It is a bug-report repo + Riot Sign-On samples; nothing TFT, no overlay, no LCU, no screen reading. |

---

## 1. MoritzH42/TFT-Overlay — UNCONFIRMED, drop

- Exact owner/name checked: `MoritzH42` / `TFT-Overlay`.
- `https://api.github.com/repos/MoritzH42/TFT-Overlay` via `browser.open`:
  **HTTP 403 — access denied** (upstream rejection). That is an access
  denial, **not a 404** — it proves nothing about existence either way,
  and it was not retried.
- Web searches (4 queries, all returned zero hits for this owner/repo):
  - `MoritzH42 TFT-Overlay GitHub`
  - `site github.com MoritzH42 TFT-Overlay`
  - `"MoritzH42" github`
  - `"TFT-Overlay" Moritz devpost OR github python overlay`
  - No result mentions the username `MoritzH42` at all, on GitHub or
    elsewhere. No stars / push date / license / language could be
    established — all **unknown**, not zero.
- The only project named "TFT-Overlay" found anywhere is a **Devpost**
  project, `https://devpost.com/software/tft-overlay` (fetched live,
  published 2025-11-02):
  - Python, ~4,000 LOC, 25+ modules; always-on-top overlay window,
    screen capture, Tesseract OCR game-state detection, rule-based
    recommendations, MetaTFT.com web scraping, SQLAlchemy database,
    F1–F4 hotkeys, 1920×1080+ recommended; license "Educational /
    Personal Use"; structure `src/main/overlay.py`,
    `src/utilities/{game_state,analyzer,screen_capture,ocr_reader}.py`,
    `src/scrapers/` (MetaTFT), `src/database/`, `units.json`,
    `config.json`, `tft_overlay.py`, `Makefile`.
  - **No author name and no GitHub link appear in the fetched page**,
    so this project can NOT be tied to `MoritzH42`. Do not cite it as
    MoritzH42/TFT-Overlay.
  - Set: none stated in the fetched page (published Nov 2025, i.e.
    pre-Set 19; no set number given).
- **Borrowable for the coach:** nothing attributable to this repo.
  (The Devpost project's *described* ideas — OCR + MetaTFT + always-on-top
  overlay — already mirror the coach's own stack, but without a confirmed
  repo URL there is no code to borrow and no licence to rely on.)
- **Action:** drop `MoritzH42/TFT-Overlay` from the coach's reference
  list. If Gemini (or anyone) re-asserts it, ask for the exact URL first;
  "exists on GitHub" could not be verified.

## 2. j-h-a-n/tft-overlay — UNCONFIRMED, drop

- Exact owner/name checked: `j-h-a-n` / `tft-overlay`.
- `https://api.github.com/repos/j-h-a-n/tft-overlay` via `browser.open`:
  **HTTP 403 — access denied** (upstream rejection). Again, not a 404
  and not evidence either way; not retried.
- Web searches (3 queries, all returned zero relevant hits):
  - `j-h-a-n tft-overlay GitHub`
  - `"j-h-a-n" tft-overlay github`
  - `"j-h-a-n" github user OR repository` — results were only
    near-misses (`janhq/jan`, `janjongboom/janpatch`, `NellInc/Janus`,
    etc.); nothing for a user `j-h-a-n` or a repo `tft-overlay` by them.
- No README, file list, stars, push date, license, language, or set
  could be established — all **unknown**.
- **Borrowable for the coach:** nothing — there is no verified code.
- **Action:** drop `j-h-a-n/tft-overlay` from the coach's reference list.
  Same note as §1: unverified, not disproven; needs an exact URL to
  re-check.

## 3. RiotGames/developer-relations — EXISTS, but not a TFT/overlay source

### Identity (confirmed, two independent fetches)

- `https://api.github.com/repos/RiotGames/developer-relations` (fetched
  OK; note: the API copy served was crawled 2026-02-14, so its numbers
  are stale — see live page below for current counts):
  `id 159245339`, `full_name RiotGames/developer-relations`,
  `description "Riot Games Developer Ecosystem Bug Reporting"`,
  `created_at 2018-11-26T23:12:50Z`, `pushed_at 2024-08-28T16:46:10Z`,
  `stargazers_count 814`, `forks_count 43`, `language "Rust"`,
  `license null`, `default_branch "main"`, `open_issues_count 307`,
  `homepage "http://developer.riotgames.com"`, not archived.
- `https://github.com/RiotGames/developer-relations` (fetched live,
  crawled 2026-12-11 22:20 UTC): **Stars 857, Watchers 63, Forks 45,
  Commits 38**, created 2018-11-26, default branch `main`, current
  commit `e7b97d737a60e58ac2e9765151a4ea192443e9b2`, 0 releases, 0 tags,
  not archived. (Star/fork counts differ from the Feb-2026 API copy
  because the API copy is ~10 months old; use the live page: 857★/45 forks.)
- **License: none** (`license: null` in the API; no LICENSE file in the
  root file list). **Main language: "Rust"** per the GitHub API
  (language detection; the repo's actual sample code is Python/Node/Go —
  see below — so treat the "Rust" label with caution; it likely reflects
  a small Rust file somewhere in `.github`/tooling, not the samples).
- **Last push: 2024-08-28** (per API `pushed_at`; the live page does not
  restate it, and no newer push is evidenced).

### What it actually is

- README (fetched live, both sources agree): "The purpose of this repo
  is **exclusively bug reporting** for tools in the Riot Games Developer
  Ecosystem." It is an issue tracker, not a code library. It links out to
  the Developer Portal, Twitter, and Discord.
- Root files (live page): `.github/` (directory),
  `sample_apps/rso_sample_apps` (directory), `.gitignore`, `README.md`.
  That is the entire top level — no TFT code, no overlay code, no data
  files, no LCU code.

### The "(samples)" — RSO sample apps, not TFT

- `https://github.com/RiotGames/developer-relations/tree/main/sample_apps/rso_sample_apps`
  (fetched live): "The goal of this repository is to show you how
  quickly you can start creating your own backend service that implements
  your Riot approved app. This repo contains samples of the most popular
  programming languages: **python, nodejs, golang**."
- They demonstrate **RSO (Riot Sign-On / OAuth)**: `RSO_BASE_URL=
  https://auth.riotgames.com`, `RSO_CLIENT_ID`, `RSO_CLIENT_SECRET`,
  `DEPLOYMENT_API_KEY`, `APP_BASE_URL`, `APP_CALLBACK_PATH`,
  `RESPONSE_TYPE=code`, `SCOPE=openid`; run on `local.exampleapp.com:3000`
  with a hosts-file entry. Warning on the page: "These samples are not
  suited for production environments, this samples are intended to show
  how RSO can be used to consume Riot API endpoints."
- **TFT Set(s): none.** No TFT content, no champion/item/augment data,
  no set number anywhere in the repo's README or the samples page.

### Borrowable for a Python read-only TFT overlay coach

- **Screen reading:** nothing. **Overlay:** nothing. **Data:** nothing
  (no TFT static data). **LCU:** nothing.
- **Only conceivably useful piece:** the RSO OAuth flow skeleton
  (Python sample) — *if* the coach ever needed authenticated Riot API
  access. It does not: the coach uses MetaTFT public JSON + Riot Data
  Dragon, neither of which needs a key or sign-in. So in practice:
  **nothing to borrow for v1.3.**
- **Do not cite this repo as a TFT data/overlay reference.** Its only
  honest listing is "Riot's official RSO samples exist here" — and even
  that is peripheral to the coach.

## 4. Method limits (honest caveats)

- The two 403s on `api.github.com/repos/MoritzH42/TFT-Overlay` and
  `api.github.com/repos/j-h-a-n/tft-overlay` are upstream access denials
  by the text fetcher, not GitHub 404s. "Unconfirmed" is the correct
  verdict — neither "does not exist" (not proven) nor "exists" (not
  proven). The search index returning zero hits for both exact
  owner/repo strings across 7 queries is the substantive evidence for
  dropping them: a public repo by those names should be indexed.
- The RiotGames API response served was a cached copy crawled
  2026-02-14; star/fork/push figures are therefore quoted from the live
  GitHub page (crawled 2026-12-11 22:20 UTC) wherever the two differ.
- No file inside `sample_apps/rso_sample_apps/{python,nodejs,golang}`
  was opened individually; the samples page README (fetched live) is the
  basis for the language list and the RSO description.
