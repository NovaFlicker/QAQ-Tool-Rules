#!/usr/bin/env python3
"""Upstream candidate diff -> review list. NEVER merges into the seed.

  python3 upstream_candidates.py [--source dlc|sukka|acl4ssr|all]
      [--categories OpenAI,AI] [--out review-upstream.csv]
      [--cache-dir .cache/upstream] [--offline]

Licence discipline (QAQ seed is MIT):
  * v2fly/domain-list-community (DLC, MIT) is the only declared upstream.
    Single-brand categories are "whole" candidates, aggregate categories
    are "diff" candidates -- both still land in a review CSV and require
    a human to set confirmed=yes before apply_review.py will merge them.
  * SukkaW/Surge (AGPL-3.0) and ACL4SSR (CC-BY-SA-4.0) are candidate
    discovery only: entries are labelled with their licence and must be
    independently verified (own logs/DNS/CT) before entering the seed.

Fetched files are cached under .cache/upstream/ (gitignored). Requests are
serial with a pause; HTTP 429 stops that host immediately.
"""
import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import generator as gen
import log_import as li

DLC_RAW = "https://raw.githubusercontent.com/v2fly/domain-list-community/master/data/"
SUKKA_RAW = "https://raw.githubusercontent.com/SukkaW/Surge/master/"
ACL_RAW = "https://raw.githubusercontent.com/ACL4SSR/ACL4SSR/master/"

# category -> (mode, [dlc category files]); mode: whole | diff | none
# Aggregate categories are never whole-table (see QAQ转向评估 §三).
# Mainland China domains are not collected (GEOIP CN fallback instead):
# no *CN/China* categories, and @!cn filters mainland entries out of
# whole-table candidates; .cn candidates are dropped in candidate_rows.
DLC_MAP = {
    "AI": ("diff", ["category-ai-!cn"]),
    "Advertising": ("diff", ["category-ads-all"]),
    "Anthropic": ("whole", ["anthropic"]),
    "Apple": ("diff", ["apple@!cn", "apple-dev", "apple-pki", "apple-update",
                       "apple-music", "apple-tvplus", "apple-podcasts",
                       "apple-intelligence"]),
    "Bahamut": ("whole", ["bahamut"]),
    "Crypto": ("diff", ["category-cryptocurrency"]),
    "Discord": ("whole", ["discord"]),
    "Disney": ("whole", ["disney"]),
    "Game": ("diff", ["category-games", "category-game-platforms-download"]),
    "GitHub": ("whole", ["github"]),
    "GlobalMedia": ("diff", ["category-media"]),
    "Google": ("diff", ["google", "google-deepmind", "googlefcm"]),
    "Hulu": ("whole", ["hulu"]),
    "Kaspersky": ("whole", ["kaspersky@!cn"]),
    "LAN": ("none", []),
    "Line": ("whole", ["line"]),
    "Max": ("whole", ["hbo"]),
    "Meta": ("diff", ["facebook", "instagram", "threads"]),
    "Microsoft": ("diff", ["microsoft", "onedrive", "bing", "azure", "xbox"]),
    "Netflix": ("whole", ["netflix"]),
    "Nvidia": ("whole", ["nvidia@!cn"]),
    "OpenAI": ("whole", ["openai"]),
    "PayPal": ("whole", ["paypal"]),
    "PrimeVideo": ("whole", ["primevideo@!cn"]),
    "Reddit": ("whole", ["reddit"]),
    "Signal": ("whole", ["signal"]),
    "Speedtest": ("diff", ["category-speedtest"]),
    "Spotify": ("whole", ["spotify"]),
    "Steam": ("whole", ["steam@!cn"]),
    "Telegram": ("whole", ["telegram"]),
    "TikTok": ("whole", ["tiktok"]),
    "Twitch": ("whole", ["twitch"]),
    "Twitter": ("whole", ["twitter"]),
    "WhatsApp": ("whole", ["whatsapp"]),
    # Foreign common services / streaming added 2026-12-20. Over-gate
    # DLC categories (adobe/amazon/ebay/youtube >60 net) are diff-only:
    # seed holds a manual official core, the rest stays candidate-only.
    "Pinterest": ("whole", ["pinterest"]),
    "LinkedIn": ("whole", ["linkedin"]),
    "Snapchat": ("whole", ["snap"]),
    "Dropbox": ("whole", ["dropbox"]),
    "Notion": ("whole", ["notion"]),
    "Zoom": ("whole", ["zoom@!cn"]),
    "Slack": ("whole", ["slack"]),
    "Wikipedia": ("whole", ["wikimedia"]),
    "Adobe": ("diff", ["adobe"]),
    "Amazon": ("diff", ["amazon@!cn"]),
    "eBay": ("diff", ["ebay"]),
    "YouTube": ("diff", ["youtube@!cn"]),
    "AppleTV": ("whole", ["apple-tvplus"]),
    "Crunchyroll": ("none", []),  # no DLC category; manual official core
    "Viki": ("none", []),
    "BBC": ("whole", ["bbc"]),
    "Vimeo": ("whole", ["vimeo"]),
    "SoundCloud": ("whole", ["soundcloud"]),
    "Dailymotion": ("whole", ["dailymotion"]),
    # Region-limited streaming (never in GlobalMedia aggregate).
    "ParamountPlus": ("diff", ["cbs"]),  # brand-adjacent, candidate only
    "Peacock": ("diff", ["nbcuniversal"]),
    "DAZN": ("whole", ["dazn"]),
    "AbemaTV": ("whole", ["abema"]),
    "Viu": ("whole", ["viu"]),
    "WeTV": ("none", []),
    # Bilibili international only: bilibili/bilibili-cdn files are
    # mostly mainland (unmarked lines are mainland-shared CDN), so
    # they must never be a candidate source; the @!cn-marked intl
    # entries were hand-picked into the seed.
    "BilibiliIntl": ("none", []),
}
# Candidate-discovery only (licence-labelled, never declared upstream).
DISCOVERY_MAP = {
    "sukka": {
        "license": "AGPL-3.0", "base": SUKKA_RAW,
        "files": {
            "AI": ["Source/non_ip/ai.conf"],
            "Apple": ["Source/non_ip/apple_services.conf",
                      "Source/non_ip/apple_intelligence.conf"],
            "Game": ["Source/domainset/game-download.conf"],
            "Speedtest": ["Source/domainset/speedtest.conf"],
        },
    },
    "acl4ssr": {
        "license": "CC-BY-SA-4.0", "base": ACL_RAW,
        "files": {
            "AI": ["Clash/Ruleset/AI.list"],
            "Anthropic": ["Clash/Ruleset/ClaudeAI.list"],
            "Apple": ["Clash/Apple.list"],
            "Game": ["Clash/Ruleset/GameDownload.list"],
            "OpenAI": ["Clash/Ruleset/OpenAi.list"],
        },
    },
}


class RateLimited(Exception):
    pass


def fetch(url, cache_dir, offline=False, pause=0.25):
    """Cache-first fetch. 429 stops the host (raises RateLimited)."""
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", url.split("://", 1)[1])
    cached = Path(cache_dir) / name
    if cached.is_file():
        return cached.read_text(encoding="utf-8", errors="ignore")
    if offline:
        raise FileNotFoundError(f"offline and not cached: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "qaq-candidates"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RateLimited(url) from e
        raise
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(text, encoding="utf-8")
    if pause:
        time.sleep(pause)
    return text


def parse_dlc(text, attr=None, exclude_attrs=()):
    """Parse one DLC data file -> (entries, includes).

    entry: (type, value); bare lines and domain: are DOMAIN-SUFFIX,
    full: is exact DOMAIN, keyword: DOMAIN-KEYWORD, regexp: is skipped
    (counted in the returned entries as ('REGEXP-SKIPPED', value)).
    attr: keep only lines carrying @attr; attr='!cn' keeps lines
    without @cn. exclude_attrs: drop lines carrying any of these
    (sync drops @cn mainland and @ads). include: lines are returned
    for the caller to expand.
    """
    entries, includes = [], []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        head, attrs = parts[0], [p[1:] for p in parts[1:] if p.startswith("@")]
        if head.startswith("include:"):
            includes.append(head[len("include:"):])
            continue
        if any(a in attrs for a in exclude_attrs):
            continue
        if attr:
            if attr.startswith("!"):
                if attr[1:] in attrs:
                    continue
            elif attr not in attrs:
                continue
        if head.startswith("full:"):
            entries.append(("DOMAIN", head[5:].lower()))
        elif head.startswith("domain:"):
            entries.append(("DOMAIN-SUFFIX", head[7:].lower()))
        elif head.startswith("keyword:"):
            entries.append(("DOMAIN-KEYWORD", head[8:].lower()))
        elif head.startswith("regexp:"):
            entries.append(("REGEXP-SKIPPED", head[7:]))
        elif ":" not in head:
            entries.append(("DOMAIN-SUFFIX", head.lower()))
    return entries, includes


def dlc_entries(name, cache_dir, offline=False, _seen=None):
    """Expand a DLC category (with @attr and include:) to entry tuples."""
    _seen = _seen or set()
    if name in _seen:
        return []
    _seen.add(name)
    base, _, attr = name.partition("@")
    text = fetch(DLC_RAW + base, cache_dir, offline)
    entries, includes = parse_dlc(text, attr or None)
    for inc in includes:
        entries += dlc_entries(inc, cache_dir, offline, _seen)
    return entries


def parse_rule_list(text):
    """Parse Surge/Clash two-field lists and domainset files."""
    entries = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        if "," in line:
            t, v = [x.strip() for x in line.split(",", 2)[:2]]
            t = t.upper()
            if t in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD",
                     "IP-CIDR", "IP-CIDR6"):
                entries.append((t, v.lower()))
        elif re.fullmatch(r"\.?[a-z0-9.-]+\.[a-z]{2,}", line, re.I):
            if line.startswith("."):
                entries.append(("DOMAIN-SUFFIX", line[1:].lower()))
            else:
                entries.append(("DOMAIN", line.lower()))
    return entries


def seed_coverage(seed_path):
    data = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    entries = gen.expand_seed(data)
    suffixes = [e["value"].lower() for e in entries
                if e["type"] == "DOMAIN-SUFFIX"]
    exact = {e["value"].lower() for e in entries if e["type"] == "DOMAIN"}
    keywords = [e["value"].lower() for e in entries
                if e["type"] == "DOMAIN-KEYWORD"]
    routes = {}
    if isinstance(data, dict):
        routes = {c: s.get("route", "Proxy") for c, s in data.items()
                  if isinstance(s, dict)}
    return suffixes, exact, keywords, routes


def candidate_rows(source, categories, seed_path, cache_dir, offline=False):
    suffixes, exact, keywords, routes = seed_coverage(seed_path)
    rows, seen_keys = [], set()

    def add(cat, mode, lic, origin, entries):
        for rtype, value in entries:
            if rtype == "REGEXP-SKIPPED":
                continue
            if rtype in ("DOMAIN", "DOMAIN-SUFFIX") and li.covered(
                    value, suffixes, exact, keywords):
                continue
            if rtype == "DOMAIN-KEYWORD" and value in keywords:
                continue
            if value.endswith(".cn") or ".cn." in value:
                continue  # mainland: GEOIP CN fallback, never collected
            key = (cat, rtype, value)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            rows.append({
                "seen": "", "suggestion": f"{source}:{mode}",
                "suggested_category": cat, "category": cat,
                "route": routes.get(cat, "Proxy"), "type": rtype,
                "value": value, "confirmed": "",
                "reason": f"{origin} ({lic}); review before merging",
                "source": origin, "license": lic, "mode": mode,
            })

    if source == "dlc":
        for cat in categories:
            mode, files = DLC_MAP.get(cat, ("none", []))
            for f in files:
                add(cat, mode, "MIT", f"v2fly/domain-list-community data/{f}",
                    dlc_entries(f, cache_dir, offline))
    else:
        spec = DISCOVERY_MAP[source]
        for cat in categories:
            for f in spec["files"].get(cat, []):
                text = fetch(spec["base"] + f, cache_dir, offline)
                add(cat, "discover", spec["license"],
                    f"{source} {f}", parse_rule_list(text))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", choices=["dlc", "sukka", "acl4ssr", "all"],
                    default="dlc")
    ap.add_argument("--categories", help="comma list; default all mapped")
    ap.add_argument("--seed", default="data/seed.json")
    ap.add_argument("--out", default="review-upstream.csv")
    ap.add_argument("--cache-dir", default=".cache/upstream")
    ap.add_argument("--offline", action="store_true",
                    help="cache only, no network")
    args = ap.parse_args()

    categories = (args.categories.split(",") if args.categories
                  else sorted(DLC_MAP))
    sources = ["dlc", "sukka", "acl4ssr"] if args.source == "all" \
        else [args.source]
    rows = []
    for src in sources:
        try:
            rows += candidate_rows(src, categories, args.seed,
                                   args.cache_dir, args.offline)
        except RateLimited as e:
            print(f"429 from {e}; stopping this host, keeping rows so far",
                  file=sys.stderr)
            break
        except (urllib.error.URLError, FileNotFoundError) as e:
            print(f"WARN {src}: {e}", file=sys.stderr)
    fields = ["seen", "suggestion", "suggested_category", "category",
              "route", "type", "value", "confirmed", "reason",
              "source", "license", "mode"]
    with Path(args.out).open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} candidates -> {args.out} "
          f"(set confirmed=yes on rows to merge, then apply_review.py)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
