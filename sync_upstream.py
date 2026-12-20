#!/usr/bin/env python3
"""Weekly upstream sync: v2fly DLC -> seed (whole categories only).

  python3 sync_upstream.py [--seed data/seed.json] [--dry-run]
      [--report sync-report.json] [--categories OpenAI,Netflix]

Policy (Master, 2026-12-20: run weekly, sync upstream):
  * "whole" single-brand categories follow DLC automatically: entries
    previously added from DLC (source "dlc:*") are added/removed to
    match upstream. Plain (hand-curated) and manual:/log-extract
    entries are NEVER removed by sync.
  * "diff" aggregate categories are never auto-merged; sync only
    counts/reports new candidates for human review.
  * Mainland China domains are never collected (GEOIP CN fallback):
    @cn / @ads lines and .cn values are dropped, as in
    upstream_candidates.py.
  * Safety gates per category: gross change (added+removed) > 60, or
    the category would shrink by >30%, or upstream is empty/fetch
    fails -> skip that category untouched and report it. HTTP 429
    aborts the whole sync without writing.
  * Logs print counts only, never domain details. The JSON report
    (for review/artifact) carries the candidate values.

Exit codes: 0 ok (skips allowed, see report), 2 fetch/429 abort,
3 seed validation failed after sync (seed not written).
"""
import argparse
import concurrent.futures
import copy
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import generator as gen
import upstream_candidates as uc

MAX_GROSS_CHANGE = 60
MAX_DROP_RATIO = 0.30
KEY_OF = {"DOMAIN-SUFFIX": "suffix", "DOMAIN": "full",
          "DOMAIN-KEYWORD": "keyword"}
TYPE_OF = {"suffix": "DOMAIN-SUFFIX", "domain": "DOMAIN",
           "full": "DOMAIN", "keyword": "DOMAIN-KEYWORD", "ip": "IP-CIDR"}


_FETCH_CACHE = {}


def fetch_fresh(url, pause=0.05):
    # Per-run cache only: include: trees overlap heavily between
    # categories; never reuse across runs (weekly sync must be fresh).
    if url in _FETCH_CACHE:
        return _FETCH_CACHE[url]
    req = urllib.request.Request(url, headers={"User-Agent": "qaq-sync"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode("utf-8", errors="ignore")
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise uc.RateLimited(url) from e
        raise
    if pause:
        time.sleep(pause)
    _FETCH_CACHE[url] = text
    return text


def dlc_entries_fresh(name, _seen=None, fetch=fetch_fresh):
    """Expand a DLC category live (no cache), dropping @cn/@ads lines."""
    _seen = _seen or set()
    if name in _seen:
        return []
    _seen.add(name)
    base, _, attr = name.partition("@")
    entries, includes = uc.parse_dlc(
        fetch(uc.DLC_RAW + base), attr or None, exclude_attrs=("cn", "ads"))
    for inc in includes:
        entries += dlc_entries_fresh(inc, _seen, fetch)
    return entries


def usable(entries):
    """Filter upstream tuples to seed-acceptable (type, value) set."""
    out = set()
    for rtype, value in entries:
        if rtype not in KEY_OF:
            continue  # REGEXP-SKIPPED etc.
        if value.endswith(".cn") or ".cn." in value:
            continue  # mainland: GEOIP CN fallback, never collected
        try:
            gen.validate({"type": rtype, "value": value})
        except ValueError:
            continue  # shared-CDN suffix, short keyword, bad domain
        out.add((rtype, value))
    return out


def _item_value(item):
    return item["value"] if isinstance(item, dict) else item


def _item_source(item):
    return item.get("source", "") if isinstance(item, dict) else ""


def category_items(spec):
    """[(key, item, (type, value))] for every seed entry in a category."""
    rows = []
    for key in ("suffix", "domain", "full", "keyword", "ip"):
        for item in spec.get(key, []):
            rows.append((key, item, (TYPE_OF[key], _item_value(item).lower())))
    return rows


def covered(entry, suffixes, exact, keywords):
    rtype, value = entry
    if rtype == "DOMAIN-KEYWORD":
        return value in keywords
    if value in exact:
        return True
    return any(value == s or value.endswith("." + s) for s in suffixes)


def sync_category(cat, spec, upstream, files, other_coverage=None):
    """Return (new_spec, added, removed, skip_reason). Pure function.

    other_coverage: (suffixes, exact, keywords) already collected by
    other categories; upstream entries covered there are not added
    again (no cross-category duplicates from sync).
    """
    rows = category_items(spec)
    preserved = [(k, it, e) for k, it, e in rows
                 if not _item_source(it).startswith("dlc:")]
    managed = [(k, it, e) for k, it, e in rows
               if _item_source(it).startswith("dlc:")]
    suffixes = [e[1] for _, _, e in preserved if e[0] == "DOMAIN-SUFFIX"]
    exact = {e[1] for _, _, e in preserved if e[0] == "DOMAIN"}
    keywords = [e[1] for _, _, e in preserved if e[0] == "DOMAIN-KEYWORD"]
    if other_coverage:
        suffixes += other_coverage[0]
        exact |= other_coverage[1]
        keywords += other_coverage[2]

    kept_managed = [(k, it, e) for k, it, e in managed if e in upstream]
    removed = [e for _, _, e in managed if e not in upstream]
    have = {e for _, _, e in preserved} | {e for _, _, e in kept_managed}
    added = sorted(e for e in upstream
                   if e not in have
                   and not covered(e, suffixes, exact, keywords))

    old_total = len(rows)
    new_total = len(preserved) + len(kept_managed) + len(added)
    if not upstream:
        return spec, [], [], "upstream empty"
    if len(added) + len(removed) > MAX_GROSS_CHANGE:
        return spec, added, removed, (
            f"gross change {len(added) + len(removed)} > {MAX_GROSS_CHANGE}")
    if old_total and new_total < old_total * (1 - MAX_DROP_RATIO):
        return spec, added, removed, (
            f"drop {old_total}->{new_total} exceeds {MAX_DROP_RATIO:.0%}")

    new_spec = {k: v for k, v in spec.items()
                if k not in ("suffix", "domain", "full", "keyword", "ip")}
    buckets = {}
    for key, item, _ in preserved + kept_managed:
        buckets.setdefault(key, []).append(item)
    source = "dlc:" + "+".join(f.partition("@")[0] for f in files)
    for rtype, value in added:
        buckets.setdefault(KEY_OF[rtype], []).append(
            {"value": value, "source": source})
    for key, items in buckets.items():
        items.sort(key=lambda it: _item_value(it).lower())
        new_spec[key] = items
    return new_spec, added, removed, None


def diff_candidates(spec, upstream):
    rows = category_items(spec)
    suffixes = [e[1] for _, _, e in rows if e[0] == "DOMAIN-SUFFIX"]
    exact = {e[1] for _, _, e in rows if e[0] == "DOMAIN"}
    keywords = [e[1] for _, _, e in rows if e[0] == "DOMAIN-KEYWORD"]
    have = {e for _, _, e in rows}
    return sorted(e for e in upstream
                  if e not in have
                  and not covered(e, suffixes, exact, keywords))


def _upstream_for(files, fetch):
    upstream = set()
    for f in files:
        upstream |= usable(dlc_entries_fresh(f, fetch=fetch))
    return upstream


def sync(seed, categories=None, fetch=fetch_fresh):
    """Sync seed dict in place-copy; return (new_seed, report).

    Categories fetch concurrently (include trees are wide); a 429
    anywhere aborts the whole sync before anything is written.
    """
    new_seed = copy.deepcopy(seed)
    report = {"synced": {}, "skipped": {}, "diff_candidates": {},
              "fetch_failed": {}}
    cats = [c for c in (categories or sorted(uc.DLC_MAP))
            if uc.DLC_MAP.get(c, ("none", []))[0] != "none" and c in seed]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(_upstream_for, uc.DLC_MAP[c][1], fetch): c
                   for c in cats}
        upstream_by_cat = {}
        for fut in concurrent.futures.as_completed(futures):
            cat = futures[fut]
            try:
                upstream_by_cat[cat] = fut.result()
            except uc.RateLimited:
                raise
            except Exception as e:  # fetch/parse failure: skip, keep old
                report["fetch_failed"][cat] = str(e)
    for cat in cats:
        if cat not in upstream_by_cat:
            continue
        mode, files = uc.DLC_MAP[cat]
        upstream = upstream_by_cat[cat]
        if mode == "diff":
            cands = diff_candidates(seed[cat], upstream)
            report["diff_candidates"][cat] = {
                "count": len(cands),
                "values": [f"{t},{v}" for t, v in cands[:200]],
                "values_truncated": len(cands) > 200}
            continue
        other = ([], set(), [])
        for oc, ospec in seed.items():
            if oc == cat or oc.startswith("_") or not isinstance(ospec, dict):
                continue
            for _, _, e in category_items(ospec):
                if e[0] == "DOMAIN-SUFFIX":
                    other[0].append(e[1])
                elif e[0] == "DOMAIN":
                    other[1].add(e[1])
                elif e[0] == "DOMAIN-KEYWORD":
                    other[2].append(e[1])
        new_spec, added, removed, skip = sync_category(
            cat, seed[cat], upstream, files, other_coverage=other)
        if skip:
            report["skipped"][cat] = {
                "reason": skip, "would_add": len(added),
                "would_remove": len(removed)}
            continue
        new_seed[cat] = new_spec
        if added or removed:
            report["synced"][cat] = {
                "added": len(added), "removed": len(removed),
                "added_values": [f"{t},{v}" for t, v in added],
                "removed_values": [f"{t},{v}" for t, v in sorted(removed)]}
    return new_seed, report


def summary_line(report):
    added = sum(v["added"] for v in report["synced"].values())
    removed = sum(v["removed"] for v in report["synced"].values())
    cands = sum(v["count"] for v in report["diff_candidates"].values())
    return (f"sync: {len(report['synced'])} categories changed "
            f"(+{added}/-{removed}), {len(report['skipped'])} skipped, "
            f"{len(report['fetch_failed'])} fetch-failed, "
            f"{cands} diff candidates for review")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", default="data/seed.json")
    ap.add_argument("--dry-run", action="store_true",
                    help="report only, do not write the seed")
    ap.add_argument("--report", default="sync-report.json")
    ap.add_argument("--categories", help="comma list; default all mapped")
    args = ap.parse_args()

    seed = json.loads(Path(args.seed).read_text(encoding="utf-8"))
    categories = args.categories.split(",") if args.categories else None
    try:
        new_seed, report = sync(seed, categories)
    except uc.RateLimited as e:
        print(f"429 from {e}; aborting sync, seed untouched",
              file=sys.stderr)
        return 2
    # Validate the whole synced seed before writing anything.
    try:
        entries = gen.dedupe_and_subsume(
            [gen.validate(dict(e)) for e in gen.expand_seed(new_seed)])
    except ValueError as e:
        print(f"synced seed invalid, not written: {e}", file=sys.stderr)
        return 3
    Path(args.report).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(summary_line(report))
    print(f"canonical rules after sync: {len(entries)}")
    for cat, info in sorted(report["skipped"].items()):
        print(f"skipped {cat}: {info['reason']} "
              f"(would +{info['would_add']}/-{info['would_remove']})")
    for cat in sorted(report["fetch_failed"]):
        print(f"fetch failed {cat} (kept old entries)")
    if args.dry_run:
        print("dry-run: seed not written")
        return 0
    Path(args.seed).write_text(
        json.dumps(new_seed, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"seed written: {args.seed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
