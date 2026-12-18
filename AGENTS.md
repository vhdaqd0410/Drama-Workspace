# AGENTS.md — 交接说明（给 Codex / 后续开发者）

> 这份文件是**接手须知**。读完你能独立启动、修改、验证本项目。
> 更细的业务口径见 `CONTEXT.md`（单一事实来源，改统计口径时必须同步更新它）。

---

## 1. 这是什么

**视频工作台（Drama Workspace）** —— 一套短剧剪辑团队的生产管理桌面软件。

用户是短剧剪辑团队组长，管理约 12 人，主力流程：项目分集 → 剪辑 → 审核 → 修改 → 质检 → 交付回传。
软件解决四件事：

1. **项目看板** —— 几百上千个项目按部门/月份/状态分组，每张卡片可看集数进度、同步素材、回传成片。
2. **NAS 操作** —— 把组内 NAS 的素材同步到制作部 NAS；把成片回传到制作部；全程有进度。
3. **质检 / 交付** —— 成片质检、多版本交付、分秒帧上传。
4. **修改追踪** —— 标记哪几集要改，剪辑师通过内网页看自己的活并标记改完。

软件以**桌面应用**形态运行（pywebview 窗口 + 系统托盘），同时开放 `http://<内网IP>:8089` 供同网段访问。

---

## 2. 项目位置

```
C:\Users\Admin\Desktop\视频工作台\
```

Git 仓库：`https://github.com/vhdaqd0410/Drama-Workspace.git`（分支 `main`）

**注意**：这是用户的生产工具，正在日常使用中。改动前先确认工作台是否在运行（在运行也可以改代码，但要重启才生效）。

---

## 3. 怎么跑

```bat
cd /d C:\Users\Admin\Desktop\视频工作台
python main_desktop.py          :: 桌面版（推荐）
```

其他入口：

- `start.bat` —— 桌面版（带 pause，调试用）
- `start_browser.bat` —— 只起服务，浏览器访问
- `python main.py` —— 纯 Flask 服务

运行参数：

| 项 | 值 |
|---|---|
| 端口 | `8089`（写死在 `main_desktop.py` 的 `_SERVER_PORT`） |
| 配置文件 | `backend/config.yaml`（唯一配置源，含 `web.api_secret`） |
| 数据库 | `data/workbench.db`（SQLite，WAL 模式） |
| 日志 | `desktop.log`（轮转 3 份） |
| 单实例 | 命名互斥量 `DramaWorkspace.SingleInstance.Mutex` |

**重启方式**（改完代码必须重启）：

```powershell
Get-Process pythonw* -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 6
Start-Process -FilePath "C:\Users\Admin\AppData\Local\Programs\Python\Python310\pythonw.exe" `
  -ArgumentList "main_desktop.py" -WorkingDirectory "C:\Users\Admin\Desktop\视频工作台"
```

> 用 `pythonw.exe` 起是为了不弹控制台窗口。调试时用 `python main_desktop.py` 能看到输出。

---

## 4. 技术栈与目录

**后端**：Python 3.10 / Flask + waitress / SQLite
**前端**：原生 JavaScript SPA（无框架、无构建步骤），单页模板 + 多个 JS 文件
**桌面**：pywebview + pystray

```
视频工作台/
├── main_desktop.py          桌面入口：Flask 启动 + pywebview 窗口 + 托盘 + 悬浮浮窗
├── main.py                  纯服务入口
├── backend/
│   ├── app.py               Flask 应用组装、鉴权网关、路由注册（87KB，最大）
│   ├── sync.py              NAS 同步引擎（SyncMixin）
│   ├── deliver.py           回传/交付引擎（DeliverMixin，139KB，最复杂）
│   ├── scan.py              项目扫描
│   ├── db.py                数据库层（含 ALTER TABLE 迁移逻辑）
│   ├── episode_number.py    集号识别
│   ├── qa_engine.py         质检引擎
│   ├── features.py          统计/待办/时间轴等杂项路由
│   ├── enhanced_routes.py   项目详情/QA/团队/配置 增强路由
│   ├── revision_api.py      修改追踪数据层（revisions / revision_links 表）
│   ├── revision_routes.py   修改追踪 HTTP 接口 + 剪辑师内网页 /me
│   ├── task_registry.py     统一任务表（同步/回传/交付/质检共用）
│   └── config.yaml          运行配置
├── static/js/               31 个 JS 文件，按面板拆分
│   ├── core.js              首页看板/卡片渲染/全局函数（135KB，最核心）
│   ├── deliver-batch.js     卡片上的分集网格、批量回传
│   ├── deliver-events.js    成片详情弹窗
│   ├── revision.js          修改面板
│   └── ...
├── templates/index.html     单页模板（含全部面板的 HTML + 内联 CSS）
├── tests/                   56 个 pytest 文件，599 项
└── data/                    workbench.db、日志、用户数据
```

---

## 5. 硬规矩（踩过的坑，别重犯）

### 5.1 改前端 JS 必须更新版本号

`templates/index.html` 里每个 `<script>` 都带 `?v=xxxx`。

```html
<script src="/static/js/core.js?v=20261212noRefresh"></script>
```

**改完 JS 不改版本号 = 浏览器一直用缓存旧文件**，会白改。已因此浪费过多次排查时间。
改完告诉用户按 `Ctrl+Shift+R` 强刷。

### 5.2 前端文件没有独立 CSS

样式全在 `templates/index.html` 的 `<style>` 块里。不要在 `static/css/` 找（那是另一个无关插件目录）。

### 5.3 `_copy_dir(src, dst)` 是「把 src 的内容铺到 dst」

不是「把 src 这个文件夹复制到 dst 下」。传父目录会导致文件散落上一层（发生过，已修）。

### 5.4 鉴权网关

`backend/app.py` 的 `_auth_gate` 要求 `X-API-KEY` 头或 `?key=`（密钥在 `config.yaml` 的 `web.api_secret`）。

新接口默认受保护。**给外网/无凭据页面用的接口必须加进白名单**：

```python
_PUBLIC_ROUTES = {...}
_PUBLIC_PREFIXES = ("/static/", "/api/_self/", ...)
```

剪辑师的 `/me` 页面及其提交接口就是靠白名单放行的。

### 5.5 数据库迁移

`projects` 表的 `project_month`、`delivered_date` 等列是后来 `ALTER TABLE ADD COLUMN` 加的。
加新列必须写进 `db.py` 的迁移逻辑，不能只改建表语句（老库不会重建）。

### 5.6 统计口径只能有一个源

项目数、本月项目、剪辑师工作量这些指标的口径在 `CONTEXT.md` 第 3 节有明确定义。
**不要在前端另写一套统计**，统一走 `features.aggregate_editor_workload()` / `compute_overview_stats()`。

### 5.7 前端状态类 bug 常见成因

- **调用了不存在的函数** → 整块面板空白（先静态扫函数调用 vs 定义）
- **遮罩没清** → 全站按钮点不了（`detailModal` 的 `active` 类）
- **异步时序** → 数据还没到就渲染，需要「渲染后补刷」

### 5.8 不要碰用户数据

`data/` 下有真实生产数据。调试时不要删除或覆盖 `workbench.db`、`collect/` 之类。
写测试要用临时目录。

---

## 6. 测试

```powershell
cd C:\Users\Admin\Desktop\视频工作台
python -m pytest tests -q
```

**当前基线：599 项全过。** 改动后必须跑，不能带到 599 以下。

`tests/conftest.py` 提供：

- `base_config` —— 临时 config
- `tmp_db` —— 临时数据库
- `engine` —— 临时 SyncEngine
- **自动拦截外部程序启动**（防止测试真的去复制 NAS 文件）

写新测试优先用这些 fixture，别碰真实 NAS。

---

## 7. 当前进行中的工作

### 7.1 修改追踪模块（刚上线，还在迭代）

这是最近几轮的主要工作，用户仍在提需求调整。

**表结构**（`data/workbench.db`）：

```sql
revisions        id, project, episode, editor, issue, link, status,
                 note, created_at, submitted_at, verified_at,
                 rework_count, deadline
revision_links   project(PK), url, updated_at     -- 每个项目的修改链接
```

**状态机**（已简化为两态）：

```
open / rework  ──提交──▶  submitted / verified
   「待改」(红)              「已修改」(橙)
```

打回（rework）回 open，rework_count +1。

**三处入口**：

1. **「🔧 修改」面板** —— 项目卡片列表，点「📋 分集」展开 70 格方块，勾选后批量登记
2. **首页卡片** —— 状态行「📺 分集」展开面板；「▼ 展开明细」里每人那行后面用红括号标他要改的集号
3. **状态改「修改中」** —— 弹窗让你勾集 + 填修改链接

**剪辑师侧**：`http://<内网IP>:8089/me`，输入名字 + 团队口令（默认 `1234`，可在修改面板 🔑 按钮改，存 `data/revision_auth.json`）。

**短链解析**：填修改链接时自动跟随 302 解析（如 `https://mdl.ink/xxx` → `https://app.mediatrack.cn/reviews/...`），只信任 `mediatrack.cn` 域名。

### 7.2 已知待办

- 项目卡片角标 `🔧 N` 已做，但卡片渲染与异步拉取偶尔时序错位（`paintRevBadges` 已补一次，若仍不显示需再查）
- 「有未验收修改时禁止改状态为已完成」这个拦截**还没做**
- 待验证：状态改「修改中」的弹窗在真实项目上是否顺畅

---

## 8. 排查方法论（这个项目踩坑多，都靠这个）

用户对「凭感觉改」非常反感，明确要求过：

> 技术判断优先用代码、测试、日志、运行结果验证。可执行、可复现的证据优先于直觉。

按这个顺序查：

1. **先看日志** `desktop.log`，多数问题有迹可循（前端异常、后端报错、调用轨迹）
2. **再读代码确认假设**，不要凭印象
3. **写最小复现**——直接调接口或跑一段脚本，而不是猜
4. **改完必跑测试**
5. 改前端最后一步：**更新版本号 + 让用户强刷**

同一个 bug 反复改 2~3 次没解决，**主动告诉用户换方案**，不要硬试。这是用户明确要求的。

---

## 9. 与用户沟通的方式

- 用中文，直接给结论，不要客套
- 改了什么、为什么改、有没有副作用，说清楚
- 涉及真实 NAS 操作或删数据，**先问再做**
- 用户会截图反馈界面问题，按图改，别自行发挥扩大范围
