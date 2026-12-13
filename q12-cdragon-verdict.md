# Q12 — Does CommunityDragon serve Set 19 TFT data RIGHT NOW?

Checked live: 2026-12-12 ~05:20 +07 (pages crawled 2026-12-11 22:20 UTC).
Question: Gemini claimed CommunityDragon has no Set 19 data.
Method: `browser.search` to discover real paths, then `browser.open` to fetch them.
Every URL below is one actually fetched in this session (no guessed URLs).

## VERDICT — UNPROVEN, do not rely on CommunityDragon for Set 19

**Gemini's claim is NOT confirmed as stated, and the opposite is NOT proven either.**

- The one CommunityDragon file I could read in full — the Team Planner
  mapping — **definitively stops at Set 18: no `TFTSet19` key exists in it**
  (see §2). That is the narrow sense in which Gemini's claim is true.
- The main CommunityDragon TFT file (`cdragon/tft/en_us.json`, 23.1 MiB)
  **exists and is served under `latest`**, but its contents could NOT be
  read in this session: the fetch returned HTTP 200 with an empty body to
  the text extractor (file too large, ~23–24 MB). So I did **not** see
  `tft19` / `set19` / Set 19 champion names inside it, and I will not
  claim it has Set 19 data on the basis of its existence or size alone.
- Indirect evidence leans toward the main file carrying Set 19 (it is a
  live mirror of the client files; Set 19 has been live since 2026-12-02;
  downstream tftset.com lists 19 sets "extracted from … CommunityDragon"),
  but that is downstream testimony, not a direct read — and the
  downstream consumer that documents its pipeline precisely
  (gregario/tft-oracle) last pushed 2026-05-02, i.e. **before Set 19**,
  so it cannot be cited as proof for Set 19 today.
- **Practical consequence (same action Gemini recommended, different
  reason): the coach must NOT switch its static-data source to
  CommunityDragon for Set 19.** Use Riot Data Dragon instead — it is
  PROVEN to serve Set 19 live (§4).

## 1. URLs fetched — evidence table

| # | Exact URL fetched | Result | Set 19 evidence |
|---|---|---|---|
| 1 | `https://raw.communitydragon.org/latest/cdragon/tft/en_us.json` | HTTP 200, **empty body to the text extractor** — "Page was fetched, but no readable text could be extracted … server returned an empty response body, http_status=200". File is ~23.1 MiB (see #3). Contents NOT verified. | **None observed** — could not read it. Not retried (same fetch must not be repeated). |
| 2 | `https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default/v1/tftchampions-teamplanner.json` | Fetched OK, 67 lines of JSON. First key `TFTSet17` (e.g. `TFT17_Briar`, `TFT17_Akali`, traits Anima/Primordian), then `TFTSet18` at L50 (e.g. `DA_18_Xayah`, `DA_18_Ornn`, `DA_Gromp18_AP`, traits Riftbeast/Elderwood). | **`browser.find` for `TFTSet19` in this page: zero matches.** `browser.find` for `TFTSet18`: one match at L50. So this file's newest set is **Set 18**. |
| 3 | `https://raw.communitydragon.org/latest/cdragon/tft/` | Fetched OK — directory listing "RAW - League of Legends game files", path `/latest/cdragon/tft/`. 26 locale JSONs, incl. `en_us.json` 23.1 MiB, `vi_vn.json` 23.7 MiB, `en_gb.json` 23.1 MiB, `th_th.json` 25.6 MiB. | File **existence + size only**. No set keys visible in a directory listing. |
| 4 | `https://ddragon.leagueoflegends.com/api/versions.json` | Fetched OK. Newest version first: `16.24.1`, then `16.23.1`, `16.22.1` … | Baseline version for §4. |
| 5 | `https://ddragon.leagueoflegends.com/cdn/16.24.1/data/en_US/tft-champion.json` | Fetched OK. `{"type":"tft-champion","version":"16.24.1","data":{…}}` | **PROVEN Set 19** — see §4. |
| 6 | `https://github.com/noxelisdev/TFT_DDragon` | Fetched OK (crawled 2026-12-11 22:20 UTC). 31 stars, master, commit `6ab7202…`, 109 commits. | README patch list for the "current set" ends at **18.7 (2026-11-17)** — no 19.x listed. See §5. |
| 7 | `https://github.com/noxelisdev/TFT_DDragon/tree/master/data` | Fetched OK. `data/` contains only locale folders (`ar_AE`, `en_US`, `vi_VN`, `zh_CN`, …) — no version folders at this level. | No Set 19 folder visible at this level; versioned files live inside the locale folders (not drilled into here). |
| 8 | `https://github.com/nkhoit/tftkit` | Fetched OK (crawled 2026-12-11 22:20 UTC). 0 stars, 181 commits, default branch `main`. | README confirms the CDragon/Set 18 boundary — see §5. |
| 9 | `https://tftset.com/about` | Fetched OK. "1246 champion entries across 19 sets … Everything is extracted from the game's own files, published by CommunityDragon … Live set data is checked daily." Last reviewed 2026-09-24. | Indirect: a 19-set database sourced from CDragon. Review date predates Set 19 going live (2026-12-02), so this alone does not prove CDragon's *current* file has Set 19. |
| 10 | `https://api.github.com/orgs/CommunityDragon/repos` | **HTTP 403 — access denied** (browser.open upstream rejection). | No data obtained. NOT a 404 and NOT evidence about Set 19. |

Searches also run (no new URLs fetched from them except the ones above):
`CommunityDragon raw.communitydragon.org TFT set 19 tft19 JSON`,
`CommunityDragon TFT data tft19 set 19 characters raw.communitydragon.org latest`,
`"raw.communitydragon.org" tft champions data`,
`tft-oracle CommunityDragon fetch parse TFT data github gregario`,
`"TFT19" CommunityDragon cdragon tft en_us.json set 19`,
`ddragon.leagueoflegends.com api versions.json TFT Set 19 tft-champion.json`.

## 2. The file I COULD read: Team Planner mapping stops at Set 18

`https://raw.communitydragon.org/latest/plugins/rcp-be-lol-game-data/global/default/v1/tftchampions-teamplanner.json`
(fetched live, 67 lines):

- Keys present: `TFTSet17` (entries `TFT17_Briar`, `TFT17_Belveth`,
  `TFT17_MissFortune`, `TFT17_Akali`, …) and `TFTSet18` (entries
  `DA_18_Xayah`, `DA_18_Ornn`, `DA_Gromp18_AP`, `DA_18_Sentry` /
  "Pebbles", … with `team_planner_code` values 1009–1081).
- `browser.find "TFTSet19"` → **no matches**. `browser.find "TFTSet18"` →
  match at L50.
- This is exactly the file the 20-repo table's tftkit entry refers to:
  tftkit's README (fetched live, §5) says "Set 19 has no published Riot
  Team Planner mapping" and "Team Planner code export is unavailable for
  Set 19 until Riot publishes a planner mapping". The live file confirms
  that statement. **It does not prove anything about the separate
  `cdragon/tft/*.json` dataset**, which is a different file with
  champions/traits/items/augments for all sets.

## 3. The main CDragon TFT file: exists, unreadable in this session

- `https://raw.communitydragon.org/latest/cdragon/tft/` (fetched live)
  lists `en_us.json` (23.1 MiB) and `vi_vn.json` (23.7 MiB) among 26
  locale files — so the file is published under `latest` right now.
- Direct fetch of `en_us.json` returned HTTP 200 but an empty body to the
  text extractor (file ≈ 23–24 MB; RuneGrove's Data Dragon guide, found
  via search, describes the same URL as "the entire Teamfight Tactics
  set file — units, traits, items, augments, every set at once. Around
  24 MB"). No `tft19`/`set19`/champion evidence was observed inside it,
  because it was not readable — **not** because it was checked and found
  absent.
- Corroborating (not proving) sources found via search:
  - gregario/tft-oracle README (via SourceWeft/Skillselion/AllMCPs/
    Glama/Serverdex mirrors): "Game data is sourced from CommunityDragon …
    `raw.communitydragon.org/latest/cdragon/tft/en_us.json` … Current set
    only (highest numbered set in the JSON) … Auto-updates — Data refreshes
    from CommunityDragon on each server start". **Caveat:** Serverdex
    records tft-oracle's last push as **2026-05-02** (1 star, MIT,
    TypeScript) — before Set 19 (PBE 2026-11-17, live 2026-12-02) — so
    its "current set" wording cannot prove Set 19 content today.
  - ianhco/pulsefire DeepWiki `CDragonClient`: TFT endpoint
    `/{patch}/cdragon/tft/{locale}.json`, "contains comprehensive TFT set
    information including champions, traits, items, and augments for all
    available sets", `TftData` "including historical set data in the
    `sets` dictionary".
  - tftset.com/about (§1 #9): 19-set database sourced from CDragon.

## 4. Riot Data Dragon baseline — Set 19 PROVEN live

- `https://ddragon.leagueoflegends.com/api/versions.json` (fetched live):
  newest version **`16.24.1`**.
- `https://ddragon.leagueoflegends.com/cdn/16.24.1/data/en_US/tft-champion.json`
  (fetched live): `{"type":"tft-champion","version":"16.24.1", …}` and the
  data map is full of Set 19 ids, e.g.:
  `DA_19_Ahri` (Ahri, cost 4), `DA_Akali_TrueDamage19` and `DA_AkaliKDA19`
  (two separate 5-cost Akalis — the Set 19 signature), `DA_BaronNashor19`
  (cost 7), `DA_Rakan19` (cost 7), `DA_Smeech19` (cost 7), `DA_Sona19`
  (cost 7), `DA_Elise19` (cost 1), `DA_Kobuko19` (cost 1),
  `DA_Vladimir19` (cost 5). This matches the known Set 19 roster
  (94 champions, four 7-costs, two Akalis).
- So the task's premise is confirmed: **Riot Data Dragon serves Set 19
  right now, at version 16.24.1.** The coach's static data should come
  from here (same URL pattern for `tft-trait.json`, `tft-item.json`,
  `tft-augments.json` under `/cdn/16.24.1/data/en_US/` — those three
  were NOT fetched in this session; only `tft-champion.json` was).

## 5. Re-evaluation of the 20-repo table (`20-repo-tft-coach.md`)

| Table entry | What this check changes |
|---|---|
| **#3 noxelisdev/TFT_DDragon** (31★, "Set 19, 94 tướng, kiểm trực tiếp file JSON") | **Partially contradicted / needs re-check.** Its README as fetched live lists patches only up to **18.7 (2026-11-17)** under "Patchs added … for the current set" and says "There is currently no missing patch for the current set" — i.e. the README has not been updated for 19.x. Its `data/` tree shows locale folders only. The table's Set 19 claim could not be re-confirmed from the README in this session. **Do not drop the repo** — the underlying Riot DDragon data it mirrors DOES have Set 19 (§4) — but the table should be corrected to cite the LoL Data Dragon URL `…/cdn/16.24.1/data/en_US/tft-champion.json` as the verified Set 19 source, and TFT_DDragon re-checked (its `data/en_US/` files) before being cited as the Set 19 source. |
| **#15 nkhoit/tftkit** (0★, "CommunityDragon/Team Planner chỉ có ở Set 18") | **Confirmed, no change needed.** Live README: "The Set 19 builder uses Data Dragon and cached LoLChess/Blitz responses; Set 18 continues to use the existing CommunityDragon builder path", "Set 19 has no published Riot Team Planner mapping … code export stays unavailable", snapshot "Riot Data Dragon 16.23.1". The live CDragon team-planner file stopping at Set 18 (§2) independently confirms this. The table's phrasing is accurate **for the Team Planner mapping**; it must not be read as "CDragon has no Set 19 data at all" — that broader claim is unproven (§3). |
| **#6 gregario/tft-oracle** (1★, "Pipeline CommunityDragon fetch → parse → SQLite cache") | **Pipeline confirmed, Set 19 content NOT confirmed.** The CDragon URL it fetches (`latest/cdragon/tft/en_us.json`) exists (23.1 MiB, §3) and the fetch→parse→cache design is real and borrowable. But its last push (2026-05-02, per Serverdex) predates Set 19, so it is not evidence CDragon serves Set 19 today. Keep it in the table for the pipeline pattern only; remove/qualify any implication that it delivers Set 19 data. |
| **#4 gimzdev/metaforge, #7 j551n-ncloud/tft-mcp** | Unaffected by this check (MetaTFT / patch-cache sources, not CDragon). |

## 6. What would settle it (for a follow-up, not done here)

Download `https://raw.communitydragon.org/latest/cdragon/tft/en_us.json`
(~23 MB) on a real machine and grep for the set keys / `TFT19` /
`DA_19_` ids — a text-extractor fetch cannot read a file that size.
Do NOT treat the file's existence, its size, or a downstream site's
wording as proof of Set 19 content. Until that grep is done, the coach
treats CDragon as **Set 19 unproven** and uses Riot Data Dragon 16.24.1
as the verified Set 19 static-data source.

## 7. Method limits (honest caveats)

- `api.github.com/orgs/CommunityDragon/repos` returned HTTP 403 to the
  text fetcher; the CommunityDragon org/repo list was therefore not
  verified in this session. That 403 is an access denial, not a 404.
- The 23 MB `en_us.json` fetch failed only at text extraction (HTTP 200,
  empty body); it was not retried, per the fetch failure guidance.
- `tft-trait.json` / `tft-item.json` / `tft-augments.json` at 16.24.1 were
  not fetched; only `tft-champion.json` was.
