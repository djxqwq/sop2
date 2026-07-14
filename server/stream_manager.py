"""多路视频流生命周期管理。"""

from __future__ import annotations

from dataclasses import replace
from typing import Dict, List, Optional
from urllib.parse import urlparse

from core.config import AppConfig, DEFAULT_SCENARIO_ID, model_path_for_scenario
from core.scenarios.registry import get_scenario
from core.video import FileVideoSource, RTSPVideoSource, VideoSource

from server.stream_worker import StreamWorker


class StreamManager:
    """管理所有视频流的检测 Worker。"""

    def __init__(
        self,
        model_path: str,
        config: AppConfig,
        db,
        event_bus,
    ):
        self.model_path = model_path
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self._workers: Dict[str, StreamWorker] = {}

    def _create_source(self, stream_def: dict) -> VideoSource:
        url = stream_def["url"]
        if url.startswith("rtsp://"):
            return RTSPVideoSource(url)
        return FileVideoSource(url)

    def _is_live_stream(self, stream_def: dict) -> bool:
        return urlparse(str(stream_def.get("url") or "")).scheme.lower() in {"rtsp", "rtmp", "rtmps", "http", "https"}

    def _create_config(self, stream_def: dict) -> AppConfig:
        url = stream_def["url"]
        scenario_id = str(stream_def.get("scenario_id") or self.config.scenario_id or DEFAULT_SCENARIO_ID)
        return replace(
            self.config,
            video_path=url,
            input_type="rtsp" if url.startswith("rtsp://") else "file",
            stream_id=stream_def["id"],
            stream_name=stream_def["name"],
            scenario_id=scenario_id,
            model_path=model_path_for_scenario(self.config, scenario_id),
        )

    def start_stream(self, stream_id: str):
        """启动单个流的检测线程。"""
        stream_def = self.db.get_stream(stream_id)
        if stream_def is None:
            raise ValueError(f"Stream not found: {stream_id}")

        if not stream_def["enabled"]:
            raise ValueError(f"Stream is disabled: {stream_id}")

        # 如果已有 worker 且正在运行，直接返回
        # 但如果状态是 completed（视频播放完成），需要重新启动
        if stream_id in self._workers:
            worker = self._workers[stream_id]
            if worker.is_running() and stream_def.get("status") != "completed":
                return
            # 清理旧的 worker
            worker.stop()
            del self._workers[stream_id]

        stream_config = self._create_config(stream_def)
        get_scenario(stream_config.scenario_id)
        source = self._create_source(stream_def)
        worker = StreamWorker(
            stream_id=stream_id,
            stream_name=stream_def["name"],
            video_source=source,
            model_path=stream_config.model_path,
            config=stream_config,
            db=self.db,
            event_bus=self.event_bus,
            fps=stream_def.get("fps"),
            width=stream_def.get("width"),
            height=stream_def.get("height"),
        )
        self._workers[stream_id] = worker
        worker.start()

    def stop_stream(self, stream_id: str):
        worker = self._workers.get(stream_id)
        if worker is not None:
            worker.stop()
            del self._workers[stream_id]

    def restart_stream(self, stream_id: str):
        self.stop_stream(stream_id)
        self.start_stream(stream_id)

    def start_all_enabled(self, live_only: bool = False):
        streams = self.db.get_enabled_streams()
        for stream in streams:
            if live_only and not self._is_live_stream(stream):
                continue
            try:
                self.start_stream(stream["id"])
            except Exception as exc:
                self.db.update_stream_status(stream["id"], "error", last_error=str(exc))

    def stop_all(self):
        for stream_id in list(self._workers.keys()):
            self.stop_stream(stream_id)

    def get_running_streams(self) -> List[str]:
        return [
            sid
            for sid, worker in self._workers.items()
            if worker.is_running()
        ]

    def is_running(self, stream_id: str) -> bool:
        worker = self._workers.get(stream_id)
        return worker is not None and worker.is_running()

    def get_latest_frame(self, stream_id: str) -> Optional[bytes]:
        worker = self._workers.get(stream_id)
        if worker is None:
            return None
        return worker.get_latest_frame()

    def get_current_cycle_id(self, stream_id: str) -> Optional[str]:
        worker = self._workers.get(stream_id)
        if worker is None:
            return None
        return worker.get_current_cycle_id()

    def pause_stream(self, stream_id: str) -> bool:
        worker = self._workers.get(stream_id)
        if worker is None or not worker.is_running():
            return False
        worker.pause()
        return True

    def resume_stream(self, stream_id: str) -> bool:
        worker = self._workers.get(stream_id)
        if worker is None or not worker.is_running():
            return False
        worker.resume()
        return True

    def seek_stream(self, stream_id: str, seconds: float) -> bool:
        worker = self._workers.get(stream_id)
        if worker is None or not worker.is_running():
            return False
        worker.seek_to(seconds)
        return True

    def get_stream_progress(self, stream_id: str) -> Optional[dict]:
        worker = self._workers.get(stream_id)
        if worker is None:
            return None
        return worker.get_progress()

    def reset_stream_detection(self, stream_id: str) -> bool:
        worker = self._workers.get(stream_id)
        if worker is None or not worker.is_running():
            return False
        worker.reset_detection()
        return True
