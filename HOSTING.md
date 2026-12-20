# 订阅与更新方式

main 分支即发布面：每个服务一个文件夹，六端规则与 snippets
直接以 raw 链接订阅（根 README 有全部服务的聚合表）：

```
https://raw.githubusercontent.com/NovaFlicker/QAQ-Tool-Rules/main/<客户端>/<服务>/<服务>文件
```

聚合订阅（如 AI、GlobalMedia）与单品牌服务同名同址，聚合已包含
单品牌，二选一引用即可；巴哈姆特等地区限定服务单独订阅。

更新流程（维护者）：

1. 在 `generator` 分支修改 `data/seed.json`（新增网站先经人工审核再收录；
   `_comment` 只是维护者说明字段，不产生规则，`_aggregates` 定义聚合订阅）
2. 用 generator 分支脚本本地生成到 main 工作区并校验
   （`generator.py` 会重写 main 根 README 聚合表与各服务 README）
3. 审核 diff 后提交 main；涉及隐私的内容（原始日志、个人私有分类）
   永不提交，`.gitignore` 已挡，提交前再扫一眼 `git status`

个人私有分类用 `--private-input` 本地合并生成，产物只在本地使用，
不要提交到 main。

## route 建议（snippets 已按此顺序生成）

- `LAN`：直连（DIRECT）。中国大陆域名一律不收录（无任何大陆分类），靠 snippets 中代理类之后、FINAL/MATCH
  之前的 GEOIP CN 兜底直连；台湾/香港/澳门不算大陆（如巴哈姆特保留）
- `AI` 聚合（AI + Anthropic + OpenAI）与单品牌：AI 策略组；
  单品牌在前、聚合在后
- `GlobalMedia` 聚合（全球可访问流媒体）与
  Netflix/Disney/Hulu/Max/PrimeVideo/Spotify/Twitch/YouTube/AppleTV/
  Crunchyroll/Viki/BBC/Vimeo/SoundCloud/Dailymotion 单品牌：
  Streaming 策略组；单品牌在前、聚合在后
- 地区限定流媒体单独分类、不并入 GlobalMedia，按地区选节点：
  `Bahamut` 台湾、`ParamountPlus`/`Peacock` 美国、`DAZN` 选定国家、
  `AbemaTV` 日本、`Viu`/`WeTV`/`BilibiliIntl`（哔哩哔哩国际版）东南亚/亚洲
- 国外常用服务（Pinterest/LinkedIn/Snapchat/Dropbox/Notion/Zoom/Slack/
  Wikipedia/Adobe/Amazon/eBay 等）走 Proxy；Facebook/Instagram 在
  `Meta` 类，YouTube 已从 `Google` 类拆出单列
- 其余分类按 snippets 中的 route 占位名映射到自己的策略组
