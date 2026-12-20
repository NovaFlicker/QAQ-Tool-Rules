#!/usr/bin/env python3
"""Merge human-confirmed candidates into data/seed.json.

  python3 apply_review.py review.csv [--seed data/seed.json] [--dry-run]
  python3 apply_review.py candidates.json

Only rows you actually classified are merged: category must not be "Unknown"
(rows marked SKIP are also skipped). Route is NOT a merge decision — rule
files are policy-free; the route only seeds the suggested policy in the
reference snippets, so an empty/REVIEW route inherits the category's
existing route (or "Proxy" for a new category) and you override it in
your own client config when referencing the rule set.
A timestamped backup of the seed file is written before any change.
After merging, rerun generator.py to rebuild the five-client outputs.
"""
import argparse
import csv
import json
import shutil
import sys
import time
from pathlib import Path

TYPE_TO_KEY = {"DOMAIN-SUFFIX": "suffix", "DOMAIN": "domain",
               "DOMAIN-KEYWORD": "keyword", "IP-CIDR": "ip", "IP-CIDR6": "ip"}


def record_rejects(path, values):
    """Persist SKIP decisions locally so log_import stops re-suggesting."""
    existing = set()
    if path and Path(path).is_file():
        existing = {ln.strip() for ln in
                    Path(path).read_text(encoding="utf-8").splitlines()}
    new = [v for v in values if v and v not in existing]
    if new and path:
        with Path(path).open("a", encoding="utf-8") as f:
            for v in new:
                f.write(v + "\n")
    return new


def load_candidates(path):
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    return json.loads(path.read_text(encoding="utf-8"))


def merge(seed, candidates):
    merged, skipped = [], []
    for c in candidates:
        cat = (c.get("category") or "").strip()
        route = (c.get("route") or "").strip()
        rtype = (c.get("type") or "").strip()
        value = (c.get("value") or "").strip().lower()
        if not cat or cat == "Unknown" or route == "SKIP":
            skipped.append((value, "未分类或标记跳过"))
            continue
        # Upstream candidate lists carry a confirmed column: nothing from
        # an upstream diff merges until a human sets confirmed=yes.
        if "confirmed" in c and str(c.get("confirmed") or "").strip().lower() \
                not in ("yes", "true", "1", "y"):
            skipped.append((value, "未确认（confirmed 非 yes）"))
            continue
        # A route that conflicts with the category's stored route is a
        # review mistake, not a merge decision: skip and surface it.
        existing_route = seed.get(cat, {}).get("route")
        if existing_route and route and route not in ("REVIEW", existing_route):
            skipped.append((value, f"route 与分类现有 {existing_route} 冲突"))
            continue
        if rtype not in TYPE_TO_KEY or not value:
            skipped.append((value, f"不支持的类型 {rtype}"))
            continue
        # Route only matters when creating a category (snippet suggestion);
        # for existing categories the stored route wins and is not a conflict.
        default_route = route if route and route != "REVIEW" else "Proxy"
        spec = seed.setdefault(cat, {"route": default_route})
        # Exact hosts from upstream full: lines keep full: provenance.
        key = "full" if (c.get("full") or "").strip().lower() in (
            "yes", "true", "1") and rtype == "DOMAIN" else TYPE_TO_KEY[rtype]
        bucket = spec.setdefault(key, [])
        if value in bucket:
            skipped.append((value, "已存在"))
            continue
        bucket.append(value)
        bucket.sort()
        merged.append((cat, rtype, value))
    return merged, skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("candidates", help="review.csv or candidates.json")
    ap.add_argument("--seed", default="data/seed.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--reject-file", default="rejected.local.txt",
                    help="local-only file recording SKIP decisions")
    args = ap.parse_args()

    seed_path = Path(args.seed)
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    merged, skipped = merge(seed, load_candidates(Path(args.candidates)))

    for cat, rtype, value in merged:
        print(f"  + {cat}: {rtype},{value}")
    for value, why in skipped:
        print(f"  - skip {value}: {why}")
    print(f"merged {len(merged)}, skipped {len(skipped)}")
    if not args.dry_run:
        rejects = [str(c.get("value") or "").strip().lower()
                   for c in load_candidates(Path(args.candidates))
                   if (c.get("route") or "").strip() == "SKIP"]
        recorded = record_rejects(args.reject_file, rejects)
        if recorded:
            print(f"recorded {len(recorded)} rejects -> {args.reject_file}")
    if merged and not args.dry_run:
        backup = seed_path.with_suffix(f".json.bak-{time.strftime('%Y%m%d%H%M%S')}")
        shutil.copy(seed_path, backup)
        seed_path.write_text(json.dumps(seed, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        print(f"seed updated, backup at {backup}; now rerun generator.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
