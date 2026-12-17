#!/usr/bin/env python3
"""发布前校验 dist/：结构完整、无空文件、无超宽规则、总量不暴跌。

用法:
    python3 validate_dist.py dist [--prev prev-manifest.json] [--max-drop 0.3]

校验通过后在 dist/ 内写 manifest.json（每文件行数与 sha256），
下次发布时用它做数量突变对比。任一校验失败以非零状态退出，
调用方（GitHub Actions）应中止发布、保留上一版。
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

CLIENTS = ["Mihomo", "QuantumultX", "Surge", "Loon", "Shadowrocket"]
ALLOWED_BARE_SUFFIX = {"local", "lan"}  # LAN 分类里的局域网后缀
# 形如 DOMAIN-SUFFIX,com / host-suffix,com,策略 的裸 TLD 超宽规则
BROAD_SUFFIX = re.compile(
    r"^(?:DOMAIN-SUFFIX|host-suffix),([a-z0-9-]+)(?:,|$)", re.IGNORECASE)
BROAD_CIDR = re.compile(r"^(?:IP-CIDR6?|ip-cidr6?|ip6-cidr),[^,]+/0(?:,|$)",
                        re.IGNORECASE)


def validate(dist: Path, prev: dict | None, max_drop: float) -> dict:
    errors: list[str] = []
    manifest: dict[str, dict] = {}
    total_lines = 0

    for client in CLIENTS:
        d = dist / client
        if not d.is_dir():
            errors.append(f"missing client dir: {client}/")
            continue
        files = sorted(p for p in d.iterdir() if p.is_file())
        if not files:
            errors.append(f"no rule files in {client}/")
        for p in files:
            text = p.read_text(encoding="utf-8", errors="strict")
            lines = [ln.strip() for ln in text.splitlines()
                     if ln.strip() and not ln.strip().startswith("#")]
            if not lines:
                errors.append(f"empty file: {client}/{p.name}")
            for ln in lines:
                bare = ln.lstrip("- ").strip("'\"")
                m = BROAD_SUFFIX.match(bare)
                if m and m.group(1).lower() not in ALLOWED_BARE_SUFFIX:
                    errors.append(f"broad suffix rule in {client}/{p.name}: {ln}")
                if BROAD_CIDR.match(bare):
                    errors.append(f"broad CIDR rule in {client}/{p.name}: {ln}")
            manifest[f"{client}/{p.name}"] = {
                "lines": len(lines),
                "sha256": hashlib.sha256(text.encode()).hexdigest(),
            }
            total_lines += len(lines)

    snippets = dist / "snippets"
    if not snippets.is_dir() or len(list(snippets.glob("*"))) < len(CLIENTS):
        errors.append("snippets/ missing or incomplete (expect 5 client snippets)")

    if prev:
        prev_total = prev.get("total_lines", 0)
        if prev_total and total_lines < prev_total * (1 - max_drop):
            errors.append(
                f"total lines dropped {prev_total} -> {total_lines} "
                f"(> {max_drop:.0%}); refusing to publish, check seed/generator")

    if errors:
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        raise SystemExit(1)

    result = {"total_lines": total_lines, "files": manifest}
    (dist / "manifest.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"OK: {len(manifest)} rule files, {total_lines} lines, "
          f"manifest.json written")
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dist", nargs="?", default="dist")
    ap.add_argument("--prev", help="previous manifest.json for drop check")
    ap.add_argument("--max-drop", type=float, default=0.3)
    args = ap.parse_args()
    prev = None
    if args.prev and Path(args.prev).is_file():
        try:
            prev = json.loads(Path(args.prev).read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            print("WARN: prev manifest unreadable, skipping drop check",
                  file=sys.stderr)
    validate(Path(args.dist), prev, args.max_drop)


if __name__ == "__main__":
    main()
