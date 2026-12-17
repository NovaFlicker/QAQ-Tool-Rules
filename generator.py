#!/usr/bin/env python3
"""Generate per-client rule sets from one canonical rule list.

Canonical input (JSON): a list of entries
  {"type": "DOMAIN-SUFFIX", "value": "google.com",
   "category": "Google", "route": "proxy", "service": "google"}

Supported canonical types:
  DOMAIN, DOMAIN-SUFFIX, DOMAIN-KEYWORD, IP-CIDR, IP-CIDR6,
  GEOIP, PROCESS-NAME, USER-AGENT

Outputs (per category):
  Mihomo/<Cat>.yaml           classical payload
  Mihomo/<Cat>_Domain.yaml    behavior: domain payload (exact + .suffix)
  Mihomo/<Cat>_IP.yaml        behavior: ipcidr payload (only if IP rules exist)
  QuantumultX/<Cat>.list      host/host-suffix/... with policy = category name
  Surge/<Cat>.list            two-field list, no policy
  Surge/<Cat>_Domain.txt      DOMAIN-SET file (exact + .suffix)
  Loon/<Cat>.list             two-field list, no policy
  Shadowrocket/<Cat>.list     two-field list, no policy
  Shadowrocket/<Cat>_Domain.list  DOMAIN-SET file

Plus snippets/ with reference lines for each client's main config.
Unsupported rule types for a client are dropped and reported, never emitted,
because an unknown type can make some clients reject the whole set.
"""
import argparse
import ipaddress
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(\.(?!-)[a-z0-9-]{1,63}(?<!-))+$"
)
TYPE_ORDER = [
    "DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD",
    "IP-CIDR", "IP-CIDR6", "GEOIP", "PROCESS-NAME", "USER-AGENT",
]
# Capability matrix: which canonical types each client accepts in a rule set.
CAPABILITIES = {
    "Mihomo": {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR",
               "IP-CIDR6", "GEOIP", "PROCESS-NAME"},
    "QuantumultX": {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR",
                    "IP-CIDR6", "GEOIP", "USER-AGENT"},
    "Surge": {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR",
              "IP-CIDR6", "GEOIP", "PROCESS-NAME", "USER-AGENT"},
    "Loon": {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR",
             "IP-CIDR6", "GEOIP", "USER-AGENT"},
    "Shadowrocket": {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR",
                     "IP-CIDR6", "GEOIP"},
}
QX_TYPE = {
    "DOMAIN": "host", "DOMAIN-SUFFIX": "host-suffix",
    "DOMAIN-KEYWORD": "host-keyword", "IP-CIDR": "ip-cidr",
    "IP-CIDR6": "ip6-cidr", "GEOIP": "geoip", "USER-AGENT": "user-agent",
}
IP_TYPES = {"IP-CIDR", "IP-CIDR6"}


def validate(entry):
    t, v = entry["type"], entry["value"]
    if t not in TYPE_ORDER:
        raise ValueError(f"unknown type: {entry}")
    if t in ("DOMAIN", "DOMAIN-SUFFIX"):
        v = v.lower().rstrip(".")
        # Single-label suffixes are only allowed for LAN names; anything
        # else (e.g. a bare TLD) would be far too broad.
        if "." not in v and v not in ("local", "lan"):
            raise ValueError(f"single-label suffix too broad: {entry}")
        if "." in v and not DOMAIN_RE.match(v):
            raise ValueError(f"invalid domain: {entry}")
        entry["value"] = v
    elif t == "DOMAIN-KEYWORD":
        if len(v) < 4:
            raise ValueError(f"keyword too broad (<4 chars): {entry}")
    elif t in IP_TYPES:
        net = ipaddress.ip_network(v, strict=False)
        if net.prefixlen == 0:
            raise ValueError(f"refusing /0 network: {entry}")
        if (t == "IP-CIDR") != (net.version == 4):
            raise ValueError(f"IP version mismatch: {entry}")
        entry["value"] = str(net)
    return entry


def dedupe_and_subsume(entries):
    """Drop exact duplicates and rules already covered by a suffix rule
    in the same category."""
    seen, uniq = set(), []
    for e in entries:
        key = (e["category"], e["type"], e["value"])
        if key not in seen:
            seen.add(key)
            uniq.append(e)
    suffixes = defaultdict(list)
    for e in uniq:
        if e["type"] == "DOMAIN-SUFFIX":
            suffixes[e["category"]].append(e["value"])
    out = []
    for e in uniq:
        if e["type"] in ("DOMAIN", "DOMAIN-SUFFIX"):
            covered = any(
                e["value"] != s and e["value"].endswith("." + s)
                for s in suffixes[e["category"]]
            )
            if covered:
                continue
        out.append(e)
    out.sort(key=lambda e: (e["category"], TYPE_ORDER.index(e["type"]), e["value"]))
    return out


def header(cat, client, count):
    return (f"# NAME: {cat}\n# CLIENT: {client}\n"
            f"# GENERATED: rule-generator-mvp (canonical source, do not edit)\n"
            f"# TOTAL: {count}\n")


def render_list(entries, client, cat, dropped):
    lines = []
    for e in entries:
        if e["type"] not in CAPABILITIES[client]:
            dropped.append((client, cat, e["type"], e["value"]))
            continue
        if client == "QuantumultX":
            extra = ",no-resolve" if e["type"] in IP_TYPES else ""
            lines.append(f"{QX_TYPE[e['type']]},{e['value']},{cat}{extra}")
        else:
            extra = ",no-resolve" if e["type"] in IP_TYPES else ""
            lines.append(f"{e['type']},{e['value']}{extra}")
    return header(cat, client, len(lines)) + "\n".join(lines) + "\n"


def render_mihomo_yaml(entries, client, cat, dropped):
    lines = []
    for e in entries:
        if e["type"] not in CAPABILITIES[client]:
            dropped.append((client, cat, e["type"], e["value"]))
            continue
        extra = ",no-resolve" if e["type"] in IP_TYPES else ""
        lines.append(f"  - {e['type']},{e['value']}{extra}")
    body = "payload:\n" + "\n".join(lines) + "\n" if lines else "payload: []\n"
    return header(cat, client, len(lines)) + body


def render_domain_set(entries, client, cat):
    lines = []
    for e in entries:
        if e["type"] == "DOMAIN":
            lines.append(e["value"])
        elif e["type"] == "DOMAIN-SUFFIX":
            lines.append("." + e["value"])
    return header(cat, client, len(lines)) + "\n".join(lines) + "\n"


def render_mihomo_domain_yaml(entries, cat):
    lines = []
    for e in entries:
        if e["type"] == "DOMAIN":
            lines.append(f"  - '{e['value']}'")
        elif e["type"] == "DOMAIN-SUFFIX":
            lines.append(f"  - '.{e['value']}'")
    body = "payload:\n" + "\n".join(lines) + "\n" if lines else "payload: []\n"
    return header(cat, "Mihomo domain", len(lines)) + body


def render_mihomo_ip_yaml(entries, cat):
    lines = [f"  - '{e['value']}'" for e in entries if e["type"] in IP_TYPES]
    if not lines:
        return None
    return header(cat, "Mihomo ipcidr", len(lines)) + "payload:\n" + "\n".join(lines) + "\n"


# Reference order in main configs = matching priority. Exceptions and
# region-specific categories first, broad direct/proxy categories later.
PRIORITY = ["LAN", "Advertising", "OpenAI", "Anthropic", "AI",
            "Netflix", "Disney", "Max", "Hulu", "Bahamut", "PrimeVideo",
            "Spotify", "Twitch", "Telegram", "Steam", "Game",
            "Apple", "ChinaDirect"]


def ordered(categories):
    head = [c for c in PRIORITY if c in categories]
    tail = sorted(c for c in categories if c not in PRIORITY)
    return head + tail


def expand_seed(data):
    """Accept either a canonical entry list or the compact seed format:
    {"Category": {"route": "Proxy", "suffix": [...], "domain": [...],
                  "keyword": [...], "ip": [...]}}"""
    if isinstance(data, list):
        return data
    entries = []
    for cat, spec in data.items():
        if cat.startswith("_"):
            continue
        route = spec.get("route", "Proxy")
        for key, rtype in (("suffix", "DOMAIN-SUFFIX"), ("domain", "DOMAIN"),
                           ("keyword", "DOMAIN-KEYWORD")):
            for v in spec.get(key, []):
                entries.append({"type": rtype, "value": v, "category": cat,
                                "route": route, "service": cat.lower()})
        for v in spec.get("ip", []):
            rtype = "IP-CIDR6" if ":" in v else "IP-CIDR"
            entries.append({"type": rtype, "value": v, "category": cat,
                            "route": route, "service": cat.lower()})
    return entries


def snippets(categories, routes, base_url):
    base = base_url.rstrip("/")
    out = {}
    lines = ["# rule-providers + rules snippet (Mihomo)"]
    for cat in categories:
        lines += [f"  {cat}:", "    type: http", "    behavior: classical",
                  "    format: yaml", f"    url: {base}/Mihomo/{cat}.yaml",
                  f"    path: ./rules/{cat}.yaml", "    interval: 86400"]
    lines.append("# rules:")
    for cat in categories:
        lines.append(f"#   - RULE-SET,{cat},{routes[cat]}")
    out["mihomo.yaml"] = "\n".join(lines) + "\n"

    out["surge.conf"] = "[Rule]\n" + "\n".join(
        f"RULE-SET,{base}/Surge/{c}.list,{routes[c]},update-interval=86400"
        for c in categories) + "\nFINAL,Proxy\n"
    out["loon.conf"] = "[Remote Rule]\n" + "\n".join(
        f"{base}/Loon/{c}.list, policy={routes[c]}, tag={c}, enabled=true"
        for c in categories) + "\n"
    out["shadowrocket.conf"] = "[Rule]\n" + "\n".join(
        f"RULE-SET,{base}/Shadowrocket/{c}.list,{routes[c]}"
        for c in categories) + "\nFINAL,Proxy\n"
    out["quantumultx.conf"] = "[filter_remote]\n" + "\n".join(
        f"{base}/QuantumultX/{c}.list, tag={c}, force-policy={routes[c]}, "
        f"update-interval=86400, enabled=true"
        for c in categories) + "\n"
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/seed.json")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--base-url", default="https://example.com/rules",
                    help="public base URL where dist/ will be hosted")
    args = ap.parse_args()

    raw = expand_seed(json.loads(Path(args.input).read_text(encoding="utf-8")))
    entries = dedupe_and_subsume([validate(dict(e)) for e in raw])
    by_cat = defaultdict(list)
    routes = {}
    for e in entries:
        by_cat[e["category"]].append(e)
        routes[e["category"]] = e.get("route", "Proxy")
    categories = ordered(sorted(by_cat))
    out_root = Path(args.out)
    dropped = []

    for cat in categories:
        es = by_cat[cat]
        files = {
            f"Mihomo/{cat}.yaml": render_mihomo_yaml(es, "Mihomo", cat, dropped),
            f"Mihomo/{cat}_Domain.yaml": render_mihomo_domain_yaml(es, cat),
            f"QuantumultX/{cat}.list": render_list(es, "QuantumultX", cat, dropped),
            f"Surge/{cat}.list": render_list(es, "Surge", cat, dropped),
            f"Surge/{cat}_Domain.txt": render_domain_set(es, "Surge", cat),
            f"Loon/{cat}.list": render_list(es, "Loon", cat, dropped),
            f"Shadowrocket/{cat}.list": render_list(es, "Shadowrocket", cat, dropped),
            f"Shadowrocket/{cat}_Domain.list": render_domain_set(es, "Shadowrocket", cat),
        }
        ip_yaml = render_mihomo_ip_yaml(es, cat)
        if ip_yaml:
            files[f"Mihomo/{cat}_IP.yaml"] = ip_yaml
        for rel, content in files.items():
            p = out_root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")

    for name, content in snippets(categories, routes, args.base_url).items():
        p = out_root / "snippets" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    print(f"categories: {', '.join(categories)}")
    print(f"canonical rules: {len(entries)} (from {len(raw)} raw)")
    if dropped:
        print("dropped unsupported rules per client:")
        for d in sorted(set(dropped)):
            print(f"  {d[0]} / {d[1]}: {d[2]},{d[3]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
