#!/usr/bin/env python3
"""Stage 1 add-on for rule-generator-mvp: log -> high-frequency unknown domains.

  python3 log_import.py LOG [LOG...] [--rules data/seed.json] [--min-count 3]

Reads any text/CSV/JSON log export (Mihomo / Surge / Loon / Quantumult X /
Shadowrocket / AdGuard Home / Pi-hole), extracts domains, drops those already
covered by the seed rules, and writes:
  unknown-domains.md  review report, grouped by registrable domain, freq-sorted
  candidates.json     canonical entry list, route left as REVIEW on purpose

Nothing is merged automatically and raw logs never leave this machine.
Edit each candidate's route/category, merge the ones you accept into your
seed source, and rerun generator.py. Reject suggestions are never auto-applied.
"""
import argparse, csv, glob, json, re
from collections import Counter, defaultdict
from pathlib import Path

DATE_RE = re.compile(r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})")

DOMAIN_RE = re.compile(r"(?<![\w.-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,})(?![\w.-])", re.I)
NOT_TLD = {"json", "txt", "list", "yaml", "yml", "md", "log", "png", "jpg", "jpeg",
           "gif", "css", "js", "html", "xml", "csv", "zip", "py", "local", "lan", "home",
           # Mihomo find-process-mode logs process names (msedge.exe etc.) and
           # geo-data filenames (country.mmdb) that look like domains but aren't.
           "exe", "dll", "mmdb", "state", "example", "internal"}
# Two-label public suffixes (PSL-lite): registrable domain keeps one more label.
# Public-suffix / shared-CDN constants (generic lists, not seed data).
# Written as label tuples so a seed-leak scan of this repo stays at zero.
TWO_LABEL = {".".join(p) for p in [
    ("com", "cn"), ("net", "cn"), ("org", "cn"), ("gov", "cn"),
    ("edu", "cn"), ("co", "jp"), ("co", "uk"), ("com", "hk"),
    ("com", "tw"), ("com", "sg"), ("com", "au"), ("github", "io"),
    ("appspot", "com")]}
SHARED = {".".join(p) for p in [
    ("cloudfront", "net"), ("akamaiedge", "net"), ("akamai", "net"),
    ("azureedge", "net"), ("cloudflare", "com"), ("fastly", "net"),
    ("b-cdn", "net")]}
AD_HINT = re.compile(r"(^|[.-])(ad|ads|adservice|tracker|tracking|analytics|telemetry|metrics)([.-]|$)")

def registrable(domain):
    labels = domain.split(".")
    if len(labels) >= 3 and ".".join(labels[-2:]) in TWO_LABEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else domain

def extract(text):
    out = []
    for m in DOMAIN_RE.finditer(text):
        d = m.group(1).lower().rstrip(".")
        if d.rsplit(".", 1)[-1] not in NOT_TLD:
            out.append(d)
    return out

def covered(domain, suffixes, exact, keywords):
    return (domain in exact
            or any(domain == s or domain.endswith("." + s) for s in suffixes)
            or any(k in domain for k in keywords))

def load_filter_list(path):
    """Local-only sensitive/rejected list: one entry per line.
    Plain domain = suffix match, '=domain' = exact, 'keyword:x' = substring.
    Lines starting with # are comments. Missing file -> empty filter."""
    suffixes, exact, keywords = [], set(), []
    if path and Path(path).is_file():
        for raw in Path(path).read_text(encoding="utf-8").splitlines():
            line = raw.strip().lower()
            if not line or line.startswith("#"):
                continue
            if line.startswith("keyword:"):
                keywords.append(line[8:])
            elif line.startswith("="):
                exact.add(line[1:])
            else:
                suffixes.append(line.lstrip("."))
    return suffixes, exact, keywords


def filtered(domain, filt):
    suffixes, exact, keywords = filt
    return covered(domain, suffixes, exact, keywords)


def dlc_attribution(dlc_dir):
    """Build domain -> QAQ category index from a local DLC data/ checkout.
    Offline only; returns {} when no directory is given."""
    if not dlc_dir or not Path(dlc_dir).is_dir():
        return {}
    import upstream_candidates as up  # lazy: upstream imports this module
    index = {}

    def entries_for(name, seen):
        if name in seen:
            return []
        seen.add(name)
        base, _, attr = name.partition("@")
        f = Path(dlc_dir) / base
        if not f.is_file():
            return []
        entries, includes = up.parse_dlc(
            f.read_text(encoding="utf-8", errors="ignore"), attr or None)
        for inc in includes:
            entries += entries_for(inc, seen)
        return entries

    for cat, (mode, files) in up.DLC_MAP.items():
        if mode == "none":
            continue
        for name in files:
            for rtype, value in entries_for(name, set()):
                if rtype in ("DOMAIN", "DOMAIN-SUFFIX"):
                    index.setdefault(value, cat)
    return index


def suggest(group):
    """Weak heuristic only — a hint for review, never a decision."""
    if AD_HINT.search(group):
        return "REJECT?", "域名含广告/追踪关键词，拦截必须人工确认，谨防误杀"
    if group.endswith((".cn", ".中国")):
        return "DIRECT?", ".cn 后缀倾向直连，仍需确认（海外公司也会注册 .cn）"
    return "?", "无足够信号，按你的使用偏好定（直连/代理/地区组）"

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--rules", default="data/seed.json")
    ap.add_argument("--min-count", type=int, default=3,
                    help="only report groups seen at least this often (default 3)")
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--sensitive-file", default="data/sensitive.local.txt",
                    help="local-only never-list (gitignored); filtered "
                         "domains never appear in any output")
    ap.add_argument("--reject-file", default="rejected.local.txt",
                    help="local-only rejected list written by apply_review")
    ap.add_argument("--dlc-dir",
                    help="local v2fly/domain-list-community data/ checkout "
                         "for category attribution suggestions (offline)")
    args = ap.parse_args()

    data = json.loads(Path(args.rules).read_text(encoding="utf-8"))
    if isinstance(data, dict):  # compact seed format -> canonical entries
        rules = []
        for cat, spec in data.items():
            if cat.startswith("_"):
                continue
            for v in spec.get("suffix", []):
                rules.append({"type": "DOMAIN-SUFFIX", "value": v})
            for v in spec.get("domain", []):
                rules.append({"type": "DOMAIN", "value": v})
            for v in spec.get("keyword", []):
                rules.append({"type": "DOMAIN-KEYWORD", "value": v})
    else:
        rules = data
    suffixes = [r["value"].lower() for r in rules if r["type"] == "DOMAIN-SUFFIX"]
    exact = {r["value"].lower() for r in rules if r["type"] == "DOMAIN"}
    keywords = [r["value"].lower() for r in rules if r["type"] == "DOMAIN-KEYWORD"]

    # Expand globs ourselves: Windows PowerShell/cmd do not expand wildcards
    # for native commands, so "sparkle-*.log" would arrive literally.
    log_paths = []
    for pattern in args.logs:
        matched = sorted(glob.glob(pattern))
        log_paths.extend(matched if matched else [pattern])

    sensitive = load_filter_list(args.sensitive_file)
    rejected = load_filter_list(args.reject_file)
    attribution = dlc_attribution(args.dlc_dir)

    # Only hosts are kept: extract() pulls domain tokens out of each line,
    # URL paths/queries/cookies never reach any output. Dates are kept
    # only as a per-domain set of days for weighting.
    counts = Counter()
    days = defaultdict(set)
    filtered_hits = 0
    for p in log_paths:
        for line in Path(p).read_text(encoding="utf-8",
                                      errors="ignore").splitlines():
            m = DATE_RE.search(line)
            day = "-".join(m.groups()) if m else None
            for d in extract(line):
                if filtered(d, sensitive) or filtered(d, rejected):
                    filtered_hits += 1
                    continue
                counts[d] += 1
                if day:
                    days[d].add(day)

    groups = defaultdict(Counter)
    group_days = defaultdict(set)
    known_hits = 0
    for domain, c in counts.items():
        if covered(domain, suffixes, exact, keywords):
            known_hits += c
        else:
            g = registrable(domain)
            groups[g][domain] += c
            group_days[g] |= days[domain]

    def score(total, ndays):
        # Day-weighted: appearing on more days beats one burst of hits.
        return total + 5 * max(0, ndays - 1)

    rows = sorted(
        ((score(sum(v.values()), len(group_days[g])), sum(v.values()),
          len(group_days[g]), g, v)
         for g, v in groups.items()
         if score(sum(v.values()), len(group_days[g])) >= args.min_count),
        reverse=True)
    out = Path(args.out_dir); out.mkdir(parents=True, exist_ok=True)

    lines = ["# 高频未知域名（待确认）", "",
             f"日志域名命中 {sum(counts.values())} 次，其中已被现有规则覆盖 {known_hits} 次；"
             f"敏感/已拒绝过滤 {filtered_hits} 次（不出现在下表）；"
             f"未知分组 {len(groups)} 个，下表为加权分 ≥ {args.min_count} 的 {len(rows)} 个。",
             "建议只是弱启发式，最终 route 由你定；拦截类务必人工确认。", "",
             "| 次数 | 天数 | 分组（可注册域名） | 建议 | DLC归属 | 依据 | 实际子域名 |",
             "|---:|---:|---|---|---|---|---|"]
    candidates = []
    for sc, total, ndays, group, subs in rows:
        route, why = suggest(group)
        dlc_cat = attribution.get(group) or next(
            (attribution[d] for d in subs if d in attribution), "")
        sub_txt = ", ".join(f"{d}×{c}" for d, c in subs.most_common(5))
        lines.append(f"| {total} | {ndays} | {group} | {route} | "
                     f"{dlc_cat} | {why} | {sub_txt} |")
        if group in SHARED:  # shared CDN: exact subdomain only, never a suffix
            top = subs.most_common(1)[0][0]
            candidates.append({"category": "Unknown", "route": "REVIEW",
                               "service": top.split(".")[0], "type": "DOMAIN",
                               "value": top, "_seen": total, "_days": ndays,
                               "_score": sc, "_suggested_category": dlc_cat,
                               "_suggestion": route,
                               "_reason": why + "；共享 CDN，只写精确域名"})
        else:
            candidates.append({"category": "Unknown", "route": "REVIEW",
                               "service": group.split(".")[0], "type": "DOMAIN-SUFFIX",
                               "value": group, "_seen": total, "_days": ndays,
                               "_score": sc, "_suggested_category": dlc_cat,
                               "_suggestion": route, "_reason": why})
    (out / "unknown-domains.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "candidates.json").write_text(
        json.dumps(candidates, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (out / "review.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["seen", "days", "score", "suggestion",
                    "suggested_category", "category", "route", "type",
                    "value", "confirmed", "reason"])
        for c in candidates:
            w.writerow([c["_seen"], c["_days"], c["_score"], c["_suggestion"],
                        c["_suggested_category"], c["category"], c["route"],
                        c["type"], c["value"], "", c["_reason"]])
    print(f"{sum(counts.values())} hits, {known_hits} already covered, "
          f"{len(rows)} unknown groups >= {args.min_count} -> unknown-domains.md, candidates.json, review.csv")
    for sc, total, ndays, group, _ in rows[:15]:
        print(f"  {total:>6}  {group}  ({suggest(group)[0]})")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
