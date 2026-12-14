# 微信公众号文章下载器

一个本地运行的公众号文章下载与归档工具，提供 Vue 网页界面和 Python 命令行。下载任务在本机执行，连接配置和凭据保存在本机数据目录。

## 功能

- 下载单篇文章或公众号历史文章，支持关键词、日期、原创和阅读量筛选。
- 导出 Markdown、HTML、TXT、PDF，并可保存图片、封面和音频。
- 按日期整理文章，生成本地索引和清单，支持断点续传。
- 在网页界面查看任务日志、预览文章、管理常用链接和下载目录。
- 可选配置 MySQL 增量同步和阿里云 OSS 图片存储。
- 在网页端把本地归档整理成可上传 RAG 知识库的分批 Markdown 包，可配置每批篇数、处理上限和输出目录。
- 修改数据库密码或同步失败后，可仅把本地已归档文章重新同步到 MySQL，不会重新下载文章。
- 自动扫描微信本地凭据，也可在网页界面手动配置。

## 运行环境

- Python 3.10 或更新版本。
- Node.js 18 或更新版本，用于构建网页前端。
- PDF 导出需要本机安装 Microsoft Edge 或 Google Chrome。
- MySQL 同步和 OSS 上传为可选功能，需要配置对应服务账号。

## 快速开始

在项目根目录运行：

```powershell
python -m pip install -r backend/requirements.txt
cd frontend
npm ci
npm run build
cd ..
python -m backend.main
```

启动后，在浏览器打开 `http://127.0.0.1:8765`。开发前端时，可另开终端运行 `cd frontend && npm run dev`。

## 网页设置

顶部的“连接设置”可以配置 MySQL 和 OSS。每个服务都支持连接测试；密码与密钥只在保存时提交，读取设置时后端只返回是否已配置，不会把原值发送给浏览器。密码输入留空表示保持已有值，页面提供单独的清除选项。

如果数据库同步因为密码未配置或连接失败而中断，重新填写密码后，可以在“连接设置 → 数据库”点击“仅同步到数据库（不下载）”，或直接点击“下载配置”卡片中的“仅同步到数据库”。它会先保存当前连接设置，再读取当前下载目录的本地归档，只补录 MySQL 中缺少的文章，不会请求微信接口，也不会重新下载文章、图片或导出文件。重复点击是安全的：已存在的同标题文章会被跳过，但若其封面是校徽 logo、动图或装饰小图，会按正文首张正常配图自动修复。封面选择会跳过校徽 logo、GIF 动图以及过小或过扁的装饰图。

配置保存在 `backend/data/db.env` 和 `backend/data/oss.env`。打包版会把运行数据放在 EXE 同级的 `data` 目录。环境变量可以补充空白配置项：

| 服务 | 环境变量 |
| --- | --- |
| MySQL | `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE` |
| OSS | `OSS_ENDPOINT`、`OSS_BUCKET`、`OSS_PREFIX`、`OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET` |

配置文件的非空字段优先于同名环境变量。不要把本机 `data` 目录、凭据或带有真实连接信息的配置文件提交到版本库。

归档与监测工具还支持以下环境变量：

| 变量 | 用途 | 默认值 |
| --- | --- | --- |
| `WECHAT_KNOWLEDGE_ROOT` | 监测、整理与同步使用的本地知识库根目录 | `~/Desktop/公众号知识库` |
| `WECHAT_ARCHIVE_SOURCE` | 数据库同步的 `source` 字段与 Markdown 导出署名 | `微信公众号` |
| `WECHAT_SITE_BASE` | 补全正文中相对图片地址的站点前缀 | 空 |

MySQL 同步目标为 `toolbox_news` 表，需要该表包含文章标题、日期、摘要、封面、正文等同步字段。网页中的“测试连接”只验证账号能否连接数据库，不会写入数据。

## 命令行

从项目根目录运行：

```powershell
# 交互式下载
python -m backend.app.cli

# 下载单篇文章
python -m backend.app.cli --url "https://mp.weixin.qq.com/s/..."

# 下载公众号文章，可组合使用日期、关键词和导出选项
python -m backend.app.cli --url "https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=..." `
  --since 2025-01-01 --format md,html --out downloads

# 预览待同步内容，不写入数据库
python -m backend.app.tools sync --root "D:/articles"

# 确认后执行数据库同步
python -m backend.app.tools sync --root "D:/articles" --apply
```

查看所有参数：

```powershell
python -m backend.app.cli --help
python -m backend.app.tools --help
```

## 打包 Windows EXE

```powershell
scripts\build.bat --no-config
```

产物位于 `dist-release`。分发版默认不复制本机配置；首次启动时会创建数据目录。若要在可信的本机环境中保留已有配置，可在确认配置内容后运行 `scripts\build.bat`。

应用图标由 `assets/app.ico` 提供（包含 16–256px 多尺寸），`scripts/build.py` 打包时会自动嵌入 exe；替换图标后重新打包即可生效。

## 项目结构

```text
backend/
  app/
    web/              本地 HTTP 服务、API 和任务流
    integrations/     MySQL、OSS 及连接设置
    cli.py            下载命令行
    client.py         微信接口客户端
    credentials.py    本机凭据扫描与管理
    downloader.py     下载、续传和文章状态
    parser.py         链接及文章解析
    exporters.py      文件导出和媒体下载
    indexer.py        本地归档索引
    organizer.py      文件整理和修复
    paths.py          本机数据目录和设置路径
  data_templates/     不含账号信息的初始配置模板
  main.py             本地网页服务入口
frontend/             Vue 3 + Vite 界面
scripts/              Windows 打包脚本
```

## 本机数据与隐私

`backend/data/`、下载目录、构建产物、日志和虚拟环境均为运行数据或本机构建文件，不属于源码；`.gitignore` 已排除这些路径。程序不内置任何公众号收藏，收藏只保存在 `backend/data/shortcuts.json`，首次运行从空列表开始。请不要把真实密码、访问密钥、微信凭据、个人路径或私有服务器地址写入 README、示例配置或提交记录。

微信凭据和数据库/OSS 密钥会以本地配置文件形式保存。请限制本机账户访问权限；共享或分发 EXE 时使用 `--no-config`，并自行确认下载目录和日志中不含需要保密的内容。

## 已知限制

- 微信接口和本地凭据格式可能变化，凭据过期后需要重新扫描或手动更新。
- 下载受微信访问权限、频率限制和网络环境影响。
- 视频文件不直接下载；可选媒体处理会保存相关标识。
- OSS 配置仅用于同步流程中的图片上传；未配置 OSS 时会保留可用的远程图片地址。

请仅下载你有权访问和保存的内容，并遵守平台规则、著作权要求及适用法律。
