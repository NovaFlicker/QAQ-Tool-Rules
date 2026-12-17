# rule-generator-mvp

一份规范化规则源，生成五个客户端的规则集：Mihomo、Quantumult X、Surge、Loon、Shadowrocket。

原版 Clash 内核已于 2023 年 11 月停止维护，Mihomo（原 Clash.Meta）是其社区分支迭代版本，因此只保留 Mihomo 输出；Mihomo 的 classical YAML 与旧 Clash Premium 规则集格式兼容，存量配置一般可直接沿用。

这是自采域名方案的阶段 0 最小版：先证明“一份数据源 → 五端输出”跑得通，采集/富化/自动分类在后续阶段接入，输出层不用改。

## 运行

```bash
python3 generator.py --input data/seed.json --out dist --base-url https://example.com/rules
python3 -m unittest discover -s tests
```

`--base-url` 是你托管 `dist/` 的公开地址，只影响 `snippets/` 里的引用示例。

## 输入格式

两种格式都支持：

1. **紧凑种子格式**（`data/seed.json`，手工维护用）：按分类组织，每类写 `route` 和 `suffix / domain / keyword / ip` 列表。当前种子包含 34 个分类：LAN、Advertising、Apple、Microsoft、Google、GitHub、Developer、OpenAI、Anthropic、AI、Telegram、WhatsApp、Signal、Discord、Twitter、Meta、Reddit、TikTok、Line、Netflix、Disney、Max、Spotify、Twitch、PrimeVideo、Hulu、Bahamut、Steam、Game、Crypto、PayPal、Speedtest、GlobalMedia、ChinaDirect。种子只收录根域名后缀，是冷启动起点，请用自己的日志核对增删。
2. **规范化条目列表**（`data/rules.json`，程序生成用）：每条包含 `type / value / category / route / service`。

支持的 type：`DOMAIN`、`DOMAIN-SUFFIX`、`DOMAIN-KEYWORD`、`IP-CIDR`、`IP-CIDR6`、`GEOIP`、`PROCESS-NAME`、`USER-AGENT`。

生成器会做：域名小写化与合法性校验、CIDR 校验、拒绝 /0 网段、过短关键词和裸 TLD 后缀（LAN 的 local/lan 除外）、去重、后缀覆盖的冗余消除。引用片段按优先级排序：LAN、拦截、AI、流媒体等例外分类在前，宽泛分类在后。

## 五端输出差异

| 客户端 | 文件 | 格式要点 | 引用方式 |
|---|---|---|---|
| Mihomo | `Mihomo/<分类>.yaml` 等 | classical / domain / ipcidr 三种 behavior 分开出文件 | rule-providers + RULE-SET |
| Quantumult X | `QuantumultX/<分类>.list` | `host-suffix,域名,策略` 三段式，策略位写分类名 | [filter_remote] + force-policy 覆盖 |
| Surge | `Surge/<分类>.list` + `_Domain.txt` | 两段式无策略；Domain 文件供 DOMAIN-SET | [Rule] RULE-SET / DOMAIN-SET |
| Loon | `Loon/<分类>.list` | 两段式无策略 | [Remote Rule] URL, policy=, tag=, enabled= |
| Shadowrocket | `Shadowrocket/<分类>.list` + `_Domain.list` | 两段式无策略 | [Rule] RULE-SET / DOMAIN-SET |

注意：

- Mihomo 独有的 `.mrs` 二进制格式需要用 mihomo 本体的 `convert-ruleset` 命令从 domain/ipcidr 文件转换，本生成器不伪造 mrs。
- 每个客户端不支持的规则类型会被丢弃并在运行输出中报告（例如 Quantumult X 不支持 PROCESS-NAME，Mihomo 不支持 USER-AGENT），避免未知类型导致整个规则集被客户端拒绝。
- IP 规则默认带 `no-resolve`。
- `snippets/` 里的策略名（Proxy / AI / Streaming 等）是占位，替换成你配置里真实的策略组名；引用顺序即优先级，FINAL/MATCH 兜底放最后。

## 日志导入（阶段 1 已备好）

```bash
python3 log_import.py <日志文件...> [--rules data/seed.json] [--min-count 3]
```

把任意客户端或 AdGuard Home / Pi-hole 导出的文本日志喂给它：剔除已被现有种子规则覆盖的域名，按可注册域名分组、按频率排序，产出 `unknown-domains.md` 待确认报告、`candidates.json` 候选条目和可用表格软件编辑的 `review.csv`。建议只是弱启发式（.cn 倾向直连、广告关键词提示拦截候选），候选的 route 留作 REVIEW 等人工确认，拦截不自动生效，cloudfront.net 等共享 CDN 只生成精确域名候选。原始日志只在本地处理，不要上传；报告里也可能有敏感域名，分享前先检查。

确认流程：在 `review.csv` 里把要收录的行填好 `category` 和 `route`（没填的自动跳过），然后合并回种子并重新生成：

```bash
python3 apply_review.py review.csv            # 只合并已确认行，自动备份 seed.json
python3 generator.py                          # 重建五端输出
```

## 后续阶段

1. ~~日志导入~~ 已完成基础版，见上；后续可按各客户端日志格式做精确解析（带 App/进程归因）。
2. 富化与打分分类：DNS/ASN/GeoIP 信号打分，低置信度进待确认队列。
3. 自动发布：校验（数量突变、超宽规则、格式合法）通过后推送到托管仓库，保留回滚版本。
