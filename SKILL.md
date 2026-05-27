---
name: find-icp
description: |
  Find LinkedIn profiles matching keywords the user provides. The user runs
  /find-icp <keywords> (or any natural-language description of who they want
  to find). You interpret + expand the keywords, confirm interpretation with
  the user, then run Google dorks via the local SearXNG container, and write
  results to a CSV.

  Trigger when the user invokes /find-icp directly, or asks variants like
  "find me LinkedIn profiles of X", "search LinkedIn for X", "build me a
  list of X on LinkedIn". Do NOT trigger for general web research questions
  or for non-LinkedIn lead-gen.
---

# find-icp

A skill for turning keywords into a CSV of LinkedIn profiles via SearXNG.

## Workflow — strict order

### 1. Parse the user's input

Whatever the user typed after `/find-icp` (or in the request body) is the
seed. It might be a few words ("day traders TradingView"), a sentence
("people who manage 20-100 tickers and use VWAP"), or a paragraph. Treat
it as raw intent — your job is to expand it into a search plan.

If the user invoked with no input, ask "Who are you trying to find on
LinkedIn? Give me a few keywords or a one-line description."

### 2. Think around the keywords — then confirm

**Don't search yet.** First, in chat, propose a structured interpretation.
Reason out loud about who the user is describing — what self-descriptors,
job titles, tools, methods, and adjacent vocabulary cluster around that
identity. Surface ambiguity and ask the user to disambiguate before
spending search budget.

Propose in this exact structure:

```
Looking for: <one-line restatement of who they want to find>

Identity terms (how this person self-describes):
  - "term 1"
  - "term 2"
  ...

Method / tool terms (what this person actually does or uses):
  - "term 1"
  - "term 2"
  ...

Exclusions (who to filter OUT):
  - none, OR
  - "term 1", "term 2", ...

Geography: <e.g. "United States" | "any" | "United Kingdom" | none>

I'd build N dorks (identity × method, scoped to site:linkedin.com/in/).
Examples:
  1. site:linkedin.com/in/ "day trader" "TradingView" "United States"
  2. ...

Confirm or edit — what should I change?
```

**Rules for the proposal:**
- Identity × method cartesian product. If user gives 5 identity + 4 method
  terms, you'll run 20 dorks. Cap at ~30 to stay under SearXNG's effective
  rate budget; if the matrix is bigger, suggest a tighter cut.
- Exclusions: only include what the user implies or asks for. Do NOT
  invent anti-ICP terms (no defaults like "hedge fund", "futures", etc.)
  unless the user mentions exclusions or asks for ICP filtering. The user
  controls this explicitly.
- Geography: only add a country filter if the user mentions one. Default
  is no geo filter.
- Show 2-3 example dorks so the user can see what will actually be sent.

**Wait for the user to confirm or edit before running anything.**

### 3. Pick a backend

The skill supports two search backends. Default to **CSE** when credentials
are available (faster, no CAPTCHA, deterministic quota), fall back to
SearXNG otherwise.

#### Backend A: Google Custom Search JSON API (`--backend cse`)
- 100 queries/day free, then $5/1k.
- No CAPTCHA, no rate-limit beyond the daily quota.
- Requires `GOOGLE_API_KEY` and `GOOGLE_CSE_ID` set in env vars or in
  `~/.find-icp.env` (the script auto-loads that file).

Before running, check:
```bash
test -f ~/.find-icp.env && grep -q GOOGLE_API_KEY ~/.find-icp.env && echo "CSE_READY" || echo "CSE_MISSING_CREDS"
```

If `CSE_MISSING_CREDS`, walk the user through the one-time setup:
1. Create a Programmable Search Engine at
   https://programmablesearchengine.google.com/controlpanel/create
   - Configure to "Search the entire web"
   - Copy the **Search engine ID** (looks like `017576662512468239146:omuauf_lfve`)
2. Enable Custom Search API in Google Cloud Console and create an API key
   - https://console.cloud.google.com/apis/library/customsearch.googleapis.com
   - Then https://console.cloud.google.com/apis/credentials → Create Credentials → API Key
3. Save to `~/.find-icp.env`:
   ```
   GOOGLE_API_KEY=AIza...
   GOOGLE_CSE_ID=01757...:omuauf_lfve
   ```

#### Backend B: SearXNG (`--backend searxng`, default)
The local Docker container at `http://localhost:8080`. Free and unlimited
in principle, but upstream engines (Google, Brave, DDG) CAPTCHA the
container's IP after ~20 burst queries. Recovery is wall-clock time
(30 min – 24h).

Before running, ensure container is up:
```bash
docker ps --filter name=searxng --format "{{.Names}}" | grep -q searxng \
  || (docker start searxng 2>/dev/null && sleep 3) \
  || echo "MISSING_CONTAINER"
```

If `MISSING_CONTAINER`, give the user the one-time setup:
```bash
docker run -d --restart unless-stopped --name searxng -p 8080:8080 \
  -v "$HOME/searxng-config:/etc/searxng" searxng/searxng:latest
# Enable JSON output: edit ~/searxng-config/settings.yml,
# add "json" to search.formats, then: docker restart searxng
```

Then check the JSON endpoint and current upstream-engine health:
```bash
curl -s --max-time 5 "http://localhost:8080/search?q=test&format=json" \
  | python3 -c "
import sys,json
d = json.load(sys.stdin)
print('results:', len(d.get('results',[])))
print('blocked:', [e[0] for e in d.get('unresponsive_engines',[])])
"
```
If `results: 0` and many engines are blocked, SearXNG is in CAPTCHA
cooldown. Suggest `--backend cse` instead, or have the user wait.

#### Picking automatically

If both backends are configured and the user hasn't specified, **prefer CSE**
for the main run (predictable). If the user wants to A/B compare, run the
same config through both and write to separate CSV paths
(`<slug>-cse-<ts>.csv` and `<slug>-searxng-<ts>.csv`).

### 4. Build dorks + write config JSON

**Default: /in/ surface only.** This is the cleaner surface — headline-based
matching produces real people, not brand accounts. /posts/ is opt-in (see
below) — only build /posts/ dorks if the user explicitly asks for "posts
too" or "include posts" or similar.

**/in/ dorks (profile-headline matching):**

```
site:linkedin.com/in/ "<identity>" "<method>" ["<geo>"] [exclusions...]
```

Cartesian product of identity × method. Geo (e.g., `"United States"`)
quoted if present. Exclusions are `-"term"` per excluded term, appended.

#### /posts/ surface — opt-in only

We learned the hard way that /posts/ has structural problems:

1. **Topic-leakage past dork exclusions.** Google's `-"phrase"` matches the
   indexed page, not the snippet. Posts that mention "Topstep" (futures prop
   firm — anti-ICP) come through even with `-"Topstep"` because Topstep is
   tangential to the matched query terms. The cleanup pass partially mitigates
   this via snippet-content filtering, but you still get noise that the user
   has to read past.
2. **Engine economics.** /posts/ queries burn upstream engines (Brave / Google)
   roughly one query at a time before triggering CAPTCHA cooldown. /in/ queries
   are more cacheable and survive longer in a burst.
3. **Author ≠ post content.** Even when a post mentions VWAP, the post's
   author may not be an ICP-shaped trader (could be a commentator, a
   recruiter, a brand). Snippet has the post content, not the author's bio.

**Don't add /posts/ dorks by default.** If the user explicitly asks
("also check posts", "scan posts too"), build the 8 first-person gated dorks
below and warn them about the noise floor.

If opting in, /posts/ dork shape:

```
site:linkedin.com/posts/ "<method-or-tool>" "<first-person-gate>" -<promo> -<anti-icp>
```

First-person gates (pick ones that bias toward someone sharing their own work):
- `"my entry"`, `"my exit"`, `"my watchlist"`, `"my setup"`, `"my account"`
- `"I took"`, `"I trade"`, `"I scan"`, `"I look for"`
- `"this week"`, `"this morning"`, `"today I"`

Always exclude on /posts/:
- `-"hiring"`, `-"webinar"`, `-"newsletter"`, `-"announce"`, `-"sponsored"`
- `-"we're"`, `-"our platform"`, `-"our team"`

Suggested 8 /posts/ dorks if user opts in:
1. `"VWAP" "my entry"`
2. `"VWAP" "I took"`
3. `"RVOL" "my watchlist"`
4. `"TradingView" "my setup"`
5. `"ThinkOrSwim" "my account"`
6. `"swing trade" "this week"`
7. `"day trade" "this morning"`
8. `"price action" "I trade"`

Don't run /posts/ dorks with just identity terms (`"day trader"`) — they
pull brand accounts and announcements heavily. Always pair with a first-
person gate or a specific method/tool word.

**Write the config:**

```bash
cat > /tmp/find-icp-config.json <<EOF
{
  "queries": [<all dorks, /in/ + /posts/>],
  "keywords": [<all identity + method terms, lowercased>]
}
EOF
```

The `keywords` field is used by search.py only to tag which user terms
matched which profile snippets — it does NOT change the queries that get
sent.

### 5. Run search.py

```bash
mkdir -p ~/Documents/icp-results
SLUG=$(echo "<short user-readable slug>" | tr ' /' '__')
OUT=~/Documents/icp-results/${SLUG}-${BACKEND}-$(date +%Y%m%d-%H%M%S).csv
python3 ~/.claude/skills/find-icp/search.py \
  --input /tmp/find-icp-config.json \
  --output "$OUT" \
  --backend "$BACKEND"   # "cse" or "searxng"
```

**Sleep defaults:** 0s for CSE (no rate limit), 5s for SearXNG (the
container needs pacing to dodge upstream CAPTCHA). Override with `--sleep`
if needed.

**Don't gate on result thresholds.** Whatever results come back, return
them in the CSV. Even partial runs are useful — a CAPTCHA mid-scan still
produces N profiles for the queries that did succeed. Only abort on
unrecoverable errors (CSE quota exhausted).

### 5b. Always run the cleanup pass

After search.py finishes, run `clean.py` against the output. It drops three
classes of dead rows that always show up:

- **Brand / company accounts** — `/in/<single-word-slug>` profiles like
  `/in/tradingview`, `/in/topstep`. Dropped via a maintained denylist
  (`BRAND_SLUGS` in `clean.py`). When you spot a new brand-leak in results,
  add the slug to that set.
- **Auth-walled snippets** — "We cannot provide a description for this
  page right now" placeholders. No signal in those rows.
- **Snippet anti-ICP content** — rows where the snippet itself contains a
  strong anti-ICP signal (Topstep, hedge fund, futures trader, NIFTY,
  buy and hold, etc.). This catches what Google's `-"phrase"` exclusion
  misses. Patterns are in `SNIPPET_ANTI_ICP_PATTERNS` in `clean.py`. Pass
  `--no-snippet-filter` to disable if you suspect a false positive.

```bash
python3 ~/.claude/skills/find-icp/clean.py "$OUT"
# Produces: ${OUT%.csv}.clean.csv
```

Report both file paths to the user, but lead with the `.clean.csv` —
that's the actionable one. Also report the count breakdown so they know
what was dropped and why.

### 6. Report

Tell the user:
- Total unique profiles found
- How many had ≥2 matched terms (high-signal) vs 1 vs 0
- Top 5 by match count, with name/headline/location
- Path to the CSV
- Any upstream-engine CAPTCHA warnings

Suggest next-step actions naturally:
- "Want me to draft outreach for the top N?"
- "Want to re-run with tighter exclusions?"
- "Want me to fetch full profiles for the top N?" (warn: 95%+ get HTTP 999
  from unauthenticated fetch, so this is rarely worth it)

## CSV format

`~/Documents/icp-results/<slug>-<timestamp>.csv`

| Column | What it is |
|---|---|
| profile_url | Canonical `https://www.linkedin.com/in/<slug>` |
| name | Parsed from Google's page title (best effort) |
| headline | Tagline after the name in page title |
| location | Parsed from snippet — "City, State, United States" pattern |
| match_count | How many user keywords appeared in the snippet+headline |
| matched_terms | Comma-separated list of which user keywords matched |
| snippet | Full Google snippet — the substance to actually read |
| source_query | The dork that surfaced this profile (deduped on first hit) |

Sorted by `match_count` desc.

## What this skill deliberately does NOT do

- **No LinkedIn login, no profile fetching.** Unauthenticated profile
  fetches return HTTP 999 (LinkedIn anti-bot) 95% of the time. Snippets
  carry enough signal — don't waste time on this until/unless the user
  asks for deeper enrichment and accepts the burner-account tradeoff.
- **No default exclusions / no ICP scoring.** The user's keywords are the
  spec. Don't inject "hedge fund" or "futures" negatives unless the user
  asks. Don't bullseye-score; that's their judgment call from the CSV.
- **No outreach automation.** The CSV is the deliverable. Drafting comes
  later if/when the user asks.
- **No persistent DB.** Each run is an independent CSV. If the user wants
  to dedupe across runs, they can do it on the CSVs themselves or ask.

## Failure modes to communicate clearly

- **Upstream CAPTCHA**: when search.py reports unresponsive engines, tell
  the user which and that they need to wait. Don't silently retry.
- **Docker not running**: tell the user to start Docker Desktop.
- **Container missing**: give them the one-line `docker run` to recreate it.
- **0 results**: usually means dorks are too narrow. Suggest dropping the
  geography or one of the method terms and re-confirming.
