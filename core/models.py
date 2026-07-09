"""核心数据类：检测结果、步骤状态、周期结果等。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Set

import numpy as np


@dataclass
class DetectionResult:
    cls_id: int
    cls_name: str
    conf: float
    points: np.ndarray
    track_id: Optional[int] = None


@dataclass
class StepRuntime:
    index: int
    code: str
    name: str
    done: bool = False
    hit_count: int = 0
    done_time_sec: Optional[float] = None


@dataclass
class StepRecord:
    step_code: str
    step_name: str
    wash_index: Optional[int] = None
    timestamp: float = 0.0
    anomaly: Optional[str] = None


@dataclass
class CycleResult:
    cycle_id: str
    start_time_sec: float
    end_time_sec: float
    passed: bool
    issues: List[str]
    wash_count: int
    step_records: List[StepRecord]


@dataclass
class VideoRuntimeInfo:
    fps: float
    width: int
    height: int
    total_frames: int
    wait_ms: int


@dataclass(frozen=True)
class FrameSignals:
    """当前帧可供状态机消费的归一化信号。"""

    present_steps: Set[str]
    has_water: bool
    observed: List[str]
    current_observed: Set[str]

    @property
    def has_inclined(self) -> bool:
        return "bucket_inclined" in self.present_steps

    def has_signal(self, signal_name: str) -> bool:
        if signal_name == "water_stream":
            return self.has_water
        return signal_name in self.present_steps

    @classmethod
    def from_detections(
        cls,
        detections: List[DetectionResult],
        conf_threshold: float,
    ) -> "FrameSignals":
        valid_names = {det.cls_name for det in detections if det.conf >= conf_threshold}
        present_steps: Set[str] = set()
        if "lid_open" in valid_names:
            present_steps.add("open_lid")
        if "bucket_inclined" in valid_names:
            present_steps.add("bucket_inclined")
        if "lid_close" in valid_names:
            present_steps.add("close_lid")
        if "hand" in valid_names:
            present_steps.add("screen_op")

        has_water = "water_stream" in valid_names
        observed = sorted(present_steps | ({"water_stream"} if has_water else set()))
        return cls(
            present_steps=present_steps,
            has_water=has_water,
            observed=observed,
            current_observed=set(observed),
        )
