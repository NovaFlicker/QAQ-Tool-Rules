# 把生成结果托管成可订阅链接

托管文件（`.github/`、`validate_dist.py`、`.gitignore`）已包含在本项目里。

1. 在 GitHub 新建一个**公开**空仓库（名字随意，如 `my-rules`，不要勾选
   初始化 README），然后在本项目目录执行（把 OWNER/REPO 换成你的）：

   ```bash
   git init -b main
   git add -A
   git status   # 确认没有 dist/、*.log、review.csv
   git commit -m "feat: self-collected split-routing rules"
   git remote add origin https://github.com/OWNER/REPO.git
   git push -u origin main
   ```

   `.gitignore` 已排除 `dist/`、原始日志、`review.csv` 等。
2. 推送后 Actions 会自动跑：单元测试 → 生成五端规则（base-url 自动填你的
   仓库地址）→ `validate_dist.py` 校验 → 发布到单提交的 `release` 分支。
   之后每次改 `data/seed.json` 并推送，都会自动重新发布；也可以在
   Actions 页面手动触发 `publish-rules`。
3. 客户端订阅地址形如（把 OWNER/REPO 换成你的）：
   - Mihomo / Surge / Loon / Quantumult X / Shadowrocket 的引用片段在
     `https://raw.githubusercontent.com/OWNER/REPO/release/snippets/` 下，
     把对应片段贴进主配置、策略名换成你自己的即可，更新间隔已设 86400 秒。
   - 单个分类文件如 `.../release/Surge/Google.list`、
     `.../release/Mihomo/Google.yaml`。
   - raw 偶尔慢的话可用 jsDelivr 镜像：
     `https://cdn.jsdelivr.net/gh/OWNER/REPO@release/Surge/Google.list`
     （有缓存延迟，刚发布的新版可能要等一会儿；片段里的链接需自行替换域名部分）。

## 发布前校验在挡什么

`validate_dist.py` 在发布前检查：五端目录与 5 份引用片段齐全、无空文件、
无裸 TLD 超宽后缀（如 `DOMAIN-SUFFIX,com`）、无 `/0` 网段；并且和上一版
`manifest.json` 对比总行数，跌幅超过 30% 就中止发布、保留上一版。
这正是方案里说的“源失效/误操作不能把坏规则推给客户端”那道闸。

## 隐私提醒（重要）

客户端拉规则集基本不支持鉴权，所以托管仓库必须是公开的——**你收录的域名
清单等于公开**。种子清单是通用服务域名，无所谓；但日志导入后合并进
`seed.json` 的个人域名也会随之公开。如果介意，两个选择：
只把通用分类放公开仓库、个人分类用本地文件引用；或自建静态托管
（NAS / VPS + HTTPS + 不可猜的路径），把 workflow 的发布步骤换成同步到
你的服务器，`--base-url` 换成你的域名。

原始日志和 `review.csv` 永远不要提交，`.gitignore` 已挡，但推送前仍建议
扫一眼 `git status`。
