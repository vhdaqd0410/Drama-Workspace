# 视频工作台 · 开发与口径说明（CONTEXT.md）

> 当前版本 **v3.4.0**（`backend/version.py` 单一来源）。README 的路线图/文件清单/版本徽章应与之保持一致；
> 若某文件新增/删除/改名，请同步更新 README「项目结构」与本文档「后端路由清单」。

本文件是给开发者/后续维护用的**单一事实来源**：说明架构、关键数据口径、路由约定与代码导航，
避免后续改动再次出现"口径不一致"或"不知道数据从哪来"的问题。

> 维护规则：凡修改任何"统计/指标/口径"相关的代码，必须同步更新本文件对应小节。

---

## 1. 技术栈与运行方式

- **后端**：Python 3 / Flask + waitress，SQLite（WAL）数据库 `data/workbench.db`。
- **前端**：原生 JavaScript SPA（无框架），单页模板 `templates/index.html`，脚本在 `static/js/`。
- **桌面端**：pywebview 外壳（`main_desktop.py`）+ 系统托盘 pystray；浏览器也可访问。
- **NAS 集成**：扫描 O 盘/组盘目录发现项目；`config.yaml` 是唯一配置源。
- **鉴权**：`_auth_gate` 需要 `X-API-KEY` 请求头或 `?key=`；`_PUBLIC_PREFIXES` 放行白名单（如 `/api/thumbnail`）。

---

## 2. 数据库表（`data/workbench.db`）

| 表 | 说明 | 关键字段 |
|---|---|---|
| `projects` | 项目主表 | `name`(唯一), `department`, `project_month`(动态列), `custom_status`, `delivery_status`, `total_episodes`, `current_episodes`, `episode_plan`(JSON: `{集数:剪辑师}`), `delivered_date`(YYYY-MM-DD), `production_path`, `group_path` |
| `project_todos` | 项目待办 | `project_name`, `text`, `done`, `priority`, `created_at` |
| `audit_logs` | 审计/时间轴 | `project_name`, `action`, `detail`, `created_at` |
| `sync_logs` | NAS 同步日志 | `project_name`, `status`, ... |
| `delivery_logs` | 成片回传日志 | `project_name`, `file_size`, `status`, `created_at` |
| `qa_runs` / `qa_runs_items` | 质检记录 | ... |

> 注意：`project_month`、`delivered_date` 等是通过 `ALTER TABLE ADD COLUMN` 迁移追加的动态列；
> 修改 `projects` 结构时先确认是否已在 `db.py` 的迁移逻辑里。

---

## 3. 核心统计口径（务必统一，勿各写一套）

| 指标 | 定义 | 权威来源 |
|---|---|---|
| **总项目数** | 有制作痕迹的项目（去重） | `scan.compute_overview_stats().total` |
| **本月项目 / 当月项目数** | `project_month == 当前 YYYY-MM` 且有制作痕迹 | `compute_overview_stats().this_month` |
| **本月已完成 / 当月已完成** | 上述本月项目里 `custom_status == '已完成'` | `compute_overview_stats().this_month_done` |
| **制作中 / 进行中** | 上述本月项目中排除空状态、待同步和已完成 | `compute_overview_stats().producing` |
| **本月项目构成** | 本月已完成、制作中，以及有制作记录但状态为空或待同步的项目 | `compute_overview_stats` |
| **各剪辑集数（剪辑师工作量）** | 从项目 `episode_plan`（分集数据，最终口径）逐集计数到对应剪辑师，按 `project_month` 过滤当月 | `features.aggregate_editor_workload()`（三端点同源） |
| **当月状态分布** | 前端 `projects` 数组按 `project_month == 当前月` 且有制作记录，复审归入审核，质检退回单列待修复 | 首页 `renderOverviewCharts` |
| **交付日期** | `projects.delivered_date`（YYYY-MM-DD），非空即计入交付日历该日 | `/api/insights/calendar` |
| **月度报告项目清单** | DB `projects` 按 `project_month == 所选月份` | `/api/report/monthly` |
| **回传数据量** | `delivery_logs` 按当月 `created_at` + `status='success'` | `/api/report/monthly` 的 `delivery_stats` |

### 关键约定
- **"当月"一律指 `project_month`，不是 `created_at`**。`created_at` 是记录创建时间，不能当业务月份用。
- **前端统一用 `window._overviewStats`（来自 `/api/projects` 的 `overview_stats`）** 显示首页/洞察的 KPI，避免各端口径漂移。
- **各剪辑集数统一用 `features.aggregate_editor_workload(db, month=...)`**（数据洞察 `/api/insights/summary`、数据看板 `/api/stats/dashboard`、月度报告同源）。统计口径始终以分集数据(`episode_plan`)为最终数据源；`editor_workload` 列仅向下兼容、不被统计读取。
- **数据洞察 KPI 用 `features.compute_insights_summary(db, month)`**：本月项目=有制作痕迹且 `project_month==当月`；本月已完成=其中 `custom_status=='已完成'`（**不是 `delivered_date`**）；制作中=其中状态非空且排除待同步和已完成。
- **分集解析统一用 `fenji_parser.parse_assign_line()`**（features / enhanced_routes / fenji 三处共用，避免正则漂移）。

---

## 4. 关键路由清单

### 项目阶段及逐轮审阅
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects?board=1` | 首页按 `sections` 和 `board_indices` 还原项目顺序，`reviews` 仅含卡片摘要。 |
| POST | `/api/bulk/import_episodes` | 同步分集时 `start_editing=true` 只推进初始阶段。 |
| POST | `/api/project/<name>/custom_status` | 兼容旧状态。`expected_status` 和 `expected_review` 防止过期操作。`prompt_review` 表示进入新审核轮次。 |
| POST | `/api/fm-review/parse` | 从 `text` 提取本轮审阅链接，仅解析，不访问外站。 |
| GET | `/api/project/<name>/fm-review` | `?summary=1` 返回 `card`。打开面板才取含链接和人员的 `review`。 |
| POST | `/api/project/<name>/fm-review` | 当前轮 `token` 配合 `action`。`link`、`refresh` 保存链接和读取批注。`folders`、`bind`、`create`、`check`、`auto` 管理目录。`open`、`upload` 打开目录或上传页。旧预览入口用 `preview_upload` 核对目录。 |
| GET | `/api/qa/browse_dirs?lazy=1`、`/api/qa/project_dir` | 先列项目，选定后用 `name` 和可选的 `selected` 定位实际模板目录。 |
| POST | `/api/deliver_folder/<name>` | 从质检结果发起回传时传 `qa_run_id`，核对最新报告和实际交付目录。 |

审阅接口遵循原有鉴权，响应设置 `Cache-Control: no-store`。制作部副本单独检查时标注 `inspection_only`。取消、解码中断、无有效结果或异常时只撤回本轮临时质检阶段。`audit_logs` 保留本次“质检退回”原因，重同步后继续归类为质检待修复。

### 数据洞察 / 交付日历（`backend/features.py`）
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/insights/summary` | 洞察汇总（含 monthProjectCount/monthCompleted/inProgress/statusMap/editorEpisodes/memberCount） |
| GET | `/api/insights/calendar?month=YYYY-MM` | 交付日历 `{days:{YYYY-MM-DD:[项目名]}}` |
| POST | `/api/project/<name>/delivered_date` | 设置/清除项目交付日期 `{date:'YYYY-MM-DD' or ''}` |
| POST | `/api/insights/sync_delivery_dates` | 从分集目标表格读胶片日期，更新 `delivered_date` |
| GET | `/api/insights/export?save=1` | 导出项目档案 CSV；`save=1` 时保存到 `data/exports/` 并返回路径 |
| POST | `/api/insights/export/open_folder` | 用资源管理器打开导出目录 |

### 待办（`backend/features.py`）
| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/api/project/<name>/todos` | 查询/新增待办 |
| PUT/DELETE | `/api/project/<name>/todos/<id>` | 更新(勾选)/删除待办 |

### 项目 / 统计 / 报告（`backend/bulk_api.py`, `enhanced_routes.py`）
| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/projects` | 富集项目列表 + `overview_stats` |
| GET | `/api/stats/dashboard` | 剪辑师工作量 / 部门统计 / 产能趋势(近6月) |
| GET | `/api/report/monthly?month=` | 月度报告；`/export` 下载 Excel |
| GET | `/api/project/<name>` | 项目详情 |

---

## 5. 交付日期联动逻辑（重要）

- 项目 `custom_status` 改为 **"已完成"** 时（`deliver.set_custom_status`），若尚无 `delivered_date`，自动写为当天日期。
- 分集管理导出到目标表格后（`export_excel` 写目标文件成功），**后台线程自动**调用 `features.sync_delivery_dates_from_target()` 读取胶片日期更新 `delivered_date`。
- 因此交付日历会随"状态改已完成 / 分集导出"自动更新，无需手工同步。
- 交期提醒与最终交付状态分开。通知改期和日历日期使用 `delivered_date`，缺失时兼容 `due_date`。单项、批量及成功的初版回传首次由“剪辑中”或“待提交审核”进入“审核中”时，在同一事务中记“初版交付”事件。历史取状态变更或成功的初版交付日志中最早的日期。该证据保留，不随 90 天日志清理失效。
- 通知中心、托盘、任务中心和交付日历只对尚未送审的初版发出逾期提醒。已送审、修改中、后续交付或质检阶段、已完成及归档项目不再催交。复审或退回剪辑不改变首日。归档只读看板索引，首次加载允许读取一次归档目录。历史缺少首日的记录不根据胶片计划日推定送审日。明确记录的旧交付日期仍用于历史统计。

---

## 6. 前端导航

- **页签**（`switchTab(name)`）：`dashboard`(首页) / `fenji`(分集) / `qa`(质检) / `activity`(动态) / `report`(月度报告) / `editor`(剪辑师) / `nameplate`(人名条) / `settings`(设置)。
- **全局命名空间**：`static/js/wb-shared.js`（`window.WB` 命名空间，最先加载；含**统一转义 `WB.escHtml`**，全站禁止再各自定义 escHtml/htm/jsq，避免三处定义不一致）。`static/js/wb-features.js`（剪辑师视图 `WB.editor` / 离线只读 `WB.offline`）、`static/js/wb-mobile.js`（手机端专属界面）。
- **分集解析统一**：`static/js/fenji-core.js`（`FenjiCore` 分集工具/去重）+ 后端 `backend/fenji_parser.py`（`parse_assign_line` 三处共用，避免正则漂移）。
- **新增后端接口**：`backend/schedule_api.py` 提供 `/api/editor/view`(剪辑师聚合)、`/api/offline/cache`(离线缓存打包)；`/api/projects/episodes_status_batch`(批量集数进度，N+1 优化，在 enhanced_routes.py)；`/api/insights/*` 与 `/api/commission/*`（数据洞察/交付日历/提成绩效，见 backend/features.py、commission.py）。
- **新增 DB 列**：`projects.output_dir_name`(成片目录项目级覆盖)、`projects.delivery_folder`(交付目录项目级覆盖)。
- **集号识别单源**：`backend/episode_number.py` 是集号提取正则与逻辑的唯一来源，`deliver.py` 与 `preview.py` 均通过 `self._extract_episode_number` 委托它，避免正则漂移。
- **CEP 插件联动**：`plugins/premiere-cep/` 是 Premiere Pro CEP 插件（读取项目/标记剪辑完成/更新集数）。后端为支持它：`/api/*` 已开放 CORS（`Access-Control-Allow-Origin:*` + OPTIONS 预检，仍走 X-API-KEY 鉴权）；新增 `POST /api/project/<name>/set_episodes`（更新 current/total_episodes，供外部工具调用）。
- **目录名统一解析**：`backend/output_dir_util.py` 是成片输出目录名 / 交付目录名的唯一解析源，`sync.py` 与 `watcher.py` 均调用它，避免重复漂移。
- **本地剪辑项目**：`backend/local_project.py` 提供 `create_local_project()`，根据分集分配(`episode_plan`)确定"我"(设置项 `my_editor_name`)负责的集数，在本地项目盘(设置项 `local_project_root`)创建「序号-项目名」文件夹(序号用 `_next_seq` 递增)，复制模板结构(设置项 `local_project_template`)，并**只拉取负责集**的素材(扁平复制到 `01原素材/第N集 剪辑师名/`)。接口 `POST /api/project/<name>/create_local_project` 为异步(后台线程)，进度经 `GET /api/project/<name>/local_project_progress` 轮询。集号识别 `_extract_episode_number` 会**排除结构目录序号**(`NN_结构词` 如 `01_抽卡素材` 不算集号)，避免误拉全部素材。
- **制作部自动扫描**：`backend/project_scan_service.py` 提供 `start_scheduler()`，daemon 线程每 10 分钟调用 `scan_projects()` 自动发现制作部新建项目(幂等 upsert)，在 app.py 启动时注册。`scan.py` 的 `_looks_like_project` 已修复：编号正则放宽为任意位置 4-6 位数字，且 `_CATEGORY_WORDS` 移除"海外/国内"(避免误伤含"国内版/海外版"的项目名)。
- **手机远程访问**：后端 `web.host` 已改为 `0.0.0.0`（`backend/config.yaml`），`main_desktop.py` 的 `_run_server` 也从 config 读取 host（默认 0.0.0.0）。通过 **Tailscale 组网**访问（电脑 `100.68.53.62`），不暴露公网。API key 由后端在渲染 `index.html` 时自动注入 `window.__API_KEY__`，手机端无需处理。安卓 WebView 壳 App 源码在 `mobile-app/WorkbenchMobile/`。

## 7. 隐私与 .gitignore

- 真实业务数据（`data/workbench.db`、`data/backups/`、`data/thumbs/`、`data/exports/`、`data/fenji_targets/`、插件数据/输出）均已在 `.gitignore`，**不得提交**。
- 提交前用 `git status` 确认没有把运行时产物打进仓库。

## 8. 数据保护和工作台交互

- 带 `.drama-dev` 标记的独立副本使用测试配置和本地目录，阻止直接启动或重启桌面入口。后端导入时不启动备份、扫描和交付日期定时器。生产安装目录禁止建立该标记。
- `GET /api/deliver_status/<项目名>` 返回内存任务，包含 status、pct、message。交付子目录批次包含 results，部分失败返回 error、partial 和 failed_folders。重复原批次将跳过内容一致的文件。初版/整目录回传按已验证文件计数，子目录批次按已验证文件夹计数。
- `POST /api/backup/create` 始终新建手动快照，`GET /api/backup/list` 同时列出历史格式。自动快照按日保留最近 7 份，不自动清理手动、恢复前以及旧版文件。每个新版快照对应同名 .extra 目录，包含摘要及存在的配置文件，含敏感信息，请与数据库一起私密保存。
- `POST /api/backup/restore` 执行恢复演练。先校验来源，再创建当前库保护快照，最后在 data/backups/recovery 生成库副本。演练不会切换运行库，也不会覆盖配置。历史备份不具有新快照的源表计数证明。
- 本次未变更数据库结构、分集与报表统计定义。钉钉文档仍由组长手动核对，分秒帧意见按轮次读取。旧逐集派单、内网填报及验收入口已移除。历史 revisions、revision_links 和已有配置保留并纳入备份。
- 单项及批量设置“修改中”复用同一个按日期建目录的方法。建目录失败和状态更新成功分开提示。直接进入独立修改时用 `MMDD修改`，已有时复用。从分秒帧审核转修改、修改预览的手动新建按钮均按当天最高轮次自动续建（如 `1224三次修改`），兼容历史 `1224修改-2`。轮次由服务端再次扫描后确定，独占创建在组内成片目录下。修改预览与回传同时识别 `MMDD`、`MMDD修改`、`1224二次修改`、`1224第3次修改` 等原始目录名。同日按轮次从高到低排列，同名目录按项目成片目录的优先级取首项。播放指定轮次时不回退到原片。整文件夹与单文件回传使用相同的目标成片根目录，不因其他版本存在同名目录而改道。
- 刷新看板只枚举一次 `00已完成`。归档项目的成片、分集和交付统计按实际目录读取，不在刷新时回写 `projects.group_path`。同名在制目录优先，手动指定的其他目录和写入目标不变。进度查询中根据成片最大集号估算的总集数只用于本次显示，不覆盖已录入的总集数。
- 看板折叠区延迟创建卡片。点击统计按服务端月份、制作痕迹、状态去重筛选。每次刷新仅读取一次项目列表，按可见范围获取分集进度。
- 文件与文件夹批量回传返回 batch_id。桌面及手机按项目读取任务状态，核对批次编号与完成数量。任务丢失、部分失败及断线不能判定为本次回传成功。
- 看板沿用原版顶栏、统计卡、双图和项目操作布局。同步进度只读单项目状态。组盘存在同名目录不代表素材已同步完成，检查目录不写状态。同步结束只补空月份、未设或待同步的状态及尚未录入的总集数。

### 8.1 分集、进度与提醒

- 分段按每次出现校验。重复集、倒序和超出总集数阻止保存或导出，缺集需要确认。套用人员模板保留交集，补空缺优先分配给新成员。撤销栈仅在当前项目内有效。
- 一键同步等待目标 Excel 确认已写入。取消或追加失败保留草稿。没有配置目标时，须明确选择只同步工作台。
- 剪辑师页 `scope=active` 默认排除已完成，按分集表和可识别输出集号统计当前进度，读取失败单列未核实。切换全部项目包含历史。月报按项目月份、已完成状态、交付标记分别汇总。页面不再显示当月回传量，Excel 仍沿用原导出格式。绩效与提成沿用原统计口径。
- 剪辑完成检查实际缺集和仍在输出的文件。通知中心读取工作台实例的事件，桌面端以可操作气泡为主。忽略交期提醒仅限本地当天及本次交期。
- 外观开关只在当前 WebView 或浏览器保存。顶部刷新读取已有项目，制作部 NAS 扫描放在项目筛选栏。Ctrl+R 刷新，Ctrl+Shift+R 触发制作部扫描。数据洞察在月报，数据中心在设置，命令面板保留 Ctrl+P。隐藏工具箱入口，保留原插件及其配置。

### 8.2 月报、气泡和动效

- 月报概览、提成 / 绩效、个人卡片共用月份。按视图请求并丢弃过期结果，切换月份保留当前视图。提成取接口金额和计提集数，筛选及排序仅影响当前明细。
- 桌面新增青瓷、深海、暖砂与清响六音，画面及声音合成在 `backend/notification_design.py`。设置用 `GET /api/_self/bubble_render?inline=1` 获取内存预览，试听按未保存的音量。选择后点击保存才写 `data/notify_sound.json`，原配置继续有效，该文件纳入在线备份。
- 界面动效由本地外观设置控制。默认启用扫光和进度过渡，可切换精简模式，不修改系统动画或音量。
- 浅色首页沿用原工作台的彩色图标、浅蓝分区、整条项目状态色边、黄色月份、部门标签和橙红输出进度。深色沿用线性图标、深蓝面板、短色条与蓝色进度。切换时不重建卡片，不改变筛选或展开状态。
- 首页五张统计卡沿用原图标和配色。依次为有制作记录、本月项目、本月已完成、本月制作中、上月遗留未交。桌面常用宽度为等宽五列，间距 12 像素，左侧 37 像素彩色图标，右侧上方数字、下方标签。数字仍取 `overview_stats`，点击、回车、空格均可筛选。
- 分集页的集号格、人员、预览和工作量条按左侧同一人员配色，红色表示重复集数。预览、复制和表格继续按最早集号排序。质检概览无视频时通过率显示「—」。

### 8.3 实时进度与回传

- `backend/task_status.py` 的 `live_tasks` 将回传内存任务、质检进度和同步心跳统一成快照，按项目与任务类型去重。`GET /api/tasks/active` 供工作台顶部任务条使用，`GET /api/_self/tasks/active` 为桌面快照附加剪辑监控项目。快照本身不扫描 NAS。上传任务保留未完成队列，断线不能视为完成。
- Windows 桌面回传使用 `backend/windows_transfer.py` 的 `IFileOperation`，显示资源管理器复制进度窗口。复制前检查同名内容，复制回调再次阻止新增冲突，检查系统取消标记并核验目标文件。进度在完成核验前最多 99%。手动批量回传成片或修改文件时，整批待传文件只发起一次系统复制。取消时保留并核验已落盘的文件，不触发送审，重试跳过已核验一致的文件。前 N 集自动监听回传静默执行。非桌面复制仍用独占发布，NAS 不支持文件属性同步时不影响已校验内容。
- 初版与多版本交付的进度写入同一任务记录。复制中显示系统工作量进度，核验阶段保留该百分比并更新已核验数量。最后成功才到 100%，避免交付途中浮窗停在 0% 或倒退。
- 首页分集分配保留紧凑的“姓名 集数 | 姓名 集数”布局，按集号顺序用绿色、红色、灰色区分状态，仅悬停显示状态文字，不再展示素材同步、成片交付和视频质检三项固定状态行。已有操作入口保留。
- 分集范围或长度编辑结束后，后续单段分配保留长度自动顺延，固定多段分配作为预留。超出总集数时保留原后续数据并提示。撤销包含本次所有顺延，更新输入框时不重建行，避免焦点丢失。
- 分秒帧脚本跟踪所选文件整批数量、COS 分片及服务端完成响应，不能以单个请求归零作为完成。失败及重试不计重复，拖入整个文件夹时等待目录项全部枚举。待上传队列为空且整批成功确认后只通知一次。桥接调用串行节流，页面卸载后停报。
- 质检 HTML 报告生成且任务正常结束后，桌面 `report_ready_hook` 通过本机报告接口自动打开浏览器。取消和失败不触发自动报告。成片详情的上传按钮通过后端校验的项目目录同时打开资源管理器，与修改预览一致。

- 桌面任务浮窗保留原 56×56 应用图标，悬停列表和展开面板由 `backend/task_panel.py` 统一绘制为深色面板，每项任务采用标题、进度环与阶段说明。展开时限制窗口在屏幕内，保留原拖动、监控、跳转与右键功能。更新这三种原生窗口需要重启桌面进程。

### 8.4 桌面启动和稳定性

- 双击 start_desktop.vbs 默认显示主窗口。Windows 登录自启命令单独传入 --autostart。仅此入口尊重 min_to_tray，在创建 WebView 时确定初始可见性，取消延时隐藏。
- 桌面本机请求复用同一进程中 backend.app 的鉴权值。任务轮询不再周期性打开并解析配置。发生原生异常时，desktop-fault.log 记录故障线程堆栈。
- 快捷方式直接用 pythonw 启动安装目录的 main_desktop.py，工作目录为安装目录，图标使用 static/img/app.ico，AppUserModelID 为 VH.Workbench。重复启动时优先让在运行的实例自行唤回，启动期间互斥量存在且端口未就绪时不重复拉起后台。主窗及重建窗口创建时就指定原生图标。
- 剪辑完成检测只查询剪辑中项目名和部门，维持最近创建优先、每轮最多一条提醒及缺集/待稳定校验。
- 正式桌面版用随主进程退出的独立辅助进程等待系统退出码。仅当原实例因访问冲突（0xC0000005）退出且端口及单例锁均空闲时，尝试重启一次。恢复时跳过启动扫描，不自动重做质检、同步或回传，不再次派生辅助进程。主动退出、重启、系统结束会话解除保护。未保存的编辑或中断的任务不能保证恢复。
- 主窗关闭时隐藏到托盘。桌面日志记录 FormClosing 的原因、是否拦截、FormClosed 和窗口循环的异常。关闭请求与整个程序的退出分开处理。托盘退出、重启、/api/quit 由请求线程完成，Windows 结束会话以实际 FormClosed 为准。
- 主窗消息循环意外结束时保留原进程、后台服务、任务、单例锁和可见状态。清掉失效窗口引用后用原 WebView 配置重建窗口。若连续失败，重试间隔依次为 0.4、2、10、60 秒。托盘和热键可提前唤回。网页内未保存的临时内容和分秒帧上传不能保证跨窗口异常恢复。
- 浮窗在图标和列表间移动时保持展开。移出后等待 180 ms 再用 120 ms 收回，进入时 190 ms 滑入。进度刷新复用绑定与动画，切换形态时取消计时器。
- 桌面浮窗隐藏和显示只改可见性。`__tasks__` 的 `None` 表示重绘原任务，`[]` 表示确实空闲，保留图标和空闲提示。`task_status.desktop_tasks` 从当前任务、数据库和有效的集数快照构建结果，最多两个后台线程核对目录，失败后限速重试。悬浮明细和进度使用同一份结果，未读到进度显示正在核对。
- 看板状态按钮点击后创建一份 `.status-picker`，按制作、审核、交付三行排列。按方向键移动、Esc 关闭。完成归档和清除状态放在底部，状态保存仍走 `onStatusChange`，右键文件定位保持独立。

### 可视化分集与月度明细

- 默认左侧选人、右侧点集号。Shift 连选，跨人员转交直接生效，自动移除旧归属，整个操作可撤销。范围表和网格共享 fjRanges，只有原有同步操作会提交。
- 个人卡片按项目月份汇总工作台分集，另加同月自定义项目的有效补录集数（含固定提成项目）。不按初版交付状态过滤。总数含补录，custom_episodes 标出其中的补录集数。点开后普通项目显示真实集号，自定义项目逐条显示项目名、集数与可选明细，不推断集号或合并同名条目。个人卡片的显示变更不改提成、绩效及组长部数。
- 个人卡片 → 导出个人集数。只对本次名单默认排除当月当前状态为“剪辑中”的项目，允许恢复默认、全部计入或逐项调整。普通项目与自定义项目按类型和完整项目名区分，同名补录跨人员一起排除。预览和文件共用 `POST /api/commission/person_cards/export`，未传 excluded 才使用默认排除，空数组表示全部计入。文件生成前复核预览版本，状态或分集发生变化时提示重新核对。
- 按卡前、卡后分段，勾选组长时在预览、复制名单、PNG 和 Excel 中将组长单独置顶。组内按剩余集数降序排列，零集不列。复制名单每行“姓名-集数”。PNG 及 Excel 在本机桌面版独占保存至桌面，同名递增，网页直接下载。点击保存图片时默认同时复制图片本身，剪贴板被占用或浏览器拒绝访问时仍保留导出文件，另行提示复制失败。本次筛选不写回个人卡片、项目、补录、绩效或提成表。

### 项目作废

项目详情的作废操作通过 POST /api/project/<name>/void 将整条项目记录在事务内移入 voided_projects，保留历史和 NAS 文件。有效项目、绩效、分集及扫描排除作废项目。设置中通过 unignore 恢复原记录及分集，遇到同名冲突回滚。

### 质检进程隔离

- 每集在独立 Python 子进程执行视频检测，最多四集并行。桌面进程只调度、接收结果和生成报告，预览使用外部 FFmpeg。单集子进程异常退出、超时或返回无效结果记为 DECODE_ERROR，明确显示失败，下次续检重新处理。
- 质检汇总按当前引擎的实际运行状态去重，异常退出留下的历史记录不会计入活动任务。未完成的记录不算通过。

### 组长半部提成

- 在看板卡片常显的提成按钮、分集页「剪辑范围」、项目详情或「月度报告 → 提成 / 绩效 → 核对项目与半提成」中显式选择整剧、前 30 集、前 40 集或输入前 N 集。projects.leader_partial_episodes 的 0 表示整剧，1 至 999 表示选定上限，不能超出已知总集数，新旧项目默认整剧，不从总集数或已分配集数推断。可切回整剧。POST /api/project/<name>/leader_scope 校验旧值，变更记入操作日志。
- 月报和工作台「生成提成表」按项目月份、组长及组内实际分集确定项目。相同组长跨小组合并，按完整项目名去重，组长本人未剪辑也可获得组奖。未分集、已作废和手工补录项目不计部数。作废恢复后保留原标记。
- 实际部数与计奖折算部数分开。整剧按配置的组内每部提成，显式选择只剪前段的项目按一半。改范围不改已保存的个人计提集数、素材总集数、分集或磁盘文件。最终表在项目名列着色并用显示格式标注范围，保留原始名称，组长计算式分别列出两种单价，月度统计简报逐项目注明计奖方式。独立插件读取旧项目文件时没有工作台标记，沿用原计数。

### 分集范围与组奖联动

- 选择整剧或前 N 集后立即保存该项目的剪辑范围。整剧总集数保留在 fjTotal，网格、均分、补空缺、顺延、范围表校验和导出使用 fjEffectiveTotal，取整剧与所选上限中的较小值。正在质检或回传时拒绝变更范围。
- 缩小范围时把后段分配单独保留在当前草稿，扩大范围可恢复。撤销只作用于当前草稿，不撤销已保存的计奖规则。提交分集前若原分集包含后段任务，先列明移除范围并确认，取消不改原任务。提交带 expected_scope，半提成项目另带 previous_plan，追加 Excel 和写入工作台前核对。已知整剧集数不会被前段集数覆盖，分集与个人工作量一起写入。
- 从看板、下拉列表、历史记录或已完成项目进入分集，均使用项目当前保存的范围。切项目不继承上个项目的分集和暂存后段。
- 预览、复制、分集 Excel 和分集回写按每人首个集号的数值升序排列，同一人的多段也以起始集号排序。左侧人员和模板顺序保留，更新已有表格仅调整目标项目。

### 前段项目的输出、质检与回传

- 首页和剪辑完成提醒核对第 1 至 N 集已写完的成片，重复集号、无法识别和范围外集号都不能补缺。切回整剧后重新按原总集数核对。
- 质检扫描、预览、续检和报告使用当前范围。缺失或重复的集号会列入报告，范围不匹配的历史结果不作为当前结果。历史报告保留。
- 初版、所选文件、目录、多版本和监听回传只回传可识别且范围内的成片与字幕，保留原文件和其他附件。文件复制成功后仍核对集号，缺集或重复时不自动转审核或归档。部分版本回传不会将未选的交付目录一并归档。
- 交付预览、进度和前 N 集回传复核共同识别通用字幕目录名（如 `4.字幕文件` 和 `SRT`）。仅当同一层另一个通用目录有非零字节的 SRT 时，重复空目录不再算作一套必交字幕。保留原始目录和导航。仅有空目录、不同语种或两套均有内容时仍需核对。整剧自动质检将“无音乐有字幕”识别为视频版本。核验进程不会创建、移动或删除源目录来修正统计。
- 通用字幕目录与空的 `SRT` 同时存在时，即使两处都没交文件，也只核对一份字幕。旧版路径模板复制（含 Windows 备用复制）和整目录、所选版本回传只跳过同层的重复空占位，复制结束后再次检查。初版、修改与素材同步不应用此过滤。质检在实际运行时重新识别同级唯一的通用字幕目录，空目录保留缺件提示。

### 同步进度与校验

- 扫描目录、校验已有文件、系统复制、核验新文件及最终目录复核分别报告进度，已校验数量和阶段提示共用同步任务心跳。资源管理器复制完成时仍需核验内容。
- 内容核验分块读取源和目标，短暂读取错误最多尝试三次。对系统复制刚刚生成的文件，大小或内容不一致时再读一次。读失败、源文件变化、真实冲突分开记录。重试不删除或覆盖目标文件，最终复核发现目标文件变化时重新核验。


## 分秒帧与阶段导航

- [逐轮审核规则](docs/fm-review.md) 定义首页阶段、组长操作和数据边界。数据库保留原状态值。`WB.flow` 将待提交审核显示为待送审，将交付中显示为待回传。质检失败导致的修改中显示为质检待修复，不进入分秒帧审核循环。
- 审阅链接保存在 `data/fm_reviews.json`，上传地址保存在 `data/fenmiaozhen_links.json`。不复用旧派单表。批注数、文件完成数、人员分组均不参与绩效。同步分集只自动推进新分集项目，修改已有分集保留其余阶段。
- `/api/projects?board=1` 返回各分区和原平铺列表索引，首页不取审阅链接和批注原文。普通客户端仍使用 `/api/projects` 原结构。初版进度与提醒按已稳定的有效集号去重。`fm_monitor` 的本地检查不触发线上读取。
- `DRAMA_CODE_UPDATE=1` 在启动时还会将首页额外交付检测和缓存预热延后 90 秒，期间可以查看首页和手动操作。保护期过后由正常看板刷新触发。
- 设置按工作流与工作台分为九个分类，默认打开交付模板，分组保存。NAS、提示音、提成等按需加载。交付模板采用 `departments / folder_name / versions`，默认按部门关键词创建空目录，`delivery_template_prompt` 允许每次手动选择。兼容旧路径。桌面的两套标准模板由内置清单解析，读取配置时不写回，也不复制模板文件。
- 进入「待交付」先准备目录，失败保留原状态。保留历史交付根目录、复用同层字幕目录，仅补缺少的版本。成功后按项目 ID 在 `app_settings` 中记录本次启用清单，独立于个人设置接口。交付预览、进度、自动质检和回传归档按这份清单核对。旧项目无记录时沿用原规则。自定义视频版本默认不推断字幕要求，仍检查黑帧、时长和帧率。
