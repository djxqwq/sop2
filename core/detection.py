"""检测推理：SharedDetectionState、结果解析、检测工作线程。"""

from __future__ import annotations

import queue
import threading
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from core.config import AppConfig
from core.models import DetectionResult
from core.scenarios.base import DetectionSchema
from core.scenarios.registry import get_scenario
from core.utils import is_lid_covered_by_person


@dataclass
class QueuedDetectionFrame:
    frame: object
    source_t_sec: Optional[float] = None
    interval_controlled: bool = False


@dataclass(frozen=True)
class DetectionStateSnapshot:
    detections: List[DetectionResult]
    infer_ms: int
    sequence: int
    source_t_sec: Optional[float]


@dataclass
class SharedDetectionState:
    """线程安全的推理结果缓存。"""

    detections: List[DetectionResult] = field(default_factory=list)
    infer_ms: int = 0
    sequence: int = 0
    source_t_sec: Optional[float] = None
    lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def update(
        self,
        detections: List[DetectionResult],
        infer_ms: int,
        source_t_sec: Optional[float] = None,
    ):
        with self.lock:
            self.detections = detections
            self.infer_ms = infer_ms
            self.source_t_sec = source_t_sec
            self.sequence += 1

    def snapshot(self) -> Tuple[List[DetectionResult], int]:
        with self.lock:
            return list(self.detections), self.infer_ms

    def snapshot_with_meta(self) -> DetectionStateSnapshot:
        with self.lock:
            return DetectionStateSnapshot(
                detections=list(self.detections),
                infer_ms=self.infer_ms,
                sequence=self.sequence,
                source_t_sec=self.source_t_sec,
            )


def filter_person_covered_lids(
    detections: List[DetectionResult],
    conf_threshold: float,
    detection_schema: DetectionSchema,
) -> List[DetectionResult]:
    persons = [
        det
        for det in detections
        if det.cls_name == detection_schema.person_class_name and det.conf >= conf_threshold
    ]
    if not persons:
        return detections

    return [
        det
        for det in detections
        if det.cls_name not in detection_schema.lid_class_names
        or not is_lid_covered_by_person(
            det,
            persons,
            threshold=detection_schema.person_lid_overlap_threshold,
        )
    ]


def parse_detections(
    result,
    conf_threshold: float,
    detection_schema: Optional[DetectionSchema] = None,
) -> List[DetectionResult]:
    if detection_schema is None:
        detection_schema = get_scenario(None).detection_schema

    detections: List[DetectionResult] = []
    if result.obb is None or len(result.obb) == 0:
        return detections

    track_ids = getattr(result.obb, "id", None)
    if track_ids is None and getattr(result, "boxes", None) is not None:
        track_ids = getattr(result.boxes, "id", None)
    for i in range(len(result.obb)):
        cls_id = int(result.obb.cls[i])
        detections.append(
            DetectionResult(
                cls_id=cls_id,
                cls_name=detection_schema.class_names.get(cls_id, str(cls_id)),
                conf=float(result.obb.conf[i]),
                points=result.obb.xyxyxyxy[i].cpu().numpy().reshape(4, 2),
                track_id=_track_id_at(track_ids, i),
            )
        )
    return filter_person_covered_lids(detections, conf_threshold, detection_schema)


def _track_id_at(track_ids, index: int) -> Optional[int]:
    if track_ids is None:
        return None
    try:
        value = track_ids[index]
        if hasattr(value, "item"):
            value = value.item()
        return int(value)
    except (IndexError, TypeError, ValueError, RuntimeError):
        return None


def push_latest_frame(
    frame_queue: queue.Queue,
    frame,
    source_t_sec: Optional[float] = None,
    interval_controlled: bool = False,
):
    """队列长度为 1 时始终保留最新帧。"""
    item = QueuedDetectionFrame(frame.copy(), source_t_sec, interval_controlled)
    if not frame_queue.full():
        try:
            frame_queue.put_nowait(item)
        except queue.Full:
            return
        return

    try:
        frame_queue.get_nowait()
        frame_queue.put_nowait(item)
    except (queue.Empty, queue.Full):
        pass


def detect_worker(
    model,
    frame_queue: queue.Queue,
    shared_state: SharedDetectionState,
    stop_event: threading.Event,
    config: AppConfig,
    detection_schema: Optional[DetectionSchema] = None,
):
    if detection_schema is None:
        detection_schema = get_scenario(config.scenario_id).detection_schema

    last_detect_time = 0.0
    while not stop_event.is_set():
        try:
            item = frame_queue.get(timeout=0.01)
        except queue.Empty:
            continue

        if item is None:
            break
        if isinstance(item, QueuedDetectionFrame):
            frame = item.frame
            source_t_sec = item.source_t_sec
            interval_controlled = item.interval_controlled
        else:
            frame = item
            source_t_sec = None
            interval_controlled = False

        now = time.time()
        if not interval_controlled and now - last_detect_time < config.detect_interval_sec:
            continue
        last_detect_time = now

        t0 = time.time()
        results = model.track(
            frame,
            imgsz=config.infer_imgsz,
            persist=True,
            tracker="bytetrack.yaml",
            verbose=False,
        )
        infer_ms = int((time.time() - t0) * 1000)

        shared_state.update(
            parse_detections(results[0], config.conf_threshold, detection_schema),
            infer_ms,
            source_t_sec=source_t_sec,
        )
