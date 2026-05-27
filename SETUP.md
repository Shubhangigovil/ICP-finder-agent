# find-icp — setup

A Claude Code skill that finds LinkedIn profiles matching keywords you
provide. You run `/find-icp <keywords>`, Claude brainstorms the search,
confirms with you, then runs Google dorks via a local SearXNG container
and writes results to a CSV.

No LinkedIn login required. No paid APIs. All free, no Docker dependencies
once SearXNG is running.

## Prerequisites

- **macOS or Linux** (Windows works but instructions assume Unix paths)
- **Claude Code** installed
- **Docker Desktop** installed and running
- **Python 3.10+** (only stdlib used — no `pip install` needed)

## Install

### 1. Place the skill files

```bash
mkdir -p ~/.claude/skills/find-icp
# Copy SKILL.md, search.py, clean.py, SETUP.md into ~/.claude/skills/find-icp/
chmod +x ~/.claude/skills/find-icp/search.py ~/.claude/skills/find-icp/clean.py
```

If you cloned from a git repo, just put the repo folder at
`~/.claude/skills/find-icp`.

### 2. Start the SearXNG container

```bash
docker run -d --restart unless-stopped --name searxng -p 8080:8080 \
  -v "$HOME/searxng-config:/etc/searxng" \
  searxng/searxng:latest
```

Wait ~10 seconds for it to boot, then verify:

```bash
curl -s http://localhost:8080/ | grep -q SearXNG && echo "OK"
```

### 3. Enable JSON output in SearXNG

SearXNG ships with JSON disabled. Edit `~/searxng-config/settings.yml`,
find the `search.formats:` block, and add `- json`:

```yaml
search:
  formats:
    - html
    - json
```

Restart:

```bash
docker restart searxng
```

Verify JSON works:

```bash
curl -s "http://localhost:8080/search?q=test&format=json" \
  | python3 -c "import sys,json; d=json.load(sys.stdin); print('OK' if 'results' in d else 'BAD')"
```

You should see `OK`.

### 4. Test the skill

In any Claude Code session:

```
/find-icp day traders who use TradingView
```

Claude will brainstorm an interpretation, ask you to confirm, then run
the scan. Results land in `~/Documents/icp-results/<slug>-<timestamp>.csv`
and `.clean.csv`.

## Customizing for your ICP

The skill itself is ICP-agnostic — Claude builds dorks from whatever
keywords you give per invocation. But two files have hardcoded
denylists you should review:

- **`clean.py`** — `BRAND_SLUGS` (LinkedIn handles to drop) and
  `SNIPPET_ANTI_ICP_PATTERNS` (snippet content that signals anti-ICP).
  The current values are tuned for a US retail-trader ICP. If your ICP
  is different, edit these lists.

## Troubleshooting

### "0 results" on every query

SearXNG's upstream search engines (Google, Brave, DuckDuckGo) CAPTCHA-block
the container's IP after ~20 burst queries. Wait 30 min – 24h for cooldown.
The scan output will show which engines are blocked:

```
⚠ Upstream engines rate-limited during this run: ['google: CAPTCHA', ...]
```

To minimize burnout, the skill defaults to 5s sleep between SearXNG queries.

### Docker is annoying to keep running

Stop it when idle, start it on demand:

```bash
docker stop searxng     # frees RAM/CPU
docker start searxng    # ~5 sec to ready
```

The skill auto-starts the container if it's stopped (per its workflow in
SKILL.md), so you don't even have to remember.

### Want to drop Docker entirely?

Two options, both require modifying `search.py`:
- **Public SearXNG instance** — change `SEARXNG_URL` constant to a public
  instance like `https://search.brave4u.com`. Shared rate limits.
- **DuckDuckGo direct** — implement a `search_ddg()` function that scrapes
  DDG's HTML results page. ~30 lines.

Open an issue / PR if you want this baked in.

## What's in this skill

```
~/.claude/skills/find-icp/
├── SKILL.md         # Workflow instructions Claude follows
├── search.py        # SearXNG / CSE search runner + CSV writer
├── clean.py         # Cleanup pass (brand, auth-wall, snippet-anti-ICP filters)
└── SETUP.md         # This file
```

CSV output goes to `~/Documents/icp-results/`. Each scan writes a raw and
`.clean.csv` pair. Sort by `match_count` desc, then `query_count` desc,
for highest-signal first.

## Optional: Google CSE backend

`search.py` supports a `--backend cse` mode that uses Google Custom Search
JSON API instead of SearXNG. Needs `GOOGLE_API_KEY` and `GOOGLE_CSE_ID` in
`~/.find-icp.env` (or env vars). 100 free queries/day. Setup is fiddly —
Google's UI now forces service-account binding on workspace accounts. Use
a personal Gmail. See https://programmablesearchengine.google.com to
create the CSE; https://console.cloud.google.com to enable the API and
create the key.

Skip this if SearXNG is working for you.
