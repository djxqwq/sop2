# 投香精 SOP 步骤检测系统

基于 YOLO OBB、OpenCV 和 FastAPI 的工厂投香精 SOP 步骤检测与结果展示系统。

首次在服务器部署时，建议优先阅读 `docs/OPS_FIRST_DEPLOY.md`；该文档集中整理了系统依赖安装、MySQL 初始化、生产配置、启动命令和验收步骤。

当前主流程分为两类：

- **实时视频流检测**：`server.main` 启动 FastAPI Web 面板时，会注册当前配置中的流记录，并自动启动已启用的实时流后台检测 Worker。实时检测包含原 CLI 的核心逻辑：取帧、YOLO 推理、SOP 状态机、周期/步骤/异常落库、异常周期视频录制和实时画面输出。
- **离线/本地视频检测**：`core.flavor_sop_detect` 仍保留为 CLI 入口，适合本地视频文件调试、离线复跑和人工可视化验证。实时 RTSP 场景下不需要再额外启动这个脚本。

## 功能

- **SOP 步骤检测**：识别开盖、投料、洗桶、关盖、操作屏幕五步流程。
- **状态机判定**：检测顺序异常、重复动作、步骤遗漏、洗桶次数不足等问题。
- **作业人员门控**：使用 YOLO OBB 的 ByteTrack 跟踪 `person`，流程启动后锁定正在作业的人员；`hand` 只有归属到该人员时才会触发“操作屏幕”。
- **视频可视化**：配置 `headless: false` 时，OpenCV 窗口显示 OBB 检测框、当前流程进度、推理耗时和异常信息；headless 模式下跳过 GUI 渲染，仅输出日志。
- **结果落库**：每个流程周期写入 `cycles`，步骤明细写入 `cycle_steps`，状态轨迹写入 `cycle_state_events`。
- **Web 面板**：查看总览、实时检测画面、当前流程、摄像头/视频源记录、周期列表、异常明细和步骤时间线。实时画面使用 MJPEG 持续流输出，并允许少量播放延迟来换取更平滑的页面显示。
- **辅助工具**：支持视频抽帧和 ROI 标注。

## 项目结构

```text
cv-factory-sop-detection/
├── config.local.yaml            # 本地视频文件/视频链接测试配置
├── config.server.yaml           # 生产服务器视频流配置
├── docs/
│   └── OPS_FIRST_DEPLOY.md      # 首次部署手册（运维）
├── requirements.txt             # Python 依赖
├── scripts/
│   └── install_mysql.sh         # MySQL 安装和项目数据库初始化脚本
├── core/                        # 检测核心逻辑
│   ├── config.py                # AppConfig、YAML 加载、路径解析、配置校验
│   ├── models.py                # DetectionResult、CycleResult、FrameSignals 等数据类
│   ├── state_machine.py         # FlavorSopStateMachine 投香精 SOP 状态机
│   ├── scenarios/               # 检测场景注册与场景实现
│   ├── detection.py             # YOLO OBB 推理结果解析、检测线程
│   ├── operator_gate.py         # 作业人员锁定和屏幕操作门控
│   ├── video.py                 # 视频运行时信息和起始时间定位
│   ├── drawing.py               # OpenCV 标注和调试面板绘制
│   ├── log_writer.py            # 运行日志输出
│   ├── utils.py                 # 类别、步骤、几何和字体工具
│   └── flavor_sop_detect.py     # CLI 主入口，执行检测并落库
├── server/                      # FastAPI 服务和实时检测 Worker
│   ├── main.py                  # 应用入口、配置加载、数据库初始化、实时流启动
│   ├── database.py              # MySQL 表结构和 CRUD
│   ├── stream_manager.py        # 视频流生命周期管理
│   ├── stream_worker.py         # 后台实时检测 Worker
│   ├── stream_identity.py       # 稳定 stream_id 生成和兼容迁移
│   ├── routes/                  # API/WebSocket 路由
│   └── static/dist/             # Web 前端构建产物
├── tools/
│   ├── extract_frames.py        # 视频抽帧
│   └── calibrate_roi.py         # ROI 标注
└── test/
    ├── find_anomalous_videos.py # 批量筛查脚本，当前需修复导入后再作为主流程使用
```

## 快速开始

首次服务器部署、系统依赖安装、MySQL 初始化、生产配置、后台启动和验收步骤请见 `docs/OPS_FIRST_DEPLOY.md`。这里仅保留最常用的本地安装和运行方式。

```bash
cd cv-factory-sop-detection
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

本地调试如果需要 OpenCV GUI 窗口，可额外安装：

```bash
pip install opencv-python   # 仅本地调试用，与 headless 版本冲突，不能同时安装
```

常用配置文件：

- `config.local.yaml`：本地视频文件或视频链接测试
- `config.server.yaml`：生产服务器 RTSP 流接入

更多配置项说明和生产示例请见 `docs/OPS_FIRST_DEPLOY.md`。

## CLI 检测

CLI 面向离线/本地视频检测、调试和复跑。实时 RTSP 检测由 Web 后端的 `StreamWorker` 负责，启动 Web 服务后不需要再同时运行 CLI。

```bash
python -m core.flavor_sop_detect
```

从指定时间开始检测：

```bash
python -m core.flavor_sop_detect --start-time 01:20
```

运行时操作（仅 `headless: false` 时可用）：

| 按键 | 作用 |
|------|------|
| `Space` | 暂停/继续 |
| `R` | 重置当前状态机 |
| `Q` | 退出 |

输出：

- 日志文件：`flavor_sop_detect.logging.dir` 配置的目录，默认示例为 `logs/`。
- MySQL：`server.mysql` 配置连接参数。启动时会自动创建 `database` 指定的库和所需表。
- 表：`streams`、`cycles`、`cycle_steps`、`cycle_state_events`。
- `cycles.start_time` / `cycles.end_time` 记录真实发生时间，适配线上视频流；`cycles.start_offset_sec` / `cycles.end_offset_sec` 保留视频内偏移秒数，便于本地视频调试和回放定位。

## Web 面板

本地或前台启动：

```bash
python -m uvicorn server.main:app --host 0.0.0.0 --port 8002
```

生产环境后台启动:

```bash
nohup env SOP_CONFIG=config.server.yaml python -m uvicorn server.main:app --host 0.0.0.0 --port 8002 > server.log 2>&1 &
```

浏览器打开：

```text
http://localhost:8000/dashboard
```

如果启动命令使用了 `--port 8002`，则访问 `http://localhost:8002/dashboard`。

Web 后端启动后会初始化数据库、注册流记录，并自动启动已启用的实时流 Worker。

页面：

| 路径 | 说明 |
|------|------|
| `/` | 重定向到 `/dashboard` |
| `/dashboard` | 总览统计和流记录 |
| `/streams` | 摄像头/视频源列表 |
| `/streams/{stream_id}/live` | 实时检测画面和当前流程信息 |
| `/streams/{stream_id}` | 某个流的历史步骤明细 |
| `/cycles` | 周期列表，默认筛选 `fail` |
| `/cycles/{cycle_id}` | 周期详情、步骤明细和异常信息 |

REST API：

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/api/streams` | 流列表 |
| `GET` | `/api/scenarios` | 可用检测场景列表 |
| `GET` | `/api/runtime-config` | 当前运行配置摘要，包含 `input_type` 和 `input_source` |
| `GET` | `/api/streams/{stream_id}` | 流详情 |
| `GET` | `/api/streams/{stream_id}/frame` | 当前实时检测画面单帧，返回 JPEG，主要用于兼容或调试 |
| `GET` | `/api/streams/{stream_id}/frame-stream?fps=25&delay_ms=800` | 当前实时检测画面 MJPEG 持续流，支持 `fps` 1-30 和 `delay_ms` 0-3000 |
| `GET` | `/api/streams/{stream_id}/live-state` | 当前 Worker 内存态，包含 `current_cycle_id` |
| `POST` | `/api/streams/{stream_id}/start` | 启动指定流检测 |
| `POST` | `/api/streams/{stream_id}/stop` | 停止指定流检测 |
| `POST` | `/api/streams/{stream_id}/restart` | 重启指定流检测 |
| `GET` | `/api/cycles?stream_id=&status=&limit=&offset=` | 周期分页列表 |
| `GET` | `/api/cycles/{cycle_id}` | 周期详情、步骤和状态事件 |
| `GET` | `/api/cycles/{cycle_id}/steps` | 周期步骤列表 |
| `GET` | `/api/cycles/{cycle_id}/state-events` | 周期状态事件列表 |
| `GET` | `/api/cycles/{cycle_id}/video` | 异常周期视频播放 |
| `GET` | `/api/stats` | 聚合统计 |

WebSocket：

| 路径 | 说明 |
|------|------|
| `/ws/events` | 全局事件订阅 |
| `/ws/events/{stream_id}` | 按流过滤事件 |

实时检测 Worker 会向事件总线推送流启动、步骤完成、周期完成和错误事件；WebSocket 路由可按全局或指定流订阅这些事件。

## SOP 判定规则

标准流程：

1. **开盖**：检测 `lid_open` 连续达到 `open_lid_frames`。
2. **投料**：检测 `bucket_inclined` 连续达到 `feeding_frames`。
3. **洗桶**：先检测 `water_stream` 在 `wash.water_stream_window_sec` 秒内累计达到 `wash.water_stream_frames` 帧，再检测 `bucket_inclined` 连续达到 `wash.bucket_inclined_frames`；重复直到达到 `wash.required_count`。
4. **关盖**：检测 `lid_close` 连续达到 `close_lid_frames`。
5. **操作屏幕**：检测归属于当前作业人员的 `hand` 连续达到 `screen_op_frames`，并结束当前周期。非作业人员的 `hand` 不触发流程结束。作业人员离场再入会拿到新的 `track_id`，多人场景下按 `track_id` 匹配锁定人员；若画面中只有一个人，则直接认定为该作业人员的有效操作，避免因 `track_id` 变化导致流程无法结束。

作业人员锁定：

- 推理阶段使用现有 YOLO OBB 模型的 ByteTrack 跟踪 `person`，并把 `track_id` 写入检测结果。
- 流程开盖启动后，系统根据 `lid_open` 与人员框的空间关系锁定当前作业人员；如果当时没有可靠人员 ID，会在后续投料或关盖动作附近尝试补锁。
- 锁定后始终保持开盖时锁定的人员 `track_id`，不会因为画面里出现第二个人而切换，也不因作业人员离场再入而重新锁定（ByteTrack 不会复用 `track_id`，重新锁定无法保证锁到开盖时那个人）。
- `hand` 归属规则：画面中存在多人时，`hand` 必须与锁定作业人员的 `track_id` 一致且框相交才有效；画面中只有一个人时，`hand` 与该人框相交即认定为有效操作（不再要求 `track_id` 一致）。归属不明确时不触发 `screen_op`。

异常判定：

- 顺序异常：后续动作早于前置步骤出现。
- 重复动作：同一关键动作超过一次有效触发。
- 步骤遗漏：周期结束时仍有未完成步骤。
- 洗桶不足：洗桶次数小于 `wash.required_count`。
- 遮挡容错：当 `person` 覆盖 `lid_open`/`lid_close` 的 OBB 面积超过阈值时，会过滤该 lid 检测，降低人员遮挡导致的误判。

每个完成周期输出 `pass` 或 `fail`，失败周期会记录 `issues`。

## 工具

视频抽帧：

```bash
python tools/extract_frames.py --input /path/to/video.mp4 --output /path/to/output
python tools/extract_frames.py --dir /path/to/videos --output /path/to/output
```

ROI 标注（依赖 GUI，需安装 `opencv-python` 且配置 `headless: false`）：

```bash
python tools/calibrate_roi.py
python tools/calibrate_roi.py config.local.yaml /path/to/video.mp4
```

ROI 工具会在控制台输出框选区域坐标，当前主检测流程未读取 ROI 配置。

## 已知限制

- `test/find_anomalous_videos.py` 当前导入路径与核心模块不一致，作为批量筛查主流程使用前需要修复。
- Web 后端当前适合单进程部署。多进程 Uvicorn/Gunicorn 会让每个进程各自维护 Worker 和内存态，不建议直接用于实时检测。
- 实时检测页的“当前流程”来自 Worker 内存态；服务重启后当前流程状态会重置，历史记录仍保留在数据库中。
- CLI 仍可处理本地视频和 RTSP，但实时 RTSP 场景推荐只启动 Web 后端，避免同一视频流被 CLI 和 Web Worker 重复消费。
- `opencv-python-headless` 和 `opencv-python` 冲突，不能同时安装。生产部署用 headless 版本；本地 Mac 调试需要 GUI 时安装 `opencv-python`。
- `tools/calibrate_roi.py` 等开发工具依赖 GUI，只在安装 `opencv-python` 且配置 `headless: false` 时才可运行。

## MySQL 表迁移

表结构升级可直接重跑：

```bash
python scripts/migrate_mysql.py --config config.local.yaml
python scripts/migrate_mysql.py --config config.server.yaml
```

初始化数据库和首次部署流程请见 `docs/OPS_FIRST_DEPLOY.md`。
