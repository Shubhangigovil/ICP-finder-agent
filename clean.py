#!/usr/bin/env python3
"""
find-icp CSV cleanup pass.

Drops two kinds of rows that always show up in raw scans and are never
useful for outreach:

1. **Brand / company accounts** — when /posts/ search surfaces a post, the
   author can be a corporate handle (linkedin.com/in/topstep, /in/tradingview).
   These are dropped via a maintained denylist.

2. **Auth-walled snippets** — Google's snippet placeholder
   "We cannot provide a description for this page right now" means Google's
   crawler hit LinkedIn's auth wall. No useful signal in those rows.

Writes a cleaned CSV next to the input. Run after every scan:

    python3 ~/.claude/skills/find-icp/clean.py <scan-output.csv>

Stdlib only.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

# Brand / corporate / publication slugs. Add to this list whenever a new
# brand account leaks into results. Slug matching is case-insensitive, exact.
BRAND_SLUGS = {
    # Trading platforms we explicitly search for
    "tradingview", "thinkorswim", "tos", "finviz", "tc2000",
    # Futures / forex prop firms
    "topstep", "ftmo", "apex-trader-funding", "apextraderfunding",
    "earn2trade", "uprofit", "myforexfunds",
    # Web3 / crypto brand handles that posted trading content
    "coinroop", "moralisweb3",
    # Publications
    "daytradersdigest", "marketwatch", "investopedia",
    # Generic generic
    "linkedin", "google", "bloomberg", "reuters",
}

AUTH_WALL_MARKER = "We cannot provide a description for this page right now"

# Snippet-content anti-ICP patterns. Google's `-"phrase"` exclusion is leaky
# (matches indexed text, not the snippet shown), so we re-check the snippet
# text ourselves. Case-insensitive whole-word match.
#
# Sourced from /Users/shubhangigovil/Downloads/Gmail ICP (1).md — the
# anti-ICP section. Conservative: only patterns where the term in a snippet
# is *strongly* diagnostic of anti-ICP, not ambiguous mentions.
SNIPPET_ANTI_ICP_PATTERNS = [
    # Futures / forex prop firms (a person in their bio = futures trader)
    r"\bTopstep\b",
    r"\bFTMO\b",
    r"\bApex Trader Funding\b",
    r"\bEarn2Trade\b",
    r"\bMyForexFunds\b",
    r"\bUprofit\b",
    # Asset class self-identification
    r"\bfutures trader\b",
    r"\bfutures only\b",
    r"\bforex trader\b",
    r"\bforex only\b",
    r"\bICT trader\b",
    r"\bsmart money concepts\b",
    r"\bcrypto trader\b",
    r"\bdefi trader\b",
    # India market
    r"\bNIFTY\b",
    r"\bBankNIFTY\b",
    r"\bSensex\b",
    r"\bZerodha\b",
    r"\bGroww\b",
    r"\bUpstox\b",
    # Institutional / professional roles
    r"\bhedge fund\b",
    r"\bportfolio manager\b",
    r"\bwealth manager\b",
    r"\bfinancial advisor\b",
    r"\bfinancial planner\b",
    r"\binvestment banker\b",
    r"\bequity research\b",
    r"\binstitutional trader\b",
    r"\bsales trader\b",
    # Long-term investor markers (wrong style)
    r"\bbuy and hold\b",
    r"\bBoglehead\b",
    r"\bdividend investor\b",
    r"\bvalue investor\b",
]


def slug_from_url(url: str) -> str:
    m = re.search(r"/in/([^/?#]+)", url)
    return (m.group(1) if m else "").lower()


def is_brand(slug: str) -> bool:
    return slug in BRAND_SLUGS


def is_authwalled(row: dict) -> bool:
    """True if every snippet fragment in the row is just the auth-wall marker."""
    fragments: list[str] = []
    for field in ("profile_snippet", "post_snippets"):
        text = (row.get(field) or "").strip()
        if not text:
            continue
        for frag in text.split(" || "):
            frag = frag.strip()
            if frag:
                fragments.append(frag)
    if not fragments:
        return False  # Nothing snippet-wise; not our concern to drop.
    return all(f == AUTH_WALL_MARKER for f in fragments)


def snippet_anti_icp_hits(row: dict) -> list[str]:
    """Return list of anti-ICP patterns that appear in the row's snippets.
    Empty list = clean."""
    text = " ".join([
        row.get("profile_snippet") or "",
        row.get("post_snippets") or "",
        row.get("headline") or "",
    ])
    hits: list[str] = []
    for pat in SNIPPET_ANTI_ICP_PATTERNS:
        if re.search(pat, text, re.IGNORECASE):
            # Strip the regex anchors for human-readable display
            hits.append(pat.strip(r"\b"))
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("input", help="Path to CSV to clean")
    ap.add_argument(
        "-o", "--output",
        help="Output CSV path (default: <input>.clean.csv next to input)",
    )
    ap.add_argument(
        "--no-snippet-filter",
        action="store_true",
        help="Skip snippet anti-ICP content filtering (keep only brand+authwall filters).",
    )
    args = ap.parse_args()

    inp = Path(args.input)
    if not inp.exists():
        print(f"ERROR: {inp} does not exist", file=sys.stderr)
        return 2
    out = Path(args.output) if args.output else inp.with_suffix(".clean.csv")

    with inp.open(newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = list(reader)

    kept: list[dict] = []
    dropped_brand: list[str] = []
    dropped_authwall: list[str] = []
    dropped_snippet: list[tuple[str, list[str]]] = []

    for row in rows:
        slug = slug_from_url(row.get("profile_url", ""))
        if is_brand(slug):
            dropped_brand.append(row.get("profile_url", ""))
            continue
        if is_authwalled(row):
            dropped_authwall.append(row.get("profile_url", ""))
            continue
        if not args.no_snippet_filter:
            hits = snippet_anti_icp_hits(row)
            if hits:
                dropped_snippet.append((row.get("profile_url", ""), hits))
                continue
        kept.append(row)

    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for row in kept:
            w.writerow(row)

    print(f"Input:  {inp} — {len(rows)} rows")
    print(f"Output: {out} — {len(kept)} rows kept")
    print(f"Dropped {len(dropped_brand)} brand-account rows")
    for u in dropped_brand:
        print(f"        - {u}")
    print(f"Dropped {len(dropped_authwall)} auth-walled rows")
    for u in dropped_authwall:
        print(f"        - {u}")
    print(f"Dropped {len(dropped_snippet)} snippet anti-ICP rows")
    for u, hits in dropped_snippet:
        print(f"        - {u}  [{', '.join(hits[:3])}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
