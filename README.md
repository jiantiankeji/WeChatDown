# 微信公众号下载器 2.1

Windows 10/11 x64 桌面应用。Rust 负责请求、解析、导出、归档和同步，Tauri 2 将 Vue 3 界面嵌入同一个 EXE。界面直接通过 IPC 调用后台任务。桌面与命令行共用同一套实现，无需 Python、本地 HTTP 服务或 Node.js 运行环境。

## 使用

双击 `dist-release/公众号下载器.exe`。系统需要 [WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/)，生成 PDF 还需要 Edge 或 Chrome。

1. 粘贴一条微信文章链接，解析公众号并预览正文。多条链接可每行一条，解析后自动去重。公开单篇文章可直接下载。
2. 获取历史文章时会自动扫描当前电脑上微信进程内存与本机微信缓存（如 `%APPDATA%\Tencent\xwechat\radium\web\profiles`）中的 uin、key、pass_ticket；扫描为只读，凭据仅保存在内存中用于本机请求，不写入磁盘。若微信以更高权限运行，进程扫描可能需要以管理员身份启动本应用，失败时会退回缓存扫描。也可在“手动凭据”中提供本人有权使用的参数，手动凭据优先于自动扫描。点击“验证”会列出候选并逐个验证。可解析带 `__biz` 的公众号主页或文章链接。
3. 列表支持按标题、日期和原创标记勾选。点击“导出清单”将选中条目写入归档目录中的 `exports`。下载配置可选 Markdown、HTML、TXT、PDF、图片、封面和音频，视频仅保存标识。
4. “阅读量、目录与网络设置”提供最低阅读量、按年月或按公众号归档、请求间隔、超时、代理和重试设置。启用阅读量下限会额外请求统计信息，无法确认阅读量的条目会跳过并写入日志。
5. 启用续传后重新提交链接，应用会核对完成记录和所选格式的文件。点击“停止任务”后会在当前操作结束时退出。

## 批量任务与归档维护

在下载配置下方打开“收藏监测 · 历史批量下载 · 归档维护”。

| 任务 | 行为 |
| --- | --- |
| 收藏监测 | 对有公众号标识的收藏查新，跳过已归档标题和链接。可单次运行或定时检查。循环需保持应用运行，间隔 1 至 1440 分钟。 |
| 历史批量下载 | 使用当前来源或输入公众号标识，设置起始页、页数、上限、日期、关键词和原创条件。多个关键词用逗号分隔，匹配任意一个即可。 |
| 重建索引 | 扫描已归档文章，恢复索引、清单和语料库。已有索引先备份到 `_index`。 |
| 整理平铺文章 | 将 `[2025-06-12-1800]标题.md` 等文件和“图片”“视频”“封面”中的媒体归入年月目录，冲突文件保留并加编号。记录写入 `_index/organize.log`。 |
| 归位孤立媒体 | 按标题和时间将 `_orphan` 下可确定归属的媒体移回文章目录。 |
| 修复空白页面 | 修复旧 HTML 正文隐藏样式，已有 PDF 会重新打印。原文件先保存到该篇的 `_backup`。 |
| 预览与补录数据库 | 按标题增量补录，尝试更新异常封面。 |
| 补全数据库封面 | 仅补空封面，优先选择本地正文合适配图，再尝试数据库正文配图。 |

“仅预览”不会移动或写入归档文件，不会写入数据库或上传 OSS。历史查询和监测预览会请求微信，数据库预览会只读查询 MySQL。执行前请核对归档目录和日志。同步需明确选择，监测不会默认写入数据库。

## 数据和配置

- 构建时会把仓库根目录 `data/` 中的配置文件内嵌进 EXE，启动时不会向 EXE 目录释放文件。归档默认目录：从源码仓库的 `dist-release` 运行时使用仓库根目录的 `downloads/`；将 EXE 单独复制到可写目录运行时使用 EXE 同级的 `downloads/`。已有便携版数据目录优先。自定义下载位置可在界面保存。
- 收藏和目录设置分别存放在 `shortcuts.json`、`settings.json`，微信手动凭据与服务连接信息分别存放在 `session.bin`、`services.bin`，以 Windows 当前用户 DPAPI 加密。运行时优先读取并在界面保存到 `%APPDATA%\cn.local.wechatarchive\data\`；该目录尚无对应文件时回退到 EXE 内嵌配置。内嵌的加密配置只在生成它的 Windows 账户下有效，换电脑或账户后解密失败会回退为空配置，需重新配置。内嵌数据来自构建机，分发 EXE 前请确认其中不含个人数据或密钥。自动扫描的微信凭据只在内存中使用，不会写入这些文件。
- 旧版归档可以直接使用。应用识别已有的 `_index/articles.jsonl`、`.source_url` 和 `state.json`。新归档额外保存 `.archive.json`，未选择 HTML 时保存 `.body.html` 以支持同步和知识库导出。时间无法识别时按当前本机时间归档。只有 PDF 的旧文章缺少可读取正文，会跳过正文导出。
- “生成知识库包”按分类规则生成 Markdown、分类清单和 README。默认每批 50 篇，输出目录为 `rag_upload`。若输出目录非空则创建带时间的子目录。
- “仅同步到数据库”会直接写入已配置的 MySQL 表 `toolbox_news`。需要字段 `id, title, date, summary, cover, views, category, source, content, is_top, is_featured`。远程连接启用 TLS 验证。数据库连接测试只执行 `SELECT 1`。
- 配置完整的 OSS 后，执行同步或生成知识库包会上传本地正文图片。使用标准地域 Endpoint，例如 `https://oss-cn-hangzhou.aliyuncs.com`，连接测试读取 Bucket 信息。未配置时保留可用的远程地址。
- 环境变量可补充空白配置。支持 `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PASSWORD`、`MYSQL_DATABASE`，以及 `OSS_ENDPOINT`、`OSS_BUCKET`、`OSS_PREFIX`、`OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`。`WECHAT_ARCHIVE_SOURCE` 设置署名，`WECHAT_SITE_BASE` 补全相对图片地址，`WECHAT_KNOWLEDGE_ROOT` 设置命令行维护与监测的默认目录。

## 同一个 EXE 的命令行模式

在 PowerShell 7 中，使用管道等待窗口子系统的程序并显示输出。无参数启动时进入图形界面。

```powershell
$app = '.\dist-release\公众号下载器.exe'
& $app --help | Out-Host
& $app --self-test | Out-Host
& $app download --url 'https://mp.weixin.qq.com/s/...' --format md,html --resume | Out-Host
& $app download --biz '公众号标识' --start-page 1 --end-page 3 --min-read 100 --dry-run | Out-Host
& $app monitor --pages 2 --max-articles 20 --dry-run | Out-Host
& $app monitor --pages 1 --loop 1800 | Out-Host
& $app verify --biz '公众号标识' | Out-Host
& $app reindex --root '.\downloads' | Out-Host
& $app organize --root 'D:\articles' | Out-Host
& $app repair --root 'D:\articles' | Out-Host
& $app fix-hidden --root 'D:\articles' | Out-Host
& $app sync --limit 20 | Out-Host
& $app fill-covers | Out-Host
& $app rag-export --root '.\downloads' --rag-batch 50 | Out-Host
```

维护命令 `reindex`、`organize`、`repair`、`fix-hidden`、`sync` 和 `fill-covers` 默认预览，加 `--apply` 才执行。下载和监测默认执行，使用 `--dry-run` 预览。知识库导出会直接写入。可用 `import-settings --root 目录` 从旧版 `db.env`、`oss.env` 一次性导入连接配置，导入后会加密回读验证，拒绝覆盖不同的现有配置。

## 构建和测试

构建机需要 Rust stable MSVC x64、Visual Studio C++ 构建工具、Windows SDK、Node.js 22.12+、npm 和 PowerShell 7。在根目录执行以下命令。

```powershell
./scripts/build-desktop.ps1 -Test -SmokeTest
cargo test --locked --release --manifest-path desktop/Cargo.toml -- --include-ignored
```

第一条命令按锁文件构建并验证 EXE。依赖已缓存时可加 `-Offline`。第二条包含调用本机无头浏览器的 PDF 测试。产物未签名。Rust 源码位于 `desktop/src`，界面位于 `frontend/src`，主入口分别为 `main.rs` 和 `App.vue`。

仅下载有权访问和保存的文章。实际可用性受页面结构、凭据有效期、服务权限和访问频率限制。
