# 视频工作台 · Drama Workspace

**面向短剧剪辑团队的 Windows 桌面工作台。** 组长可以在一张项目卡上看清进度、缺了哪几集、该找谁，以及下一步该送审还是交付。剪辑师照常把成片放回约定目录，工作台根据分集表和实际文件核对进度。

[快速开始](#快速开始) · [分集与交审](#分集与交审) · [设置与交付模板](#设置与交付模板) · [质检与回传](#质检与回传) · [月度结算](#月度结算) · [数据与更新](#数据与更新) · [开发与测试](#开发与测试)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/board-dark.png">
  <img src="docs/images/board-light.png" alt="项目看板上的统计卡、阶段筛选和项目卡片，展示初版缺集与本轮修改进度">
</picture>

[浅色看板](docs/images/board-light.png) · [深色看板](docs/images/board-dark.png) · [版本 3.4.0](backend/version.py) · 截图使用虚构项目与示例分集

## 快速开始

已有工作台的用户请先看[数据与更新](#数据与更新)。下面的命令用于**全新目录**，运行环境为 Windows 10 / 11、64 位 Python 3.10 和 PowerShell。桌面窗口和分秒帧审阅需要 Microsoft Edge WebView2 Runtime。质检还需要在 `PATH` 中能找到 `ffmpeg` 与 `ffprobe`。可用 `Get-Command ffmpeg, ffprobe` 检查。

### 1. 安装到独立目录

```powershell
$env:PYTHONUTF8 = '1'
git clone https://github.com/vhdaqd0410/Drama-Workspace.git
Set-Location .\Drama-Workspace
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. 准备本机示例

这段命令保留已有配置。示例只使用仓库内的 `data/demo/` 目录，初始关闭成片监听。首次体验无需连接生产 NAS。

```powershell
if (-not (Test-Path -LiteralPath .\backend\config.yaml)) {
    Copy-Item -LiteralPath .\backend\config.example.yaml -Destination .\backend\config.yaml
}
if (-not (Test-Path -LiteralPath .\plugins\commission\config.json)) {
    Copy-Item -LiteralPath .\plugins\commission\config.example.json -Destination .\plugins\commission\config.json
}
New-Item -ItemType Directory -Force -Path .\data\demo\production, .\data\demo\team | Out-Null
```

### 3. 启动并扫描示例项目

下面的第一行创建一个空的示例项目。启动后在看板点 **扫描 NAS**，确认能看到「示例短剧」。扫描会读取示例配置指定的本地制作部目录。

```powershell
New-Item -ItemType Directory -Path .\data\demo\production\0001-10001-示例短剧 -Force | Out-Null
.\.venv\Scripts\python.exe main_desktop.py
```

桌面版使用本机端口 `8089`。关闭窗口后程序可能继续驻留托盘，彻底退出请用托盘菜单。只需要浏览器时，在桌面实例退出后从同一目录运行 `.\.venv\Scripts\python.exe main.py`，打开 [本机看板](http://127.0.0.1:8089/)。桌面浮窗、原生复制进度等功能依赖 Windows 桌面环境。

### 接入团队目录

先用专门的测试目录走一遍流程。确认读写权限和目标位置后，参照[配置模板](backend/config.example.yaml)，只修改本机 `backend/config.yaml` 中对应的路径。建议使用绝对路径，制作部和组内目录分开存放。

| 配置项 | 用途 |
| --- | --- |
| `nas.production_roots` | 制作部项目根目录列表，用于发现项目、读取素材和定位回传目标 |
| `nas.production_labels` | 路径与部门名称的对应关系，路径须与上一项一致 |
| `nas.group_root` | 组内工作目录，保存同步后的素材、初版、修改和交付版本 |
| `nas.unc_map` | 按需设置盘符和共享路径的映射，如 `'N:': '\\server\production'` |
| `output_dir_name` | 项目内的初版成片目录名 |
| `delivery_templates` | 各部门的交付根目录和版本清单。按顺序匹配部门关键词，空部门列表为通用模板 |
| `delivery_template_prompt` | 默认按部门自动建目录，设为 `true` 可在每次进入待交付时手选模板 |
| `fenmiaozhen` | 分秒帧项目列表的部门排除词和进行中状态。默认二部走独立交付流程 |
| `watcher.enabled` | 启用目录监听前，先核对本机的自动回传设置和目标目录 |

**刷新** 读取已登记项目的最新状态。**扫描 NAS** 会枚举配置里的制作部目录，用来发现新增项目。需要复制素材到组内目录时，单独点项目卡上的 **同步素材**。

## 分集与交审

项目看板上方按阶段筛选，五张统计卡也可以点。卡片左侧是当前状态，操作栏提示下一步。项目在审核和修改之间往返时，每轮各用一条审阅链接、一个修改目录。

| 当前阶段 | 组长的操作 | 工作台核对什么 |
| --- | --- | --- |
| 分集 | 选项目、剪辑范围和人员，分配后点 **同步到工作台** | 提示空缺和重复，预览、复制和表格都按每个人最早负责的集号排序 |
| 剪辑 | 在项目卡上检查输出和缺集 | 绿色集号已输出，红色集号待补。展开后可查负责人 |
| 待送审 | 上传初版，点 **已上传，送审** 或把状态改为 **审核中** | 记录初次送审，弹出本轮审阅链接窗口 |
| 审核 | 粘贴发给制作部的整段分享文案 | 识别短链和完整审阅链接，有多条时由组长选择 |
| 修改 | 选 **修改中**，点 **刷新批注** | 创建本轮目录，按未处理批注的集号去重，并按最新分集匹配剪辑师 |
| 复审 | 收齐后重新上传，粘贴新一轮链接 | 旧轮次的文件和链接不会抵扣本轮任务。审核通过后由组长确认进入待交付 |

### 一个人负责多段集数

在左侧选人，右侧点集号，按住 **Shift** 可以连续选择。点到别人的集号会直接转交，原负责人随即解除占用。误操作可以撤销，确认分配后再同步。

![四人分配 40 集的示例，林乔负责第 1 到 3 集和第 38 到 40 集](docs/images/assignment.png)

只剪前一部分时，选择 **前 30 集**、**前 40 集** 或自填上限。例如一部 80 集的剧只剪前 35 集，网格、输出进度、质检和回传按 1–35 集核对，原剧总集数仍为 80。范围也会影响组长的部数提成。

### 从批注找到还要催的集数

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/review-dark.png">
  <img src="docs/images/review-light.png" width="540" alt="第 1 轮修改已收齐 10 集，共 13 集，林乔缺 05，陈雨缺 32 和 89">
</picture>

图中 13 集有未完成批注，已经收到 10 集。点 **只复制缺件** 会先复查文件夹，只列出林乔的 05 集和陈雨的 32、89 集。点 **复制名单** 可得到本轮全部分工。

- 点击 **刷新批注** 才会读取分秒帧审阅页。当前支持可直接查看的 `mdl.ink` 和 `app.mediatrack.cn/reviews/` 分享。受密码保护、失效或读取不完整时会提示。钉钉文档的意见由组长另行核对。
- **检查文件夹** 只核对本轮目录。启用自动检查后，修改中且已绑定目录的项目约每 30 秒检查一次。正在导出、重复或集号不明的文件不会替代缺件。
- 当天可以依次建立 `1226修改`、`1226二次修改`、`1226三次修改`。升级前已在修改中的项目，先手动选择正确的目录。
- 收齐后每轮提醒一次。**收齐表示文件已交回，内容是否通过仍由制作部确认。** 工作台不会自动上传、发送消息或更改线上批注。

更多细节见[逐轮审核说明](docs/fm-review.md)。

## 设置与交付模板

打开 **设置 → 交付模板**，选好部门和要交的版本。项目切到 **待交付** 时，工作台会在组内项目下创建交付根目录和相应的子目录。通用模板默认有 6 个版本，二部模板有 7 个。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/settings-dark.png">
  <img src="docs/images/settings-light.png" alt="通用模板的 6 个版本中启用 5 个。左侧取消勾选工程截图，右侧预览只保留 4 个视频目录和 1 个字幕目录">
</picture>

**如果这批项目不交工程截图**，取消勾选 `5.工程截图`，右侧预览就从 6 个目录变为 5 个。点 **保存交付模板** 后，新项目会按这 5 项核对。已有文件会保留。需要交截图时，重新勾选该项即可恢复 5 张截图的要求。

| 想做什么 | 怎么设置 |
| --- | --- |
| 给另一部门单独配版本 | 选相近的模板，点 **复制为新模板**。在「适用部门」填写部门名中的关键词，多个关键词用顿号分开。留空的通用模板用于未匹配的部门 |
| 调整目录结构 | 填写「交付根目录」，用 **添加版本** 增加子目录。名称可以直接改，箭头调整顺序。每项填一个文件夹名，完整结构见「目录预览」 |
| 同一部门偶尔换交付要求 | 底部「进入待交付时」切换为 **每次手动选模板** 并保存。改状态时选本次使用的模板，取消选择会保留原状态 |

原来指向桌面 `000交付` 和 `000交付-二部` 的标准模板会使用内置清单，无需保留桌面副本。其他旧路径模板仍会复制原目录内容。要改用空目录，请点 **转为目录模板**，逐项核对版本并保存。保存模板不会立即改动已有项目。项目再次进入 **待交付** 时，会按当次选用的模板补齐缺少的目录。

设置页按「工作流」和「工作台」分为 9 个分类。搜索“质检”“提示音”或“备份”可直达对应页面。切换分类会保留当前草稿，保存交付模板只会提交模板和创建方式。

## 质检与回传

1. **待交付** 只补建缺少的目录。组内共享盘不可用或与同名文件冲突时，项目保留原状态。打开交付预览，可以按版本查看缺集和负责人。
2. **质检** 核对参与检测的版本。自定义视频版本名无法判断是否需要硬字幕时，可在质检页选「应有硬字幕」「应无硬字幕」或「不判字幕」。选择「不判字幕」仍可查文件数、黑帧、时长和帧率。报告按集列出异常，修复后支持重检。质检退回和制作部批注分开处理。
3. **待回传** 核对报告、项目和目标目录。复制和校验结束后进度才会到 100%。同名文件内容不一致时保留原件。使用新模板的项目如果缺版本，或只回传了部分版本，会保留在原位置，暂不自动归档。

**字幕只交一份时，字幕目录也只需一个。** 同一层已有 `4.字幕文件` 或 `SRT` 时，会沿用现有目录。交付预览、质检和回传会跳过重复的空占位目录，唯一的字幕目录为空仍会提示缺件。两份目录都有内容或按语种分开时，请分别核对。`3.无音乐有字幕` 属于视频版本。

<details>
<summary>查看示例 · 70 集项目中有 59 集字幕，缺少第 36 到 46 集</summary>

![交付预览里显示六个检查项，字幕文件缺十一集](docs/images/delivery.png)

</details>

桌面版可在顶部任务条、任务中心和浮窗查看进度。浮窗异常时，右键托盘图标选择 **重置桌面浮窗**。只想调整通知、提示音或动效，可在设置中搜索相应关键词。

## 月度结算

- **项目按业务月份归属。** 初版送审日期用于交期判断。个人卡片按分集汇总，并单列自定义项目的补录集数。点姓名查看具体项目和集号。
- **导出个人集数** 默认排除仍在剪辑中的项目，可单独勾选或恢复。名单按卡前、卡后分组，勾选组长时置顶。支持复制文本、Excel 和 PNG，桌面版保存图片时默认同时复制到剪贴板。排除项只影响本次导出。
- **半提成** 按选定的剪辑范围计算。例如组长整剧每部 100 元时，前段项目按 50 元计算，最终提成表会标注范围。实际金额由本机规则决定。
- **作废项目** 在项目详情中操作。项目和分工退出有效统计，保留历史记录与磁盘文件，之后可在设置中恢复。

## 数据与更新

**更新前先做一次手动备份。** 打开 **设置 → 数据与恢复 → 打开备份/恢复 → 立即备份**。在备份列表找到新快照，点 **恢复演练** 查看项目数。演练先保护当前库，再把验证过的副本放到 `data/backups/recovery/`，不会切换运行库或覆盖配置。

| 需要保留的内容 | 存放位置与注意事项 |
| --- | --- |
| 项目、分集、交付和质检记录 | 运行库为 `data/workbench.db`，采用 SQLite WAL 模式。运行时请用内置备份，单独复制主库文件可能遗漏最近的写入 |
| 快照和配套配置 | `data/backups/` 下的新版 `.db` 与同名 `.extra/` 目录要一起保存。每日自动快照保留最近 7 份，手动快照单独保留 |
| 本机设置和业务文件 | 保留 `backend/config.yaml`、整个 `data/` 和提成插件的本机配置、数据与导出目录。迁移时另存自定义模板、提示音和外部文件 |
| 素材、成片与交付版本 | 位于配置指定的项目目录。数据库快照不包含视频文件，需另行备份 |

升级时先等同步、质检、回传及导出结束，从托盘退出。保存一份旧程序和本机数据，在独立目录验证新版本，再按变更清单更新代码与依赖。重启后核对项目数、分集、设置和月报。已有安装无需重新复制示例配置。

示例默认只监听 `127.0.0.1`。首次运行会在本机配置中生成 `web.api_secret`。数据库、快照、审阅链接、人员名单和实际配置都应留在私有存储中。提交问题时可附脱敏后的操作步骤、版本和日志片段。

## 开发与测试

另建一个开发副本，按[快速开始](#快速开始)的前两步安装依赖并准备本地目录。仅在这个副本创建 `.drama-dev` 标记。该标记会阻止正式桌面和服务入口启动，测试使用临时目录和模拟数据。前端用例使用 Node.js，直接运行脚本即可。

```powershell
New-Item -ItemType File -Path .drama-dev -Force | Out-Null
$env:PYTHONUTF8 = '1'
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -X utf8 -m pytest tests -q
.\.venv\Scripts\python.exe -X utf8 -m pytest plugins\commission\tests -q
Get-ChildItem -LiteralPath .\tests -Filter '*_checks.js' | ForEach-Object {
    node $_.FullName
    if ($LASTEXITCODE -ne 0) { throw $_.Name }
}
```

主程序和提成插件分开运行测试。修改交付规则时，可先运行[模板与回传测试](tests/test_delivery_layout.py)、[质检测试](tests/test_scoped_qa.py)和[设置页检查](tests/settings_checks.js)。用例覆盖整剧、前 N 集、目录冲突、撤销编辑和部分回传。自动化测试使用临时目录，不向真实 NAS 写入。

### 项目结构

| 关注点 | 入口 |
| --- | --- |
| 桌面、托盘和浮窗 | [main_desktop.py](main_desktop.py) · [异常恢复](backend/desktop_recovery.py) |
| 本机服务与数据 | [main.py](main.py) · [Flask 应用](backend/app.py) · [SQLite](backend/db.py) · [快照](backend/backup_service.py) |
| 看板与交互 | [页面与样式](templates/index.html) · [原生 JavaScript](static/js/) · [统计口径](backend/features.py) |
| 项目与分集 | [扫描](backend/scan.py) · [素材同步](backend/sync.py) · [分集](backend/fenji.py) · [集号识别](backend/episode_number.py) |
| 分秒帧 | [审阅轮次](backend/fm_rounds.py) · [读取批注](backend/fm_reader.py) · [文件核对](backend/fm_files.py) |
| 设置 | [分类与搜索](static/js/workbench-ui.js) · [模板编辑](static/js/team.js) · [交付时选模板](static/js/delivery-template-picker.js) · [示例配置](backend/config.example.yaml) |
| 交付 | [目录规则](backend/output_dir_util.py) · [预览](backend/preview.py) · [质检](backend/qa_engine.py) · [回传](backend/deliver.py) |
| 结算 | [个人集数导出](backend/person_export.py) · [提成服务](backend/commission_service.py) · [提成插件](plugins/commission/) |
| 回归测试 | [主程序与前端](tests/) · [提成插件](plugins/commission/tests/) |

### 路线图与维护

当前版本为 [v3.4.0](backend/version.py)。[路线图](ROADMAP.md)记录历次规划。当前业务规则和接口见 [CONTEXT.md](CONTEXT.md)，开发隔离和更新检查见 [AGENTS.md](AGENTS.md)。修改统计口径时同步更新说明和回归用例。改动前端脚本时记得更新页面对应的资源版本号。

---

MIT License · [vhdaqd0410](https://github.com/vhdaqd0410)
