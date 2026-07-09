"""FastAPI 应用入口。"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import cv2
import yaml
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from core.config import DEFAULT_SCENARIO_ID, get_default_config_path, load_app_config
from server.database import DEFAULT_MYSQL_CONFIG, Database
from server.stream_identity import make_stream_id
from server.stream_manager import StreamManager

db: Database = None  # type: ignore[assignment]
event_bus: "EventBus" = None  # type: ignore[assignment]
project_root = Path(__file__).resolve().parents[1]
LIVE_STREAM_SCHEMES = {"rtsp", "rtmp", "rtmps", "http", "https"}


def resolve_runtime_config_path() -> Path:
    config_path = get_default_config_path()
    if not config_path.is_absolute():
        config_path = project_root / config_path
    return config_path.resolve()


def load_mysql_config(server_cfg: Dict[str, Any]) -> Dict[str, Any]:
    mysql_cfg = server_cfg.get("mysql", {})
    if not isinstance(mysql_cfg, dict):
        mysql_cfg = {}

    database_config = dict(DEFAULT_MYSQL_CONFIG)
    database_config.update({key: mysql_cfg[key] for key in database_config if key in mysql_cfg})
    return database_config


def resolve_config_path(value: Any, config_dir: Path) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if urlparse(text).scheme:
        return text
    path = Path(text).expanduser()
    if path.is_absolute():
        return str(path)
    return str((config_dir / path).resolve())


def load_recording_config(raw: Dict[str, Any], config_dir: Path) -> Dict[str, Any]:
    recording_cfg = raw.get("recording", {})
    if not isinstance(recording_cfg, dict):
        recording_cfg = {}

    recording_dir = resolve_config_path(recording_cfg.get("dir", "recordings/anomalies"), config_dir)
    return {"dir": recording_dir}


def is_live_stream_url(url: str) -> bool:
    return urlparse(url).scheme.lower() in LIVE_STREAM_SCHEMES


def default_input_stream_name(url: str) -> str:
    return "实时视频流" if is_live_stream_url(url) else (Path(url).stem or "输入视频源")


def _positive_float(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _positive_int(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def configured_stream_metadata(stream: Dict[str, Any]) -> Tuple[Optional[float], Optional[int], Optional[int]]:
    return (
        _positive_float(stream.get("fps")),
        _positive_int(stream.get("width")),
        _positive_int(stream.get("height")),
    )


def probe_stream_metadata(url: str) -> Tuple[Optional[float], Optional[int], Optional[int]]:
    cap = cv2.VideoCapture(url)
    try:
        if not cap.isOpened():
            return None, None, None
        fps = _positive_float(cap.get(cv2.CAP_PROP_FPS))
        width = _positive_int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = _positive_int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        return fps, width, height
    finally:
        cap.release()


def resolve_stream_metadata(stream: Dict[str, Any]) -> Tuple[Optional[float], Optional[int], Optional[int]]:
    fps, width, height = configured_stream_metadata(stream)
    if fps and width and height:
        return fps, width, height

    url = str(stream.get("url") or "").strip()
    if not is_live_stream_url(url):
        return fps, width, height

    return fps, width, height


def load_server_config():
    config_path = resolve_runtime_config_path()
    with config_path.open("r", encoding="utf-8") as fp:
        data = yaml.safe_load(fp) or {}
    config_dir = config_path.parent

    server_cfg = data.get("server", {})
    input_cfg = data.get("input", {})
    input_type = "file"
    input_source = ""
    if isinstance(input_cfg, dict):
        input_type = str(input_cfg.get("type") or "file").strip().lower() or "file"
        input_source = resolve_config_path(input_cfg.get("source", ""), config_dir)

    streams = []
    stream_urls = set()
    scenario_cfg = data.get("scenario", {})
    if not isinstance(scenario_cfg, dict):
        scenario_cfg = {}
    default_scenario_id = str(
        scenario_cfg.get("id") or data.get("default_scenario") or DEFAULT_SCENARIO_ID
    ).strip() or DEFAULT_SCENARIO_ID
    for stream in data.get("streams", []):
        stream_def = dict(stream)
        stream_def["scenario_id"] = str(stream_def.get("scenario_id") or default_scenario_id).strip() or default_scenario_id
        raw_id = str(stream_def.get("id") or "").strip()
        stream_def["id"] = make_stream_id(stream_def)
        if raw_id and raw_id != stream_def["id"]:
            stream_def["_legacy_id"] = raw_id
        streams.append(stream_def)
        stream_url = str(stream_def.get("url") or "").strip()
        stream_urls.add(stream_url)
        stream_urls.add(resolve_config_path(stream_url, config_dir))

    if isinstance(input_cfg, dict):
        if input_source and input_source not in stream_urls:
            input_stream = {
                "name": default_input_stream_name(input_source),
                "url": input_source,
                "process_name": "",
                "algorithm_model": "",
                "location": "",
                "scenario_id": default_scenario_id,
                "enabled": True,
            }
            input_stream["id"] = make_stream_id(input_stream)
            streams.append(input_stream)

    return {
        "host": server_cfg.get("host", "0.0.0.0"),
        "port": int(server_cfg.get("port", 8000)),
        "mysql": load_mysql_config(server_cfg),
        "recording": load_recording_config(data, config_dir),
        "input_type": input_type,
        "input_source": input_source,
    }, streams


class EventBus:
    """线程 -> 异步世界的事件桥接。"""

    def __init__(self, maxsize: int = 1024):
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)

    def push(self, event: dict):
        """从任意线程推入事件。"""
        def enqueue():
            try:
                self._queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

        self._loop.call_soon_threadsafe(enqueue)

    async def subscribe(self, stream_id: str | None = None):
        """异步生成器，按 stream_id 过滤事件。"""
        while True:
            event = await self._queue.get()
            if stream_id is None or event.get("stream_id") == stream_id:
                yield event


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db, event_bus
    server_config, streams_config = load_server_config()
    app_config = None
    stream_manager_error = None
    try:
        app_config = load_app_config(resolve_runtime_config_path())
    except Exception as exc:
        stream_manager_error = str(exc)
    db = Database(server_config["mysql"])
    db.init()
    event_bus = EventBus()
    app.state.db = db
    app.state.event_bus = event_bus
    app.state.stream_manager = None
    app.state.stream_manager_error = stream_manager_error

    for stream in streams_config:
        legacy_id = stream.get("_legacy_id")
        if legacy_id:
            db.migrate_stream_id(legacy_id, stream["id"])
        else:
            # 以 url 作为摄像头的唯一性判定：若数据库已存在同 url 的摄像头，
            # 复用其记录，绝不创建新的 stream 行
            existing_stream = db.get_stream_by_url(stream["url"])
            if existing_stream and existing_stream["id"] != stream["id"]:
                stream["id"] = existing_stream["id"]
        fps, width, height = resolve_stream_metadata(stream)
        # 启动时仅创建缺失的 stream 记录，绝不覆盖数据库已维护的业务字段
        # （process_name/algorithm_model/location 由页面 PATCH 端点管理）
        db.create_stream_if_not_exists(
            stream_id=stream["id"],
            name=stream["name"],
            url=stream["url"],
            scenario_id=stream.get("scenario_id", DEFAULT_SCENARIO_ID),
            enabled=stream.get("enabled", True),
            fps=fps,
            width=width,
            height=height,
        )

    app.state.server_config = server_config
    app.state.input_type = server_config["input_type"]
    app.state.input_source = server_config["input_source"]
    app.state.streams_config = streams_config
    app.state.config_path = str(resolve_runtime_config_path())
    app.state.recording_root = server_config["recording"]["dir"]
    stream_manager = None
    if app_config is not None:
        stream_manager = StreamManager(
            model_path=app_config.model_path,
            config=app_config,
            db=db,
            event_bus=event_bus,
        )
        app.state.stream_manager = stream_manager
        stream_manager.start_all_enabled(live_only=True)
    else:
        for stream in streams_config:
            if is_live_stream_url(stream["url"]):
                db.update_stream_status(stream["id"], "error", last_error=stream_manager_error)

    yield

    if stream_manager is not None:
        stream_manager.stop_all()
    db.close()


def create_app() -> FastAPI:
    app = FastAPI(title="SOP Detection System", lifespan=lifespan)

    # 注册 API 路由（必须在 SPA fallback 之前）
    from server.routes.api_streams import router as api_streams_router
    from server.routes.api_cycles import router as api_cycles_router
    from server.routes.api_videos import router as api_videos_router
    from server.routes.ws import router as ws_router

    app.include_router(api_streams_router)
    app.include_router(api_cycles_router)
    app.include_router(api_videos_router)
    app.include_router(ws_router)

    # SPA 静态资源与 fallback
    dist_dir = Path(__file__).parent / "static" / "dist"
    if dist_dir.exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        async def serve_spa(full_path: str):
            """SPA fallback: serve index.html for all non-API routes."""
            file_path = dist_dir / full_path
            if full_path and file_path.exists() and file_path.is_file():
                return FileResponse(str(file_path))
            return FileResponse(str(dist_dir / "index.html"))
    else:
        static_dir = Path(__file__).parent / "static"
        static_dir.mkdir(parents=True, exist_ok=True)
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    return app


app = create_app()
