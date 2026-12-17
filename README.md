# Rules

由一份源数据生成的域名规则集，支持多种格式。

规则文件只负责把域名按分类归类，具体走什么策略由你来决定。

## 目录

- `data/seed.json` — 源数据，按分类组织
- `generator.py` — 生成各客户端规则文件和引用片段
- `release` 分支 — 生成结果，源数据变更后自动更新

## 构建

```bash
python3 generator.py --input data/seed.json --out dist --base-url <base-url>
```
```bash
python log_import.py 日志文件.log --rules seed.json --min-count 1
```
```bash
python log_import.py 日志文件.log --rules seed.json --min-count 5
```
生成文件在 `dist/<客户端>/` 下，引用片段在 `dist/snippets/` 下。
