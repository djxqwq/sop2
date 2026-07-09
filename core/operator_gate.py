"""作业人员锁定与屏幕操作门控。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional

import numpy as np

from core.models import DetectionResult


ACTION_CLASS_PRIORITY = ("lid_open", "bucket_inclined", "lid_close")


@dataclass
class OperatorGate:
    """锁定正在作业的人员，只允许该人员触发屏幕操作。"""

    conf_threshold: float
    lost_grace_frames: int = 15
    multi_person_enter_frames: int = 8
    single_person_exit_frames: int = 12
    ambiguous_distance_ratio: float = 0.12
    lock_search_window_sec: float = 10.0
    active_operator_id: Optional[int] = None
    missing_frames: int = 0
    multi_person_mode: bool = False
    multi_person_hits: int = 0
    single_person_hits: int = 0
    lock_search_deadline_sec: Optional[float] = None
    _reported_screen_block: bool = False
    _reported_raw_hand_present: bool = False

    def reset(self):
        self.active_operator_id = None
        self.missing_frames = 0
        self.multi_person_mode = False
        self.multi_person_hits = 0
        self.single_person_hits = 0
        self.lock_search_deadline_sec = None
        self._reported_screen_block = False
        self._reported_raw_hand_present = False

    def process(
        self,
        detections: List[DetectionResult],
        t_sec: float,
        event_writer: Callable[[str], None],
        allow_lock: bool = True,
    ) -> List[DetectionResult]:
        raw_hands = [
            det
            for det in detections
            if det.cls_name == "hand" and det.conf >= self.conf_threshold
        ]
        self._update_raw_hand_state(bool(raw_hands), event_writer, allow_lock)
        persons = self._tracked_persons(detections)
        all_persons = self._persons(detections)
        self._update_active_person_presence(persons, t_sec, event_writer)
        if self.active_operator_id is None:
            self._update_person_mode(len(all_persons), event_writer)
        else:
            self._reset_person_mode_hits()

        if allow_lock:
            self.try_lock_from_actions(detections, t_sec, event_writer)
            if self.active_operator_id is not None:
                self._reset_person_mode_hits()

        filtered: List[DetectionResult] = []
        blocked_hand = False
        for det in detections:
            if det.cls_name != "hand" or det.conf < self.conf_threshold:
                filtered.append(det)
                continue

            if self._is_hand_from_active_operator(det, persons, all_persons):
                filtered.append(det)
                self._reported_screen_block = False
                continue

            blocked_hand = True

        if blocked_hand and not self._reported_screen_block:
            self._reported_screen_block = True
            if self.active_operator_id is None:
                event_writer("屏幕操作忽略: 尚未锁定作业人员")
            else:
                event_writer(f"屏幕操作忽略: 非作业人员触发，当前作业人员 #{self.active_operator_id}")

        return filtered

    def _update_raw_hand_state(
        self,
        raw_hand_present: bool,
        event_writer: Callable[[str], None],
        allow_lock: bool,
    ):
        # 仅在有效流程期间记录原始 hand 信号，避免空闲时段刷大量无关事件。
        should_track = allow_lock or self._reported_raw_hand_present
        if not should_track:
            return
        if raw_hand_present and not self._reported_raw_hand_present:
            self._reported_raw_hand_present = True
            event_writer("原始信号出现: hand")
            return
        if not raw_hand_present and self._reported_raw_hand_present:
            self._reported_raw_hand_present = False
            event_writer("原始信号消失: hand")

    def try_lock_from_actions(
        self,
        detections: List[DetectionResult],
        t_sec: float,
        event_writer: Callable[[str], None],
    ):
        if self.active_operator_id is not None:
            return

        if (
            self.lock_search_deadline_sec is None
            and any(det.cls_name == "lid_open" and det.conf >= self.conf_threshold for det in detections)
        ):
            self.lock_search_deadline_sec = t_sec + self.lock_search_window_sec
            event_writer(f"作业人员锁定窗口开启: 开盖后 {self.lock_search_window_sec:g}s 内")

        if self.lock_search_deadline_sec is None or t_sec > self.lock_search_deadline_sec:
            return

        persons = self._tracked_persons(detections)
        self._try_lock_from_actions(detections, persons, t_sec, event_writer)

    def _tracked_persons(self, detections: List[DetectionResult]) -> List[DetectionResult]:
        return [
            det
            for det in detections
            if det.cls_name == "person"
            and det.conf >= self.conf_threshold
            and det.track_id is not None
        ]

    def _persons(self, detections: List[DetectionResult]) -> List[DetectionResult]:
        return [
            det
            for det in detections
            if det.cls_name == "person"
            and det.conf >= self.conf_threshold
        ]

    def _update_person_mode(
        self,
        person_count: int,
        event_writer: Callable[[str], None],
    ):
        if person_count >= 2:
            self.multi_person_hits += 1
            self.single_person_hits = 0
        else:
            self.single_person_hits += 1
            self.multi_person_hits = 0

        if not self.multi_person_mode and self.multi_person_hits >= self.multi_person_enter_frames:
            self.multi_person_mode = True
            self._reported_screen_block = False
            event_writer("人员模式切换: 稳定多人")
            return

        if self.multi_person_mode and self.single_person_hits >= self.single_person_exit_frames:
            self.multi_person_mode = False
            self._reported_screen_block = False
            event_writer("人员模式切换: 稳定单人")

    def _reset_person_mode_hits(self):
        self.multi_person_hits = 0
        self.single_person_hits = 0

    def _update_active_person_presence(
        self,
        persons: List[DetectionResult],
        t_sec: float,
        event_writer: Callable[[str], None],
    ):
        if self.active_operator_id is None:
            self.missing_frames = 0
            return

        if any(person.track_id == self.active_operator_id for person in persons):
            self.missing_frames = 0
            return

        self.missing_frames += 1
        return

    def _try_lock_from_actions(
        self,
        detections: List[DetectionResult],
        persons: List[DetectionResult],
        t_sec: float,
        event_writer: Callable[[str], None],
    ):
        if not persons:
            return

        for cls_name in ACTION_CLASS_PRIORITY:
            action_detections = [
                det for det in detections
                if det.cls_name == cls_name and det.conf >= self.conf_threshold
            ]
            if not action_detections:
                continue

            candidate_id = self._best_person_for_actions(action_detections, persons)
            if candidate_id is None:
                continue

            self.active_operator_id = candidate_id
            self.missing_frames = 0
            self.lock_search_deadline_sec = None
            event_writer(f"作业人员锁定: #{candidate_id} ({cls_name})")
            return

    def _best_person_for_actions(
        self,
        actions: List[DetectionResult],
        persons: List[DetectionResult],
    ) -> Optional[int]:
        candidates: List[tuple[float, int]] = []
        for action in actions:
            action_center = _bbox_center(action)
            action_scale = max(1.0, _bbox_diagonal(action))
            for person in persons:
                distance = float(np.linalg.norm(action_center - _bbox_center(person)))
                normalized_distance = distance / action_scale
                candidates.append((normalized_distance, int(person.track_id)))

        if not candidates:
            return None

        candidates.sort(key=lambda item: item[0])
        best_distance, best_id = candidates[0]
        if len(candidates) > 1:
            second_distance, _ = candidates[1]
            if second_distance - best_distance < self.ambiguous_distance_ratio:
                return None
        return best_id

    def _is_hand_from_active_operator(
        self,
        hand: DetectionResult,
        persons: List[DetectionResult],
        all_persons: List[DetectionResult],
    ) -> bool:
        if self.active_operator_id is None:
            return False

        # 单人场景：作业人员离场再入会拿到新的 track_id，与锁定 id 不一致会导致
        # 操作屏幕被误判为非作业人员而忽略，流程无法结束。此时画面中只有一个人，
        # 直接认定为该作业人员的有效操作，仅保留 hand 与人框的空间相交校验。
        if len(all_persons) == 1:
            return _axis_aligned_bboxes_intersect(hand, all_persons[0])

        # 多人场景：hand 必须归属到锁定的作业人员（track_id 一致且框相交）。
        return any(
            person.track_id == self.active_operator_id
            and _axis_aligned_bboxes_intersect(hand, person)
            for person in persons
        )

def _bbox_center(det: DetectionResult) -> np.ndarray:
    return np.array(
        [
            float((det.points[:, 0].min() + det.points[:, 0].max()) / 2.0),
            float((det.points[:, 1].min() + det.points[:, 1].max()) / 2.0),
        ],
        dtype=np.float32,
    )


def _bbox_diagonal(det: DetectionResult) -> float:
    width = float(det.points[:, 0].max() - det.points[:, 0].min())
    height = float(det.points[:, 1].max() - det.points[:, 1].min())
    return float(np.hypot(width, height))


def _axis_aligned_bboxes_intersect(first: DetectionResult, second: DetectionResult) -> bool:
    first_min_x = float(first.points[:, 0].min())
    first_max_x = float(first.points[:, 0].max())
    first_min_y = float(first.points[:, 1].min())
    first_max_y = float(first.points[:, 1].max())
    second_min_x = float(second.points[:, 0].min())
    second_max_x = float(second.points[:, 0].max())
    second_min_y = float(second.points[:, 1].min())
    second_max_y = float(second.points[:, 1].max())
    return (
        first_min_x <= second_max_x
        and first_max_x >= second_min_x
        and first_min_y <= second_max_y
        and first_max_y >= second_min_y
    )
