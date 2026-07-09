"""视频源抽象与运行时信息。"""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

import cv2

from core.models import VideoRuntimeInfo
from core.config import AppConfig


class VideoSource(ABC):
    """视频源抽象基类，统一文件视频和 RTSP 流的接口。"""

    @abstractmethod
    def read(self):
        """返回 (ret, frame)，与 cv2.VideoCapture.read() 一致。"""
        ...

    @abstractmethod
    def release(self):
        ...

    @abstractmethod
    def is_alive(self) -> bool:
        """流是否仍然可用。"""
        ...

    def get_fps(self) -> float:
        return 0.0

    def get_width(self) -> int:
        return 0

    def get_height(self) -> int:
        return 0

    def get_total_frames(self) -> int:
        return 0


class FileVideoSource(VideoSource):
    """基于本地文件的视频源。"""

    def __init__(self, path: str):
        self.path = path
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise RuntimeError(f"无法打开视频: {path}")

    def read(self):
        return self.cap.read()

    def release(self):
        if self.cap is not None:
            self.cap.release()

    def is_alive(self) -> bool:
        return self.cap is not None and self.cap.isOpened()

    def get_fps(self) -> float:
        return self.cap.get(cv2.CAP_PROP_FPS)

    def get_width(self) -> int:
        return int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))

    def get_height(self) -> int:
        return int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    def get_total_frames(self) -> int:
        return int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT))

    def set_pos_frame(self, frame_idx: int) -> bool:
        return self.cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)

    def get_pos_frame(self) -> int:
        return int(self.cap.get(cv2.CAP_PROP_POS_FRAMES))


class RTSPVideoSource(VideoSource):
    """基于 RTSP 流的视频源，支持自动重连。"""

    def __init__(
        self,
        url: str,
        reconnect_delay: float = 5.0,
        max_reconnect_delay: float = 60.0,
    ):
        self.url = url
        self.reconnect_delay = reconnect_delay
        self.max_reconnect_delay = max_reconnect_delay
        self._current_delay = reconnect_delay
        self.cap: Optional[cv2.VideoCapture] = None
        self._connect()

    def _connect(self):
        if self.cap is not None:
            self.cap.release()
        self.cap = cv2.VideoCapture(self.url)
        if not self.cap.isOpened():
            raise RuntimeError(f"无法打开 RTSP 流: {self.url}")

    def read(self):
        if self.cap is None:
            return False, None

        ret, frame = self.cap.read()
        if not ret:
            return False, None
        return True, frame

    def reconnect(self) -> bool:
        """尝试重新连接，使用指数退避。"""
        self.release()
        time.sleep(self._current_delay)
        try:
            self._connect()
            self._current_delay = self.reconnect_delay
            return True
        except RuntimeError:
            self._current_delay = min(self._current_delay * 2, self.max_reconnect_delay)
            return False

    def release(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None

    def is_alive(self) -> bool:
        return self.cap is not None and self.cap.isOpened()

    def get_fps(self) -> float:
        if self.cap is None:
            return 0.0
        return self.cap.get(cv2.CAP_PROP_FPS)

    def get_width(self) -> int:
        if self.cap is None:
            return 0
        return int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))

    def get_height(self) -> int:
        if self.cap is None:
            return 0
        return int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    def get_total_frames(self) -> int:
        return 0

def create_video_source(config: AppConfig) -> VideoSource:
    t = config.input_type
    if t == "file":
        return FileVideoSource(config.video_path)
    if t == "rtsp":
        return RTSPVideoSource(config.video_path)
    raise ValueError(f"不支持的 input.type: {t}")

def build_video_runtime(fps: float, width: int, height: int, total_frames: int) -> VideoRuntimeInfo:
    if fps <= 0:
        raise RuntimeError("视频 FPS 无效，无法建立播放与时间轴信息")
    wait_ms = max(1, int(1000 / fps))
    return VideoRuntimeInfo(
        fps=fps,
        width=width,
        height=height,
        total_frames=total_frames,
        wait_ms=wait_ms,
    )


def seek_start_time(cap: cv2.VideoCapture, runtime: VideoRuntimeInfo, start_time_sec: float) -> int:
    start_frame = int(round(start_time_sec * runtime.fps))
    if start_frame <= 0:
        return 0
    if runtime.total_frames > 0 and start_frame >= runtime.total_frames:
        duration_sec = runtime.total_frames / runtime.fps
        raise ValueError(
            f"开始时间 {start_time_sec:.2f}s 超出视频时长 {duration_sec:.2f}s"
        )

    if not cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame):
        cap.set(cv2.CAP_PROP_POS_MSEC, start_time_sec * 1000)
    actual_frame = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
    return actual_frame if actual_frame > 0 else start_frame

def seek_start_time_source(source: VideoSource, runtime: VideoRuntimeInfo, start_time_sec: float) -> int:
    if not isinstance(source, FileVideoSource) or start_time_sec <= 0:
        return 0

    start_frame = int(round(start_time_sec * runtime.fps))
    if runtime.total_frames > 0 and start_frame >= runtime.total_frames:
        duration_sec = runtime.total_frames / runtime.fps
        raise ValueError(
            f"开始时间 {start_time_sec:.2f}s 超出视频时长 {duration_sec:.2f}s"
        )

    source.set_pos_frame(start_frame)
    return source.get_pos_frame()