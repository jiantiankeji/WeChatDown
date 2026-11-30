# 微信公众号文章批量下载（Python 实现）

这是对 `微信公众号批量下载工具4.7.exe` 核心功能的独立 Python 实现，基于对原程序的静态分析重建。
**不包含**：评论、合集、文章划线、MCP 服务。提供 Web 界面（Vue 3）与 CLI。

## 功能

- 从文章链接 / 公众号主页链接提取 `__biz`
- 自动扫描微信本地数据目录提取 `uin` / `key` / `pass_ticket`（优先微信 4.x `radium` 浏览记录：History / Favicons / Cache，兼容 3.x 与 macOS），也可手动传入
- 分页拉取历史消息（`profile_ext?action=getmsg`，每页 10 篇，`next_offset` 续页）
- 筛选：标题关键词、仅原创、发布时间区间、最低阅读量
- 下载正文与图片，导出 Markdown / HTML / TXT / **PDF**
- 可选下载封面与音频，视频记录标识（`media.json`）
- 文件夹名可选日期前缀
- 默认按 `年/月/日期-时间 标题` 的 RAG 结构输出，并自动生成语料索引
- 可增量同步到 MySQL 的 `jzyh.toolbox_news`（CLI / Web / 计划任务）
- 快捷列表公众号更新监测：新文章自动下载并写库
- 汇总 `articles.csv`
- **试运行**：只列出匹配文章，不写文件
- 代理、请求重试（指数退避）
- 每篇/每页限速、Ctrl+C 优雅暂停、`--resume` 断点续传

## 安装

```bash
python -m pip install -r backend/requirements.txt
```

## 项目结构

```
公众号/
├── backend/                     # 后端（Python 包）
│   ├── app/
│   │   ├── config.py            # 常量与数据模型
│   │   ├── utils.py             # 通用工具
│   │   ├── credentials.py       # 微信本地凭据扫描
│   │   ├── client.py            # 微信接口客户端
│   │   ├── parser.py            # 链接/文章解析与 Markdown
│   │   ├── exporters.py         # PDF、封面与音频
│   │   ├── downloader.py        # 下载器、状态与 CSV
│   │   ├── shortcuts.py         # 快捷列表存储
│   │   ├── indexer.py           # RAG 语料索引
│   │   ├── organizer.py         # 平铺数据整理
│   │   ├── maintenance.py       # 空白 HTML/PDF 修复
│   │   ├── mysql_sync.py        # MySQL 同步与封面补全
│   │   ├── monitor.py           # 快捷列表更新监测
│   │   ├── tools.py             # 维护工具统一入口
│   │   ├── cli.py               # 命令行与交互向导
│   │   └── web/
│   │       ├── tasks.py         # 任务队列、SSE 与参数映射
│   │       └── server.py        # HTTP API 与静态托管
│   ├── main.py                  # Web 启动入口
│   ├── pyproject.toml
│   └── requirements.txt
├── frontend/                    # 前端（Vue 3 + Vite）
│   ├── src/
│   │   ├── components/          # AppHeader / TaskForm / LogPanel
│   │   ├── composables/useTask.js
│   │   ├── lib/api.js
│   │   ├── App.vue
│   │   └── style.css
│   ├── vite.config.js
│   └── package.json
├── scripts/
│   ├── build_release.py         # 构建前端 + 组装分发目录 + zip
│   ├── build_exe.py             # 可选 PyInstaller 打包
│   ├── install_sync_task.ps1    # 安装每日同步计划任务
│   └── install_monitor_task.ps1 # 安装公众号更新监测任务
├── backend/
│   └── data/                    # 本地配置目录（已 gitignore）
│       ├── shortcuts.json       # 快捷列表（首次启动自动生成默认项）
│       ├── db.env               # 数据库凭据
│       └── oss.env              # OSS 凭据
└── .gitignore
```

## 打包分发

```bash
python scripts/build_release.py
# 产物：dist-release/wechat-dl-1.1.0.zip
```

分发包内含 `start-web.bat` / `start-cli.bat`（以及 `.sh` 版本），解压后直接运行即可。

可选打包为可执行文件（需先 `python -m pip install pyinstaller`）：

```bash
python scripts/build_exe.py
```

## 用法

### Web 界面（推荐）

```bash
# 首次：构建前端
cd frontend
npm install
npm run build
cd ..

# 启动
python -m backend.main
```

打开 <http://127.0.0.1:8765>，即可：

- 粘贴链接（自动识别单篇 / 公众号批量）
- 选择保存目录、导出格式（md / html / txt / pdf）、间隔、页数范围
- 时间快捷选择：全部 / 当天 / 一个月内 / 一年内 / 自定义
- 快捷列表：常用公众号一键填入，支持「批量」与收藏当前链接
- 设置发布时间区间、标题关键词、最低阅读量
- 高级选项：代理、失败重试、试运行、封面与音频下载
- 深色 / 浅色模式切换
- 实时查看日志、成功/匹配/跳过/失败统计
- 随时停止任务、完成后打开下载目录、复制输出路径
- 日志按全部/警告/错误过滤，支持清空

前端开发模式：`cd frontend && npm run dev`（Vite 在 5173，自动代理 `/api` 到 8765）。

### 交互模式（直接运行）

```bash
python -m backend.app.cli
```

> 在 IDE 的 Run 窗口、管道输入等非 TTY 环境同样可用；如果读不到输入，会提示改用 `--url` 参数。

会依次提示：

1. 粘贴链接（每行一个，直接回车结束；可混贴单篇与公众号链接）
2. 自动显示每个链接的识别结果（单篇文章 / 公众号批量）
3. 选择处理方式、保存目录、导出格式、是否下载图片、间隔秒数
4. 如有公众号链接，再询问下载页数范围
5. 结束显示成功/跳过/失败统计；按 Ctrl+C 可随时暂停

### 命令行模式

```bash
# 1) 只扫描并验证凭据（先在微信内置浏览器打开一篇公众号文章）
python -m backend.app.cli --scan-only --url "https://mp.weixin.qq.com/s?__biz=..."

# 2) 直接粘贴文章链接下载单篇（不需要 key）
python -m backend.app.cli --url "https://mp.weixin.qq.com/s/AbCdEf123456"

# 3) 一次下载多篇：用换行分隔，或重复 --url
python -m backend.app.cli --url "https://mp.weixin.qq.com/s/aaa
https://mp.weixin.qq.com/s/bbb"

# 4) 粘贴公众号链接批量下载前 3 页
python -m backend.app.cli --url "https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=..." \
    --start-page 1 --end-page 3 --format md,html --out downloads

# 5) 混合输入：单篇链接和公众号链接可以放在一起
python -m backend.app.cli --url "https://mp.weixin.qq.com/s/aaa
https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=..."

# 6) 只下载原创、标题含关键词、2026 年以后的文章
python -m backend.app.cli --url "https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=..." \
    --original-only --keywords "AI,缓存" --since 2026-01-01

# 7) 手动提供凭据（不扫描本地文件）
python -m backend.app.cli --biz "MzA5..." --uin "12345678" --key "abcdef..." \
    --pass-ticket "..." --out downloads

# 8) 断点续传
python -m backend.app.cli --url "..." --resume
```

链接可以带标题一起粘贴，脚本会从中提取 URL；也支持 `https://mp.weixin.qq.com/s/xxx` 短链（自动展开）。

## 整理为 RAG 语料

如果已有大量平铺的下载结果，可用整理脚本按日期分层并生成索引：

```bash
# 预览（不移动文件）
python -m backend.app.tools organize --root "D:/path/to/公众号数据"

# 执行归类
python -m backend.app.tools organize --root "D:/path/to/公众号数据" --apply

# 修复孤立媒体并重建索引
python -m backend.app.tools organize --root "D:/path/to/公众号数据" --repair
```

整理后的结构：

```
<root>/
├── 2025/
│   └── 2025-06/
│       └── 2025-06-12-1800 标题/
│           ├── article.md / .html / .docx / .mhtml / .pdf
│           ├── images/
│           ├── video/
│           └── cover.jpg
├── 2026/
├── _index/
│   ├── articles.jsonl     # 每篇元数据（日期/格式/字数/图片数）
│   ├── corpus.jsonl       # 合并语料（含正文，可直接入库）
│   ├── manifest.csv       # 表格清单
│   └── organize.log       # 移动记录（可回滚）
└── _orphan/               # 无法归属的媒体（如评论图片）
```

特点：

- 按 `年/月/日期-时间 标题` 分层，文件统一为 `article.<ext>`
- 图片、封面、视频按标题和日期自动归位
- 文件名中的 `quot` 等 HTML 实体残留会自动归一化匹配
- 不删除任何文件，移动记录可追溯

## 同步到 MySQL

下载或整理后的文章可以增量写入 `jzyh.toolbox_news`。

先配置 `backend/data/db.env`（已加入 `.gitignore`，不会提交）：

```ini
JZYH_DB_HOST=182.92.125.235
JZYH_DB_PORT=3306
JZYH_DB_USER=jzyh
JZYH_DB_PASSWORD=你的密码
JZYH_DB_NAME=jzyh
```

手动同步：

```bash
# 预览（不写库）
python -m backend.app.tools sync --root "C:/Users/Administrator/Desktop/晋城职业技术学院知识库"

# 实际写入
python -m backend.app.tools sync --root "C:/Users/Administrator/Desktop/晋城职业技术学院知识库" --apply
```

自动写入：

- CLI：下载时加 `--sync-db`，任务结束后自动增量同步
- Web：在「下载设置」勾选「同步到数据库」
- 定时：以管理员身份运行 `scripts/install_sync_task.ps1`，每天 09:00 自动同步

同步规则：

- 按标题归一化去重（自动忽略 `quot` 等 HTML 实体残留），已存在的文章不会重复插入
- `content` 使用文章正文 HTML，`summary` 取正文前 200 字
- `cover` 自动取正文第一张非 gif 图片；站内 `/fileupload/` 路径会补全为 `https://2021.sxjczy.cn`
- `category` 根据标题关键词推断「公告 / 学院新闻」
- `source` 统一为「晋城职业技术学院」，`views` / `is_top` / `is_featured` 默认 0

补全历史缺失封面：

```bash
python -m backend.app.tools fill-covers --root "C:/Users/Administrator/Desktop/晋城职业技术学院知识库"
python -m backend.app.tools fill-covers --root "..." --apply
```

修复历史下载中空白 HTML/PDF：

```bash
python -m backend.app.tools fix-hidden --root "C:/Users/Administrator/Desktop/晋城职业技术学院知识库"
```

纯文本公告等没有图片的记录会保持 `cover = NULL`，由前端显示默认占位图。

## 监测公众号更新

监测 `backend/data/shortcuts.json` 中的公众号（需有 `biz`），发现本地未下载的文章会：

1. 按 RAG 结构下载到本地知识库
2. 重建 `_index` 索引
3. 增量同步到 `jzyh.toolbox_news`（含封面）

```bash
# 预览
python -m backend.app.tools monitor --root "C:/Users/Administrator/Desktop/晋城职业技术学院知识库" --dry-run

# 执行一次
python -m backend.app.tools monitor --root "C:/Users/Administrator/Desktop/晋城职业技术学院知识库"

# 常驻：每 30 分钟
python -m backend.app.monitor --root "C:/Users/Administrator/Desktop/晋城职业技术学院知识库" --loop 1800
```

安装定时任务（管理员 PowerShell）：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_monitor_task.ps1
powershell -ExecutionPolicy Bypass -File scripts\install_monitor_task.ps1 -Minutes 60
```

说明：

- 监测依赖微信本地凭据（`uin` / `key`）。key 过期时会提示「凭据验证失败」，需在微信打开任意公众号文章后重试。
- 默认每个公众号检查最新 1 页（10 篇），单次最多下载 20 篇，可用 `--pages` / `--max-articles` 调整。
- 去重按标题归一化，已存在的文章不会重复下载。
- 日志写入知识库根目录 `monitor.log`。
- Web 端：在快捷列表点击「检查更新」，日志面板会实时显示监测过程、新文章数量和错误提示；发现新文章会自动下载并同步数据库。

## 凭据从哪来

原工具的做法是：在微信内置浏览器打开公众号文章页后，请求 URL 会带上 `uin`、`key`、`pass_ticket`，这些值会出现在微信本地缓存/日志中。

本脚本按修改时间优先扫描以下目录（跳过缓存/媒体目录）：

- `%APPDATA%\Tencent\WeChat`
- `%APPDATA%\Tencent\xwechat`
- `%APPDATA%\Tencent\xwechat_files`
- `~/Documents/xwechat_files`
- `~/Documents/WeChat Files`
- macOS `~/Library/Containers/com.tencent.xinWeChat/...`

若自动扫描失败，用 `--uin/--key/--pass-ticket` 手动传入。

## 输出结构

默认使用 RAG 布局（`--layout rag`）：

```
downloads/
├── 2026/
│   └── 2026-01/
│       └── 2026-01-02-1800 文章标题/
│           ├── article.md
│           ├── article.html      # 导出 pdf 时也会生成
│           ├── article.txt
│           ├── article.pdf
│           ├── cover.jpg         # --media 时生成
│           ├── images/
│           ├── audio/            # --media 时生成
│           ├── video/            # 视频标识
│           └── media.json
├── _index/
│   ├── articles.jsonl            # 元数据索引
│   ├── corpus.jsonl              # 合并语料（含正文）
│   └── manifest.csv              # 表格清单
├── articles.csv                  # 汇总（标题/链接/时间/原创/阅读/点赞）
├── state.json                    # 断点状态（配合 --resume）
└── wechat_dl.log
```

需要旧的 `公众号/日期 标题` 结构时，加 `--layout classic`；不想自动生成 `_index` 时加 `--no-index`。

## 参数速查

| 参数 | 说明 |
|---|---|
| `--url` | 文章链接或公众号链接；可重复或用换行分隔多个；单篇不需要 key |
| `--biz` | 直接指定 `__biz`（替代公众号链接） |
| `--single` | 强制把 `--url` 都当作单篇文章下载 |
| `--uin` `--key` `--pass-ticket` | 手动凭据（覆盖扫描结果） |
| `--scan-only` | 只扫描并验证凭据 |
| `--out` | 输出目录，默认 `downloads` |
| `--format` | `md,html,txt,pdf` 任意组合，默认 `md` |
| `--no-images` | 不下载图片 |
| `--start-page` / `--end-page` | 分页范围，每页 10 篇 |
| `--since` / `--until` | 发布时间区间 `YYYY-MM-DD` |
| `--keywords` | 标题关键词，逗号分隔 |
| `--original-only` | 仅原创 |
| `--min-read` | 最低阅读量（会逐篇额外请求，较慢） |
| `--dry-run` | 只列出匹配文章，不下载、不写文件 |
| `--media` | 下载封面与音频；视频仅记录标识 |
| `--no-date-prefix` | 文件夹名不加日期前缀 |
| `--layout` | `rag`（默认，年/月/日期-时间 标题）或 `classic`（公众号/日期 标题） |
| `--no-index` | 不自动生成 `_index` 语料索引 |
| `--sync-db` | 下载完成后增量同步到 MySQL（读取 `backend/data/db.env`） |
| `--proxy` | HTTP(S) 代理，如 `http://127.0.0.1:7890` |
| `--retries` | 请求失败重试次数，默认 2 |
| `--delay` / `--page-delay` | 篇间/页间等待秒数，默认 3 / 5 |
| `--resume` | 跳过已下载文章 |
| `--self-test` | 离线自测解析与导出逻辑 |

## 已知限制

- PDF 依赖本机 Edge 或 Chrome（无头打印）；找不到浏览器时会跳过 PDF 并在日志提示。
- 视频无法直接下载（需要微信专用接口），`--media` 只记录 `vid` 到 `media.json`。
- 微信风控可能导致 `ret != 0`、返回非 JSON 或提示"操作频繁"；脚本会报错并保存进度，建议增大 `--delay`。
- `key` 有效期有限，过期后需重新在微信中打开文章页。
- 微信 4.x 的凭据可能不在明文缓存中，自动扫描不保证成功；此时请手动传入。
- 未实现评论、合集、文章划线，也未实现 MCP 服务。
- 只做静态解析，不注入微信进程、不修改客户端。

## 合规提醒

本脚本仅用于下载你有权访问的内容并做个人备份。请遵守微信平台规则、公众号作者版权与当地法律，不要用于批量采集、二次分发或商业用途。
