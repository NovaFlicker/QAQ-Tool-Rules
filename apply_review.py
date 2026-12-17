#!/usr/bin/env python3
"""Merge human-confirmed candidates into data/seed.json.

  python3 apply_review.py review.csv [--seed data/seed.json] [--dry-run]
  python3 apply_review.py candidates.json

Only rows you actually decided are merged: category must not be "Unknown"
and route must not be "REVIEW". Everything else is reported and skipped.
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
        if not cat or cat == "Unknown" or not route or route == "REVIEW":
            skipped.append((value, "未确认（category/route 未填写）"))
            continue
        if rtype not in TYPE_TO_KEY or not value:
            skipped.append((value, f"不支持的类型 {rtype}"))
            continue
        spec = seed.setdefault(cat, {"route": route})
        if spec.get("route") != route:
            skipped.append((value, f"分类 {cat} 已有 route={spec.get('route')}，"
                                   f"与填写的 {route} 冲突，请改分类名"))
            continue
        bucket = spec.setdefault(TYPE_TO_KEY[rtype], [])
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
    args = ap.parse_args()

    seed_path = Path(args.seed)
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    merged, skipped = merge(seed, load_candidates(Path(args.candidates)))

    for cat, rtype, value in merged:
        print(f"  + {cat}: {rtype},{value}")
    for value, why in skipped:
        print(f"  - skip {value}: {why}")
    print(f"merged {len(merged)}, skipped {len(skipped)}")
    if merged and not args.dry_run:
        backup = seed_path.with_suffix(f".json.bak-{time.strftime('%Y%m%d%H%M%S')}")
        shutil.copy(seed_path, backup)
        seed_path.write_text(json.dumps(seed, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
        print(f"seed updated, backup at {backup}; now rerun generator.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
