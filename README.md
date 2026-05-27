# find-icp

A [Claude Code](https://claude.com/claude-code) skill that turns a few
keywords into a CSV of LinkedIn profiles matching your Ideal Customer
Profile.

You run `/find-icp day traders who use TradingView`. Claude brainstorms
identity terms, methods, and exclusions, confirms with you, then runs
Google dorks via a local [SearXNG](https://docs.searxng.org/) container
and writes a cleaned CSV to `~/Documents/icp-results/`.

No LinkedIn login. No paid APIs. No `pip install` (stdlib only).

## What you get

```
$ /find-icp day traders who use TradingView and ThinkOrSwim, US-based, not futures

Looking for: US-based retail day traders who use TradingView or ThinkOrSwim
             (not futures-only).

Identity terms:  "day trader", "swing trader", "retail trader", ...
Method terms:    "TradingView", "ThinkOrSwim", "VWAP", "price action", ...
Exclusions:      "futures only", "Topstep", "hedge fund", ...
Geography:       "United States"
Matrix:          25 dorks (5 identity × 5 method)

Confirm or edit — what should I change?
```

After you confirm, you get a CSV like:

| profile_url | name | headline | location | match_count |
|---|---|---|---|---:|
| linkedin.com/in/akifbokhary | Akif Bokhary | Active retail trader, ThinkOrSwim | — | 4 |
| linkedin.com/in/jaclyn-henslin | Jaclyn Henslin | Day/Swing Trader | Wisconsin, US | 3 |
| linkedin.com/in/mark-welch | Mark Welch | Day Trader · thinkorswim | Florida, US | 3 |

Sorted by `match_count` desc. Multiple scans deduplicate by profile URL.

## Install

See [SETUP.md](./SETUP.md) for full instructions. Short version:

```bash
# 1. Clone into the skills folder (must be named find-icp)
cd ~/.claude/skills
git clone https://github.com/Shubhangigovil/ICP-finder-agent.git find-icp

# 2. Start SearXNG (one-time)
docker run -d --restart unless-stopped --name searxng -p 8080:8080 \
  -v "$HOME/searxng-config:/etc/searxng" searxng/searxng:latest

# 3. Enable JSON output in ~/searxng-config/settings.yml
#    add "- json" under search.formats: then `docker restart searxng`

# 4. Try it
# In a new Claude Code session:
/find-icp <your keywords>
```

That's it. No API keys needed.

## Customize for your ICP

The skill itself is ICP-agnostic — Claude builds dorks from whatever
keywords you give per invocation. Two files have denylists tuned for the
default retail-trader ICP that you might want to edit:

- `clean.py:BRAND_SLUGS` — LinkedIn handles to drop (brand accounts that
  always leak through)
- `clean.py:SNIPPET_ANTI_ICP_PATTERNS` — snippet content that signals
  anti-ICP (e.g., "Topstep", "hedge fund", "buy and hold")

Both lists are conservative — edit them to match what's noise for *your*
ICP.

## What this does well

- **Real US-based ICP-shaped people, fast.** ~100 candidates per scan
  when SearXNG's upstream engines are healthy.
- **Three-layer filtering** — Google's `-"phrase"` exclusions at search
  time, brand-slug + auth-wall + snippet-content filters at clean time.
- **Self-contained.** No accounts, no API keys, no Python deps.

## What this does NOT do

- **No LinkedIn login.** Public profile snippets only — full About,
  posts, work history, and connections require auth (out of scope here).
- **No /posts/ surface by default.** We tried; it's noisy (brand accounts,
  topic leakage past Google's exclusions, faster engine burnout). Opt in
  explicitly by saying "include posts" — see `SKILL.md` for the
  first-person-gated /posts/ dork shape.
- **No outreach automation.** The CSV is the deliverable. Message people
  manually from your real account.

## Known limitations

- **SearXNG's upstream engines (Google, Brave, DDG) CAPTCHA the
  container's IP** after ~20 burst queries. Wait 30 min – 24h for cooldown.
  Scans report which engines are blocked.
- **Some ICP-shape profiles auth-wall on Google's crawler.** ~5-10% of
  results have snippet "We cannot provide a description for this page
  right now" — those rows get dropped by `clean.py`.

## Optional: Google CSE backend

`search.py` supports `--backend cse` for Google Custom Search JSON API
instead of SearXNG. 100/day free quota, no CAPTCHA. Setup is fiddly
(see SETUP.md). Skip unless SearXNG is failing for you.

## License

MIT.
