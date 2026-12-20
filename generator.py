#!/usr/bin/env python3
"""Generate per-client rule sets from one canonical rule list.

Canonical input (JSON): a list of entries
  {"type": "DOMAIN-SUFFIX", "value": "example.com",
   "category": "Google", "route": "proxy", "service": "google"}

Supported canonical types:
  DOMAIN, DOMAIN-SUFFIX, DOMAIN-KEYWORD, IP-CIDR, IP-CIDR6,
  GEOIP, PROCESS-NAME, USER-AGENT

Outputs (per service, one folder per service like ios_rule_script):
  Mihomo/<Svc>/<Svc>.yaml           classical payload (+ _Domain/_IP variants)
  QuantumultX/<Svc>/<Svc>.list      host/host-suffix/... policy = service
  Surge/<Svc>/<Svc>.list            two-field list (+ _Domain.txt DOMAIN-SET)
  Loon/<Svc>/<Svc>.list             two-field list
  Shadowrocket/<Svc>/<Svc>.list     two-field list (+ _Domain.list)
  SingBox/<Svc>/<Svc>.json          rule-set source format (version 1)
  <Client>/<Svc>/README.md          service notes, count, subscription URL

Aggregates: seed "_aggregates": {"AI": {"route": "AI",
"include": ["AI", "Anthropic", "OpenAI"]}} makes the AI folder the union
of the included categories (region-limited services such as Bahamut are
never folded into GlobalMedia). Plus a root README.md aggregating every
service with its per-client subscription URLs, and snippets/ reference
lines for each client's main config.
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
    # sing-box rule-set source format has no GEOIP/PROCESS/USER-AGENT field;
    # GEOIP CN fallback is emitted in the snippet as a remote geoip rule-set.
    "SingBox": {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR",
                "IP-CIDR6"},
}
# Shared CDN roots must never be captured as a suffix: one tenant's rule
# would match every customer. Use full:/DOMAIN exact hosts instead.
SHARED_SUFFIX_BLACKLIST = {
    "cloudfront.net", "akamaiedge.net", "akamai.net", "akamaized.net",
    "azureedge.net", "fastly.net", "b-cdn.net",
    "azurewebsites.net", "appspot.com",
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
        if "." not in v and v not in ("local", "lan", "home", "example",
                                      "internal", "invalid", "localdomain",
                                      "localhost", "test"):
            raise ValueError(f"single-label suffix too broad: {entry}")
        if "." in v and not DOMAIN_RE.match(v):
            raise ValueError(f"invalid domain: {entry}")
        if t == "DOMAIN-SUFFIX" and v in SHARED_SUFFIX_BLACKLIST:
            raise ValueError(
                f"shared CDN suffix too broad, use full: exact host: {entry}")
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
                (e["type"] == "DOMAIN" and e["value"] == s)
                or (e["value"] != s and e["value"].endswith("." + s))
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


def render_singbox_json(entries, cat, dropped):
    fields = {"DOMAIN": "domain", "DOMAIN-SUFFIX": "domain_suffix",
              "DOMAIN-KEYWORD": "domain_keyword", "IP-CIDR": "ip_cidr",
              "IP-CIDR6": "ip_cidr"}
    rule = {}
    for e in entries:
        if e["type"] not in CAPABILITIES["SingBox"]:
            dropped.append(("SingBox", cat, e["type"], e["value"]))
            continue
        rule.setdefault(fields[e["type"]], []).append(e["value"])
    doc = {"version": 1, "rules": [rule] if rule else []}
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


# Reference order in main configs = matching priority. Exceptions and
# region-specific categories first, broad direct/proxy categories later.
# Single-brand streaming before the GlobalMedia aggregate. No mainland
# China categories: mainland domains rely on the GEOIP CN fallback in
# snippets (after all proxy categories, before FINAL/MATCH).
PRIORITY = ["LAN", "Advertising", "OpenAI", "Anthropic", "AI",
            "Netflix", "Disney", "Max", "Hulu", "Bahamut", "PrimeVideo",
            "Spotify", "Twitch", "YouTube", "AppleTV", "Crunchyroll",
            "Viki", "BBC", "Vimeo", "SoundCloud", "Dailymotion",
            "ParamountPlus", "Peacock", "DAZN", "AbemaTV", "Viu", "WeTV",
            "BilibiliIntl", "GlobalMedia", "Telegram", "Steam", "Game",
            "Apple"]

# Region-limited services: separate categories, never folded into the
# GlobalMedia aggregate; route them via a node in the noted region.
REGION_NOTES = {
    "Bahamut": "台湾地区限定，建议走台湾节点",
    "ParamountPlus": "美国等选定地区限定，建议走美国节点",
    "Peacock": "美国地区限定，建议走美国节点",
    "DAZN": "选定国家/地区限定，按账号地区选节点",
    "AbemaTV": "日本地区限定，建议走日本节点",
    "Viu": "亚洲地区限定，建议走香港/东南亚节点",
    "WeTV": "亚洲地区限定（腾讯视频海外版），建议走东南亚节点",
    "BilibiliIntl": "哔哩哔哩国际版，东南亚地区限定，建议走东南亚节点",
}


def ordered(categories):
    head = [c for c in PRIORITY if c in categories]
    tail = sorted(c for c in categories if c not in PRIORITY)
    return head + tail


def _seed_value(item):
    if isinstance(item, dict):
        meta = {k: item[k] for k in ("source", "note") if k in item}
        return item["value"], meta
    return item, {}


def expand_seed(data):
    """Accept either a canonical entry list or the compact seed format:
    {"Category": {"route": "Proxy", "suffix": [...], "domain": [...],
                  "full": [...], "keyword": [...], "ip": [...]}}
    "full" is an exact host (canonical DOMAIN) for shared-CDN tenants;
    values may be strings or {"value": ..., "source": ..., "note": ...}
    for provenance (metadata is carried through, never rendered)."""
    if isinstance(data, list):
        return data
    entries = []
    for cat, spec in data.items():
        if cat.startswith("_"):
            continue
        route = spec.get("route", "Proxy")
        for key, rtype in (("suffix", "DOMAIN-SUFFIX"), ("domain", "DOMAIN"),
                           ("full", "DOMAIN"), ("keyword", "DOMAIN-KEYWORD")):
            for item in spec.get(key, []):
                v, meta = _seed_value(item)
                e = {"type": rtype, "value": v, "category": cat,
                     "route": route, "service": cat.lower(), **meta}
                if key == "full":
                    e["full"] = True
                entries.append(e)
        for item in spec.get("ip", []):
            v, meta = _seed_value(item)
            rtype = "IP-CIDR6" if ":" in v else "IP-CIDR"
            entries.append({"type": rtype, "value": v, "category": cat,
                            "route": route, "service": cat.lower(), **meta})
    return entries


def snippets(categories, routes, base_url):
    base = base_url.rstrip("/")
    out = {}
    lines = ["# rule-providers + rules snippet (Mihomo)"]
    for cat in categories:
        lines += [f"  {cat}:", "    type: http", "    behavior: classical",
                  "    format: yaml", f"    url: {base}/Mihomo/{cat}/{cat}.yaml",
                  f"    path: ./rules/{cat}.yaml", "    interval: 86400"]
    lines.append("# rules:")
    for cat in categories:
        lines.append(f"#   - RULE-SET,{cat},{routes[cat]}")
    lines.append("#   - GEOIP,CN,DIRECT  # mainland fallback (no mainland categories collected)")
    lines.append("#   - MATCH,Proxy")
    out["mihomo.yaml"] = "\n".join(lines) + "\n"

    out["surge.conf"] = "[Rule]\n" + "\n".join(
        f"RULE-SET,{base}/Surge/{c}/{c}.list,{routes[c]},update-interval=86400"
        for c in categories) + "\nGEOIP,CN,DIRECT\nFINAL,Proxy\n"
    out["loon.conf"] = "[Remote Rule]\n" + "\n".join(
        f"{base}/Loon/{c}/{c}.list, policy={routes[c]}, tag={c}, enabled=true"
        for c in categories) + "\n[Rule]\nGEOIP,CN,DIRECT\nFINAL,Proxy\n"
    out["shadowrocket.conf"] = "[Rule]\n" + "\n".join(
        f"RULE-SET,{base}/Shadowrocket/{c}/{c}.list,{routes[c]}"
        for c in categories) + "\nGEOIP,CN,DIRECT\nFINAL,Proxy\n"
    out["quantumultx.conf"] = "[filter_remote]\n" + "\n".join(
        f"{base}/QuantumultX/{c}/{c}.list, tag={c}, force-policy={routes[c]}, "
        f"update-interval=86400, enabled=true"
        for c in categories) + "\n[filter_local]\ngeoip,cn,direct\n"
    # sing-box: remote rule-sets (source JSON) + geoip-cn fallback from
    # SagerNet/sing-geoip (mainland domains rely on it; keep it).
    rule_sets = [{"type": "remote", "tag": c, "format": "source",
                  "url": f"{base}/SingBox/{c}/{c}.json", "update_interval": "1d"}
                 for c in categories]
    rule_sets.append({
        "type": "remote", "tag": "geoip-cn", "format": "binary",
        "url": "https://raw.githubusercontent.com/SagerNet/sing-geoip/"
               "rule-set/geoip-cn.srs", "update_interval": "1d"})
    rules = [{"rule_set": [c], "outbound": routes[c]} for c in categories]
    rules.append({"rule_set": ["geoip-cn"], "outbound": "DIRECT"})
    out["singbox.json"] = json.dumps(
        {"route": {"rule_set": rule_sets, "rules": rules,
                   "final": "Proxy"}},
        ensure_ascii=False, indent=2) + "\n"
    return out


CLIENT_FILES = {
    "Mihomo": "{c}.yaml", "QuantumultX": "{c}.list", "Surge": "{c}.list",
    "Loon": "{c}.list", "Shadowrocket": "{c}.list", "SingBox": "{c}.json",
}


def parse_aggregates(data):
    """Seed "_aggregates": {name: {"route": ..., "include": [categories]}}.
    The named service's output is the union of the included categories."""
    if not isinstance(data, dict):
        return {}
    out = {}
    for name, spec in (data.get("_aggregates") or {}).items():
        if isinstance(spec, list):
            spec = {"include": spec}
        out[name] = {"route": spec.get("route", "Proxy"),
                     "include": list(spec.get("include", []))}
    return out


def aggregate_entries(name, include, by_cat):
    """Union of included categories, deduped/subsumed as one set."""
    merged = []
    for cat in include:
        for e in by_cat.get(cat, []):
            merged.append({**e, "category": name})
    return dedupe_and_subsume(merged)


def service_files(es, cat, dropped, base_url, includes=None):
    """One folder per service per client, each with its own README."""
    base = base_url.rstrip("/")
    raw = {
        "Mihomo": {f"{cat}.yaml": render_mihomo_yaml(es, "Mihomo", cat, dropped),
                   f"{cat}_Domain.yaml": render_mihomo_domain_yaml(es, cat)},
        "QuantumultX": {f"{cat}.list": render_list(es, "QuantumultX", cat, dropped)},
        "Surge": {f"{cat}.list": render_list(es, "Surge", cat, dropped),
                  f"{cat}_Domain.txt": render_domain_set(es, "Surge", cat)},
        "Loon": {f"{cat}.list": render_list(es, "Loon", cat, dropped)},
        "Shadowrocket": {f"{cat}.list": render_list(es, "Shadowrocket", cat, dropped),
                         f"{cat}_Domain.list": render_domain_set(es, "Shadowrocket", cat)},
        "SingBox": {f"{cat}.json": render_singbox_json(es, cat, dropped)},
    }
    ip_yaml = render_mihomo_ip_yaml(es, cat)
    if ip_yaml:
        raw["Mihomo"][f"{cat}_IP.yaml"] = ip_yaml
    files = {}
    for client, client_files in raw.items():
        main_file = CLIENT_FILES[client].format(c=cat)
        note = ""
        if cat in REGION_NOTES:
            note += REGION_NOTES[cat] + "，不并入 GlobalMedia 聚合。\n\n"
        if includes:
            note += ("聚合订阅，包含：" + "、".join(includes) +
                     "（地区限定服务不并入聚合，见根 README）。\n\n")
        readme = (f"# {cat}\n\n{note}规则数：{len(es)}（{client}）\n\n"
                  f"订阅地址：\n\n```\n{base}/{client}/{cat}/{main_file}\n```\n\n"
                  "由 generator 分支的 seed 生成，勿手改；仅自用。\n")
        for name, content in client_files.items():
            files[f"{client}/{cat}/{name}"] = content
        files[f"{client}/{cat}/README.md"] = readme
    return files


def root_readme(services, counts, routes, aggregates, base_url):
    """Aggregate index: every service with per-client subscription URLs."""
    base = base_url.rstrip("/")
    lines = [
        "# QAQ-Tool-Rules", "",
        "收集网络上的常用规则，整理成多客户端域名规则集，**仅自用**。", "",
        "每个服务一个文件夹（`rule/<客户端>/<服务>/` 形式），下表聚合展示",
        "每个服务的规则数与各端订阅地址。带「聚合」的服务是多个分类的并集",
        "（如 AI 包含全部 AI 服务、GlobalMedia 包含全球可访问的流媒体；",
        "巴哈姆特等特定地区限定服务单独分类，不并入聚合）。", "",
        "脚本、工作文件与种子数据在 `generator` 分支；main 只放必要配置与",
        "生成结果。seed 中的 `_comment` 只是给维护者看的说明字段，生成器会",
        "跳过所有下划线开头的键（`_comment`、`_aggregates` 除外者为聚合定义），",
        "不产生任何规则。", "",
        "| 服务 | 策略 | 规则数 | Mihomo | Surge | Quantumult X | Loon | Shadowrocket | sing-box |",
        "|---|---|---:|---|---|---|---|---|---|",
    ]
    for cat in services:
        agg = "（聚合）" if cat in aggregates else ""
        if cat in REGION_NOTES:
            agg += f"（{REGION_NOTES[cat]}）"
        links = []
        for client in ("Mihomo", "Surge", "QuantumultX", "Loon",
                       "Shadowrocket", "SingBox"):
            f = CLIENT_FILES[client].format(c=cat)
            links.append(f"[{client}]({base}/{client}/{cat}/{f})")
        lines.append(f"| {cat}{agg} | {routes[cat]} | {counts[cat]} | "
                     + " | ".join(links) + " |")
    lines += ["", "## 聚合订阅", ""]
    for name, spec in aggregates.items():
        lines.append(f"- **{name}** = " + " + ".join(spec["include"]))
    lines += [
        "", "## 使用", "",
        "引用上表对应端的链接，或复制 `snippets/` 中的片段按需删减。",
        "单品牌与聚合二选一即可（聚合已包含单品牌）；引用顺序建议：",
        "LAN、广告、单品牌、聚合、GEOIP CN 兜底（大陆域名不收录，靠此直连）、MATCH。",
        "地区限定服务单独分类、不并入 GlobalMedia，按表内标注选对应地区节点：",
        "巴哈姆特（台湾）、ParamountPlus/Peacock（美国）、DAZN（选定国家）、",
        "AbemaTV（日本）、Viu/WeTV/BilibiliIntl（东南亚/亚洲）。", "",
        "## 来源与致谢", "",
        "- 域名补充的声明上游：[v2fly/domain-list-community](https://github.com/v2fly/domain-list-community)（MIT），",
        "  单品牌整表补充、聚合类候选差集，条目在 seed 中带 source 溯源",
        "- 候选发现参考 SukkaW/Surge（AGPL-3.0）、ACL4SSR（CC-BY-SA-4.0），",
        "  仅作候选参考、经人工审核后收录，不整表复制",
        "- LAN 局域网规则补充：[Repcz/Tool](https://github.com/Repcz/Tool/blob/X/Surge/Rules/Lan.list)",
        "  的 Lan.list（home/lan/local 与私有/保留 IP 段），条目在 seed 中带 source 溯源",
        "- LAN 局域网规则补充：[Loyalsoldier/surge-rules](https://github.com/Loyalsoldier/surge-rules)",
        "  的 private.txt（路由器管理主机、保留后缀与反向解析段），条目在 seed 中带 source 溯源",
        "- 感谢各规则社区维护者", "",
        "## 许可", "",
        "本仓库代码与整理数据采用 MIT 许可证（见 LICENSE）。", "",
        "## 说明", "",
        "- 仅自用维护，更新节奏不保证；分类与策略取向按个人使用习惯",
        "- 新增网站经人工审核后收录到 generator 分支的 seed，再重新生成 main 产出",
        "- 涉及隐私的内容必须经维护者审核后才能上传", "",
    ]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="data/seed.json")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--base-url", default="https://example.com/rules",
                    help="public base URL where dist/ will be hosted")
    ap.add_argument("--private-input",
                    help="local-only private seed JSON merged at generation "
                         "time (never commit it or its dist/ output)")
    args = ap.parse_args()

    seed_data = json.loads(Path(args.input).read_text(encoding="utf-8"))
    raw = expand_seed(seed_data)
    if args.private_input:
        raw += expand_seed(json.loads(
            Path(args.private_input).read_text(encoding="utf-8")))
    entries = dedupe_and_subsume([validate(dict(e)) for e in raw])
    by_cat = defaultdict(list)
    routes = {}
    for e in entries:
        by_cat[e["category"]].append(e)
        routes[e["category"]] = e.get("route", "Proxy")
    aggregates = parse_aggregates(seed_data)
    for name, spec in aggregates.items():
        missing = [c for c in spec["include"] if c not in by_cat]
        if missing:
            raise ValueError(f"aggregate {name} includes unknown {missing}")
        routes[name] = spec["route"]
    categories = ordered(sorted(set(by_cat) | set(aggregates)))
    out_root = Path(args.out)
    dropped = []
    counts = {}

    for cat in categories:
        if cat in aggregates:
            es = aggregate_entries(cat, aggregates[cat]["include"], by_cat)
            includes = aggregates[cat]["include"]
        else:
            es, includes = by_cat[cat], None
        counts[cat] = len(es)
        for rel, content in service_files(
                es, cat, dropped, args.base_url, includes).items():
            p = out_root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")

    for name, content in snippets(categories, routes, args.base_url).items():
        p = out_root / "snippets" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    (out_root / "README.md").write_text(
        root_readme(categories, counts, routes, aggregates, args.base_url),
        encoding="utf-8")

    # Log counts only, never category or domain details: generation may run
    # in CI logs, and the real seed is private (see README privacy model).
    print(f"categories: {len(categories)}")
    print(f"canonical rules: {len(entries)} (from {len(raw)} raw)")
    if dropped:
        per_client = defaultdict(int)
        for d in set(dropped):
            per_client[d[0]] += 1
        print("dropped unsupported rules per client (counts only):")
        for client in sorted(per_client):
            print(f"  {client}: {per_client[client]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
