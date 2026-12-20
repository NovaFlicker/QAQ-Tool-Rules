# QAQ-Tool-Rules — generator 分支

脚本、工作文件与种子数据分支。main 分支只放必要配置
（README/LICENSE/HOSTING/.gitignore）与六端生成产出；
真实 seed（`data/seed.json`）在本分支，经维护者审核后上传，
本分支不含生成产物。

## 脚本

- `generator.py` — 由 seed 生成六端规则与引用片段，每服务一个文件夹
  （`<客户端>/<服务>/<服务>文件` + 服务 README，根 README 聚合表），
  支持 `full` 精确主机、`_aggregates` 聚合订阅与 `--private-input` 本地私有合并；
  seed 的 `_comment` 只是维护者说明字段，生成器跳过下划线键、不产生规则
- `log_import.py` / `apply_review.py` — 本地日志候选与人工审核合并
  （原始日志、review、敏感/拒绝清单全部本地，永不入 Git）
- `upstream_candidates.py` — 上游候选差集（DLC 为声明上游；
  Sukka/ACL4SSR 仅候选发现并标注许可，确认前不合并）
- `sync_upstream.py` — 每周上游同步：whole 单品牌类跟随 DLC 自动增删
  （手工/log-extract 条目永不删除；单类变化 >60 或跌幅 >30% 跳过并报告；
  diff 聚合类只出候选报告不合并；大陆域名过滤不变）
- `publish_outputs.sh` — 由 seed 重新生成六端产物、校验后提交回 main
  （幂等：产物无变化不提交；校验失败不提交）
- `validate_dist.py` — 产物校验（完整性、超宽后缀、跌幅熔断）
- `tests/` — 单元测试（合成夹具）；`data/seed.json` 真实种子（审核后上传），
  `data/seed.example.json` 合成示例（CI 使用）

## 本地生成到 main

```bash
python3 -m unittest discover -s tests
python3 generator.py --input data/seed.json --out <main> \
  --base-url https://raw.githubusercontent.com/NovaFlicker/QAQ-Tool-Rules/main
python3 validate_dist.py <main>
```

生成后审核 diff 再提交 main。涉及隐私的内容必须经维护者审核后才能上传。

## 自动同步与再生（GitHub Actions）

- **每周上游同步**：main 分支 `.github/workflows/weekly-sync.yml`
  （schedule 只认默认分支，故薄 workflow 放 main），每周一 05:23
  北京时间运行 generator 的 `sync_upstream.py`，seed 更新提交回
  generator、产物提交回 main；可手动触发并选 dry-run。
- **seed 变更再生**：本分支 `.github/workflows/seed-publish.yml`，
  push 且 `data/seed.json` 变化时自动重新生成产物提交回 main。
  产物提交在 main 不触发本 workflow；每周同步的 seed 提交会触发，
  但再生幂等、无变化不提交，不会循环。两 workflow 共用并发锁。
