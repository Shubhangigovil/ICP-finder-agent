#!/usr/bin/env python3
"""
find-icp search runner.

Reads a JSON config:
    {
      "queries": ["site:linkedin.com/in/ ...", ...],
      "keywords": ["day trader", "tradingview", ...]   # match-tracking only
    }

Hits the local SearXNG instance, dedupes results to canonical
linkedin.com/in/<slug> URLs, parses name/headline/location from the snippet
and title, tags which user keywords appeared in each profile's snippet.

Outputs a CSV sorted by # of keyword matches descending.

Stdlib only — no pip deps. Run with `python3 search.py ...`.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

SEARXNG_URL = "http://localhost:8080"
CSE_URL = "https://www.googleapis.com/customsearch/v1"
ENV_FILE = Path.home() / ".find-icp.env"
NAME_SEG = r"[A-Z][A-Za-z]+(?:[ -][A-Z][A-Za-z]+){0,4}"


def load_env_file() -> dict[str, str]:
    """Loads KEY=value pairs from ~/.find-icp.env if present. Env vars win
    over file values, so users can override per-shell."""
    out: dict[str, str] = {}
    if not ENV_FILE.exists():
        return out
    for line in ENV_FILE.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def extract_location(snippet: str) -> str:
    if not snippet:
        return ""
    matches = re.findall(rf"({NAME_SEG}),\s+({NAME_SEG}),\s+United States", snippet)
    if matches:
        city, state = matches[-1]
        return f"{city}, {state}, United States"
    m = re.search(r"Location:\s*([^·\.\n]+)", snippet)
    if m:
        return m.group(1).strip()
    matches = re.findall(rf"({NAME_SEG}),\s+United States", snippet)
    if matches:
        return f"{matches[-1]}, United States"
    return ""


def parse_title(title: str) -> tuple[str, str]:
    """LinkedIn Google titles: 'Firstname Lastname - Headline | LinkedIn'."""
    if not title:
        return "", ""
    core = title.split(" | LinkedIn")[0].strip()
    if " - " in core:
        name, _, headline = core.partition(" - ")
        return name.strip(), headline.strip()
    return core, ""


def canonical_url_and_surface(url: str) -> tuple[str | None, str | None]:
    """Returns (canonical_profile_url, surface). surface is 'in' or 'posts'.
    For /posts/ URLs, extracts the author slug (everything before the first
    underscore in the post slug) and returns the canonical /in/ URL for that
    author so profiles found via both surfaces dedupe to one row."""
    p = urllib.parse.urlparse(url)
    if "linkedin.com" not in p.netloc:
        return None, None
    parts = [x for x in p.path.split("/") if x]
    if len(parts) < 2:
        return None, None
    if parts[0] == "in":
        return f"https://www.linkedin.com/in/{parts[1].lower()}", "in"
    if parts[0] == "posts":
        author = parts[1].split("_", 1)[0].lower()
        if not author:
            return None, None
        return f"https://www.linkedin.com/in/{author}", "posts"
    return None, None


def parse_post_title(title: str) -> str:
    """Post titles look like '<Name> on LinkedIn: <excerpt>' or
    "<Name>'s Post"."""
    if not title:
        return ""
    if " on LinkedIn:" in title:
        return title.split(" on LinkedIn:")[0].strip()
    if "'s Post" in title:
        return title.split("'s Post")[0].strip()
    return title.split(" | LinkedIn")[0].strip()


def search_searxng(query: str, timeout: int = 20) -> tuple[list[dict], list]:
    """SearXNG backend. Returns (normalized_results, unresponsive_engines).
    Each normalized result has keys: url, title, content."""
    url = f"{SEARXNG_URL}/search?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "categories": "general"}
    )
    req = urllib.request.Request(url, headers={"User-Agent": "find-icp/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read())
    results = [
        {
            "url": r.get("url", ""),
            "title": r.get("title", ""),
            "content": r.get("content") or "",
        }
        for r in data.get("results", [])
    ]
    return results, data.get("unresponsive_engines", [])


def search_cse(
    query: str, api_key: str, cse_id: str, timeout: int = 20
) -> tuple[list[dict], list]:
    """Google Custom Search JSON API. Returns (normalized_results, []).
    CSE has no CAPTCHA — just a daily quota (100/day free)."""
    params = {"key": api_key, "cx": cse_id, "q": query, "num": 10}
    url = CSE_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "find-icp/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:500]
        if e.code == 429 or "quota" in body.lower():
            raise RuntimeError(f"CSE quota exhausted (HTTP {e.code}): {body}") from e
        raise RuntimeError(f"CSE HTTP {e.code}: {body}") from e
    results = [
        {
            "url": item.get("link", ""),
            "title": item.get("title", ""),
            "content": item.get("snippet") or "",
        }
        for item in data.get("items", [])
    ]
    return results, []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="Path to config JSON")
    ap.add_argument("--output", required=True, help="Path to write CSV")
    ap.add_argument(
        "--backend",
        choices=["searxng", "cse"],
        default="searxng",
        help="searxng = local container (free, CAPTCHA-prone). "
             "cse = Google Custom Search (100/day free, no CAPTCHA, needs API key+CSE id).",
    )
    ap.add_argument(
        "--sleep",
        type=float,
        default=None,
        help="Sleep seconds between queries. Default: 5 for SearXNG, 0 for CSE.",
    )
    args = ap.parse_args()

    # Resolve credentials for CSE backend.
    env_file_vals = load_env_file()
    api_key = os.environ.get("GOOGLE_API_KEY") or env_file_vals.get("GOOGLE_API_KEY", "")
    cse_id = os.environ.get("GOOGLE_CSE_ID") or env_file_vals.get("GOOGLE_CSE_ID", "")

    if args.backend == "cse":
        if not api_key or not cse_id:
            print(
                "ERROR: --backend cse requires GOOGLE_API_KEY and GOOGLE_CSE_ID.\n"
                f"Set them in {ENV_FILE} or as environment variables.",
                file=sys.stderr,
            )
            return 2
        sleep_s = args.sleep if args.sleep is not None else 0.0
        do_search = lambda q: search_cse(q, api_key, cse_id)
    else:
        sleep_s = args.sleep if args.sleep is not None else 5.0
        do_search = search_searxng

    print(f"[backend] {args.backend} (sleep={sleep_s}s between queries)", file=sys.stderr)

    cfg = json.loads(Path(args.input).read_text())
    queries: list[str] = cfg["queries"]
    keywords: list[str] = [k.lower() for k in cfg.get("keywords", [])]

    seen: dict[str, dict] = {}
    captcha_engines: set[str] = set()

    for i, q in enumerate(queries):
        try:
            results, blocked = do_search(q)
        except Exception as e:
            print(f"  q{i+1}/{len(queries)} ERROR: {e}", file=sys.stderr)
            # CSE quota errors are unrecoverable — bail out.
            if "quota" in str(e).lower():
                print("Aborting: CSE quota exhausted. Try --backend searxng or wait 24h.", file=sys.stderr)
                return 3
            if i < len(queries) - 1:
                time.sleep(sleep_s)
            continue

        for engine, reason in blocked:
            captcha_engines.add(f"{engine}: {reason}")

        new = 0
        for r in results:
            url, surface = canonical_url_and_surface(r.get("url", ""))
            if not url or not surface:
                continue
            snippet = (r.get("content") or "").strip()
            matched_here = [
                k for k in keywords if k in (snippet + " " + r.get("title", "")).lower()
            ]
            if url in seen:
                row = seen[url]
                row["surfaces"].add(surface)
                row["source_queries"].add(q)
                row["matched_terms_set"].update(matched_here)
                if surface == "posts":
                    excerpt = parse_post_title(r.get("title", ""))
                    row["post_snippets"].append(snippet or excerpt)
                else:  # in
                    if not row["headline"]:
                        name, headline = parse_title(r.get("title", ""))
                        if name and not row["name"]:
                            row["name"] = name
                        if headline:
                            row["headline"] = headline
                    if not row["location"]:
                        row["location"] = extract_location(snippet)
                    if not row["profile_snippet"]:
                        row["profile_snippet"] = snippet
                continue
            # New profile
            if surface == "in":
                name, headline = parse_title(r.get("title", ""))
                seen[url] = {
                    "profile_url": url,
                    "name": name,
                    "headline": headline,
                    "location": extract_location(snippet),
                    "profile_snippet": snippet,
                    "post_snippets": [],
                    "surfaces": {"in"},
                    "source_queries": {q},
                    "matched_terms_set": set(matched_here),
                }
            else:  # posts
                name = parse_post_title(r.get("title", ""))
                excerpt = snippet
                seen[url] = {
                    "profile_url": url,
                    "name": name,
                    "headline": "",
                    "location": "",
                    "profile_snippet": "",
                    "post_snippets": [excerpt],
                    "surfaces": {"posts"},
                    "source_queries": {q},
                    "matched_terms_set": set(matched_here),
                }
            new += 1
        print(
            f"  q{i+1}/{len(queries)}: {len(results)} hits, {new} new (total {len(seen)})",
            file=sys.stderr,
        )
        if i < len(queries) - 1:
            time.sleep(args.sleep)

    if captcha_engines:
        print(
            f"\n⚠ Upstream engines rate-limited during this run: {sorted(captcha_engines)}",
            file=sys.stderr,
        )

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    # Flatten internal sets/lists to CSV-friendly strings.
    rows = []
    for r in seen.values():
        surfaces = r["surfaces"]
        surface = "both" if surfaces == {"in", "posts"} else next(iter(surfaces))
        matched_terms = sorted(r["matched_terms_set"])
        rows.append({
            "profile_url": r["profile_url"],
            "name": r["name"],
            "headline": r["headline"],
            "location": r["location"],
            "surface": surface,
            "match_count": len(matched_terms),
            "matched_terms": ", ".join(matched_terms),
            "query_count": len(r["source_queries"]),
            "profile_snippet": r["profile_snippet"],
            "post_snippets": " || ".join(r["post_snippets"]),
            "source_queries": " || ".join(sorted(r["source_queries"])),
        })

    # Sort: surface=both first, then by query_count, then match_count.
    surface_priority = {"both": 0, "in": 1, "posts": 2}
    rows.sort(key=lambda r: (
        surface_priority.get(r["surface"], 3),
        -r["query_count"],
        -r["match_count"],
    ))

    with out.open("w", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "profile_url", "name", "headline", "location", "surface",
                "match_count", "matched_terms", "query_count",
                "profile_snippet", "post_snippets", "source_queries",
            ],
        )
        w.writeheader()
        for row in rows:
            w.writerow(row)

    print(f"\n✓ {len(seen)} unique profiles → {out}", file=sys.stderr)
    # Stdout: just the path, so calling code can capture it.
    print(str(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
