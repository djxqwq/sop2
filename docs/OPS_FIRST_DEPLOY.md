# 首次部署手册

本文档面向首次在服务器部署 `cv-factory-sop-detection` 的运维人员，覆盖系统依赖、Python 环境、MySQL 初始化、生产配置、服务启动和基础验收。

## 适用范围

- 生产服务器首次部署
- 需要启用 Web 面板和实时 RTSP 检测
- 需要在页面播放异常视频

## 部署前准备

- Linux 服务器一台
- Python 3.10+
- 可用的 YOLO OBB 模型文件，例如 `best.pt`
- 可访问的 MySQL 8.x 或兼容服务
- 可访问的视频流地址，例如 `rtsp://...`

生产环境默认使用 `opencv-python-headless`，不要再额外安装 `opencv-python`，否则会和 headless 版本冲突。

## 一、安装系统依赖

### Rocky Linux 8

Rocky Linux 8 上，`ffmpeg` 常依赖 `SDL2`，同时需要先启用 `powertools` 和 `RPM Fusion`。推荐执行：

```bash
dnf install -y dnf-plugins-core epel-release
dnf config-manager --set-enabled powertools
dnf install -y https://download1.rpmfusion.org/free/el/rpmfusion-free-release-8.noarch.rpm
dnf clean all
dnf makecache
dnf install -y SDL2 ffmpeg
```

说明：

- `ffprobe` 通常随 `ffmpeg` 一起安装，不需要单独装。
- 项目运行只需要 `ffmpeg` / `ffprobe`，通常不需要安装 `ffmpeg-devel`。
- 如果仓库下载失败，优先检查仓库是否可达、是否需要把 `http` 改成 `https`，以及服务器是否具备外网访问能力。

验证：

```bash
which ffmpeg
which ffprobe
ffmpeg -version
ffprobe -version
```

### Rocky Linux 9

如果是 Rocky Linux 9，可按同样思路启用 `crb` 和 `RPM Fusion`：

```bash
dnf install -y dnf-plugins-core epel-release
dnf config-manager --set-enabled crb
dnf install -y https://download1.rpmfusion.org/free/el/rpmfusion-free-release-9.noarch.rpm
dnf clean all
dnf makecache
dnf install -y SDL2 ffmpeg
```

### 其他 Linux 发行版

只要最终能保证以下命令存在即可：

```bash
which ffmpeg
which ffprobe
```

这两个工具用于：

- RTSP 异常视频录制直拷模式
- 非 H.264 MP4 首次播放时转码为浏览器可播放格式

## 二、准备项目代码和 Python 环境

```bash
cd /path/to
git clone <your-repo-url> cv-factory-sop-detection
cd cv-factory-sop-detection
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

建议补充验证：

```bash
python --version
pip --version
python -c "import cv2, torch, fastapi, pymysql; print('python deps ok')"
```

## 三、初始化 MySQL

项目已自带 `scripts/install_mysql.sh`，可用于：

- 安装系统级 MySQL 服务
- 启动 MySQL
- 初始化数据库
- 创建应用账号

完整流程：

```bash
# 1. 安装 MySQL、建库、建应用账号
./scripts/install_mysql.sh

# 2. 把表结构迁移到最新版本
python scripts/migrate_mysql.py --config config.server.yaml
```

默认生成的数据库配置如下，可直接写入 `config.server.yaml`：

```yaml
server:
  mysql:
    host: "127.0.0.1"
    port: 3306
    user: "sop_app"
    password: "sop_detection"
    database: "sop_detection"
    charset: "utf8mb4"
    time_zone: "+08:00"
```

常用变体：

```bash
# 已有 MySQL，只做库和账号初始化
SKIP_INSTALL=1 ./scripts/install_mysql.sh

# root 账号有密码
MYSQL_ROOT_PASSWORD='你的root密码' ./scripts/install_mysql.sh

# 自定义应用库和账号
MYSQL_DATABASE=sop_detection \
MYSQL_APP_USER=sop_app \
MYSQL_APP_PASSWORD='your-password' \
./scripts/install_mysql.sh
```

## 四、配置生产环境

生产部署默认使用：

```bash
SOP_CONFIG=config.server.yaml
```

建议重点检查以下字段：

```yaml
headless: true

recording:
  enabled: true
  dir: "recordings/anomalies"
  mode: "frames"
  codec: "avc1"
  extension: ".mp4"
  only_fail: true

input:
  type: rtsp
  source: "rtsp://user:password@camera-host/stream"

model:
  path: "/path/to/best.pt"

scenario:
  id: "flavor_sop"

server:
  host: "0.0.0.0"
  port: 8002
  mysql:
    host: "127.0.0.1"
    port: 3306
    user: "sop_app"
    password: "sop_detection"
    database: "sop_detection"
    charset: "utf8mb4"
    time_zone: "+08:00"
```

配置说明：

- `headless: true` 适合服务器部署。
- `recording.codec` 推荐使用 `avc1`，便于浏览器直接播放异常视频。
- `recording.mode=frames` 会录制带检测框的视频。
- `recording.mode=rtsp_copy` 需要系统可执行 `ffmpeg`，保存的是摄像头原始码流，不带检测框。
- `model.path` 必须指向服务器上真实存在的模型文件。
- `input.type=rtsp` 时，Web 后端启动后会自动启动已启用的实时流 Worker。

如果使用多路流，继续在 `streams` 下配置：

```yaml
streams:
  - name: "G18 实时视频流"
    url: "rtsp://user:password@camera-host/stream"
    scenario_id: "flavor_sop"
    fps: 25
    width: 1920
    height: 1080
    enabled: true
```

## 五、启动服务

```bash
source .venv/bin/activate
SOP_CONFIG=config.server.yaml python -m uvicorn server.main:app --host 0.0.0.0 --port 8002
```

浏览器访问：

```text
http://<server-ip>:8002/dashboard
```

说明：

- Web 后端启动后会初始化数据库、注册流记录，并自动启动已启用的实时流检测 Worker。
- 实时检测页路径为 `/streams/{stream_id}/live`。
- 周期列表路径为 `/cycles`。
- 异常视频详情在 `/cycles/{cycle_id}`。

## 六、首次部署验收

### 1. 基础命令检查

```bash
which python
which ffmpeg
which ffprobe
```

### 2. 配置和模型检查

```bash
test -f config.server.yaml && echo "config ok"
test -f /path/to/best.pt && echo "model ok"
```

### 3. MySQL 连通性检查

```bash
mysql -h 127.0.0.1 -P 3306 -u sop_app -p
```

进入后可执行：

```sql
USE sop_detection;
SHOW TABLES;
```

### 4. API 可用性检查

服务启动后执行：

```bash
curl http://127.0.0.1:8002/api/stats
curl http://127.0.0.1:8002/api/streams
```

### 5. 异常视频播放检查

确认页面可正常打开某条异常记录的视频。

如果出现“黑屏但无报错”，优先检查：

- 是否安装了 `ffmpeg` 和 `ffprobe`
- `recording.codec` 是否仍为 `mp4v`
- 异常视频目录下是否生成了对应的 `.browser.mp4` 缓存文件

## 七、常见问题

### 1. 离线/异常视频黑屏

常见原因：

- 服务器未安装 `ffmpeg` / `ffprobe`
- 录制编码为 `mp4v`，浏览器不兼容
- 服务器无法在首次播放时完成 H.264 转码

建议优先保证：

- 系统已安装 `ffmpeg` 和 `ffprobe`
- `config.server.yaml` 中使用 `recording.codec: "avc1"`

### 2. `ffmpeg` 安装时报缺少 `SDL2`

这是 Rocky Linux 8/9 常见仓库依赖问题，优先确认：

- 已启用 `powertools`（Rocky 8）或 `crb`（Rocky 9）
- 已安装 `epel-release`
- 已安装 `rpmfusion-free-release`

### 3. 页面打不开异常视频

可直接在服务器上验证：

```bash
curl -I http://127.0.0.1:8002/api/cycles/<cycle_id>/video
```

如果返回 `503`，通常是转码依赖缺失或转码失败。

## 八、运维建议

- 生产环境建议单进程运行，不建议直接使用多进程 `gunicorn`/`uvicorn workers` 承载实时检测。
- 异常视频默认存放在 `recording.dir/<stream_id>/<YYYYMMDD>/`，应提前规划磁盘容量和清理策略。
- 服务重启后，实时检测页的“当前流程”内存态会重置，但历史数据仍保留在数据库中。
