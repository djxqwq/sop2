"""SOP 步骤状态机：WashTracker + FlavorSopStateMachine。"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Set, Tuple

from core.config import AppConfig
from core.models import CycleResult, DetectionResult, FrameSignals, StepRecord, StepRuntime
from core.operator_gate import OperatorGate
from core.utils import (
    ACTION_LABELS,
    ACTION_SIGNAL_NAMES,
    FLOW_END_CODE,
    FLOW_START_CODE,
    STEP_LABELS,
    STEP_ORDER,
    STEPS,
)


@dataclass
class WashTracker:
    """洗桶动作序列：时间窗口内累计水流 -> 连续倾倒。"""

    water_stream_frames: int
    water_stream_window_sec: float
    bucket_inclined_frames: int
    water_hit: int = 0
    pour_hit: int = 0
    awaiting_pour: bool = False
    count: int = 0
    water_hit_times: List[float] = field(default_factory=list)

    def reset(self):
        self.water_hit = 0
        self.pour_hit = 0
        self.awaiting_pour = False
        self.count = 0
        self.water_hit_times.clear()

    def update(
        self,
        has_water: bool,
        has_inclined: bool,
        t_sec: float,
        event_writer: Callable[[str], None],
    ) -> Tuple[Optional[str], Optional[int]]:
        if not self.awaiting_pour:
            if has_water:
                self.water_hit_times.append(t_sec)
            cutoff = t_sec - self.water_stream_window_sec - 1e-9
            self.water_hit_times = [hit_t for hit_t in self.water_hit_times if hit_t >= cutoff]
            self.water_hit = len(self.water_hit_times)
            self.pour_hit = 0
            if self.water_hit >= self.water_stream_frames:
                self.awaiting_pour = True
                self.water_hit = 0
                self.water_hit_times.clear()
                event_writer(
                    f"洗桶水流达标: {self.water_stream_window_sec:g}s 内累计 "
                    f"{self.water_stream_frames} 帧"
                )
                return "water_ready", None
            return None, None

        self.pour_hit = self.pour_hit + 1 if has_inclined else 0
        if self.pour_hit < self.bucket_inclined_frames:
            return None, None

        self.count += 1
        completed_count = self.count
        self.awaiting_pour = False
        self.water_hit = 0
        self.water_hit_times.clear()
        self.pour_hit = 0
        event_writer(f"洗桶完成: 水流→倾倒 (第 {completed_count} 次)")
        return "wash_done", completed_count


class FlavorSopStateMachine:
    def __init__(self, config: AppConfig, on_event: Optional[Callable[[str], None]] = None):
        self.config = config
        self.on_event = on_event
        self.completed_cycles: List[CycleResult] = []
        self.last_cycle_result: Optional[CycleResult] = None
        self.reset_current_cycle()

    @property
    def current_cycle_id(self) -> str:
        return self.cycle_uuid or ""

    def reset_current_cycle(self):
        self.cycle_uuid: Optional[str] = None
        self.steps = [StepRuntime(i, code, name) for i, (_, code, name) in enumerate(STEPS)]
        self.step_map = {step.code: step for step in self.steps}
        self.current_hits = {
            FLOW_START_CODE: 0,
            "feeding": 0,
            "close_lid": 0,
            FLOW_END_CODE: 0,
        }
        self.action_latched = {code: False for code in self.current_hits}
        self.action_transition_counts = {code: 0 for code in self.current_hits}
        self.action_missing_counts = {code: 0 for code in self.current_hits}
        self.action_reappear_grace_remaining = {code: 0 for code in self.current_hits}
        self.out_of_order_hits = {"close_lid": 0, FLOW_END_CODE: 0}
        self.activated = False
        self.cycle_start_sec: Optional[float] = None
        self.prev_observed: Set[str] = set()
        self.current_cycle_events: List[str] = []
        self.executed_steps: List[str] = []
        self.step_records: List[StepRecord] = []
        self.anomalies: List[str] = []
        self.anomaly_keys: Set[str] = set()
        self.waiting_action_end: Optional[str] = None
        self.action_end_hit = 0
        self.cycle_closed = False
        self.washing_started = False
        self.screen_op_hit_times: List[float] = []
        self.operator_gate = OperatorGate(
            conf_threshold=self.config.conf_threshold,
            lost_grace_frames=self.config.operator_lost_grace_frames,
        )
        self.wash_tracker = WashTracker(
            water_stream_frames=self.config.wash_water_stream_frames,
            water_stream_window_sec=self.config.wash_water_stream_window_sec,
            bucket_inclined_frames=self.config.wash_bucket_inclined_frames,
        )

    def reset(self):
        self.completed_cycles.clear()
        self.last_cycle_result = None
        self.reset_current_cycle()

    def _record_event(self, t_sec: float, message: str):
        entry = f"[{t_sec:.2f}s] {message}"
        self.current_cycle_events.append(entry)
        if self.on_event is not None:
            self.on_event(entry)

    def _add_executed_step(self, label: str):
        self.executed_steps.append(label)

    def _add_step_record(self, step_code: str, step_name: str, t_sec: float, wash_index: Optional[int] = None):
        self.step_records.append(StepRecord(
            step_code=step_code,
            step_name=step_name,
            wash_index=wash_index,
            timestamp=t_sec,
        ))

    def _add_anomaly(self, key: str, t_sec: float, message: str):
        if key in self.anomaly_keys:
            return
        self.anomaly_keys.add(key)
        self.anomalies.append(message)
        self._record_event(t_sec, f"告警: {message}")
        if self.step_records:
            last = self.step_records[-1]
            if last.anomaly is None:
                last.anomaly = message

    def _set_waiting_action_end(self, action_code: str):
        self.waiting_action_end = action_code
        self.action_end_hit = 0

    def _reset_action_hit_state(self, action_code: str):
        if action_code not in self.current_hits:
            return
        self.current_hits[action_code] = 0
        self.action_latched[action_code] = False
        self.action_missing_counts[action_code] = 0
        self.action_reappear_grace_remaining[action_code] = 0

    def _is_lid_action_detected(self, code: str, signals: FrameSignals) -> bool:
        has_open = FLOW_START_CODE in signals.present_steps
        has_close = "close_lid" in signals.present_steps
        if code == FLOW_START_CODE:
            return has_open and not has_close
        if code == "close_lid":
            return has_close and not has_open
        return signals.has_signal(ACTION_SIGNAL_NAMES[code])

    def is_action_ended(self, action_code: str, signals: FrameSignals, t_sec: float) -> bool:
        signal_name = ACTION_SIGNAL_NAMES[action_code]
        if signals.has_signal(signal_name):
            self.action_end_hit = 0
            return False

        self.action_end_hit += 1
        return self.action_end_hit >= self.config.action_end_frames

    def _consume_action_end(self, signals: FrameSignals, t_sec: float) -> bool:
        if self.waiting_action_end is None:
            return True

        if not self.is_action_ended(self.waiting_action_end, signals, t_sec):
            return False

        action_code = self.waiting_action_end
        label = ACTION_LABELS[action_code]
        self._record_event(t_sec, f"动作结束: {label}")
        if action_code in self.action_reappear_grace_remaining:
            self.action_reappear_grace_remaining[action_code] = self.config.action_reappear_grace_frames
        self.waiting_action_end = None
        self.action_end_hit = 0
        return True

    def _resume_recent_action_if_reappeared(self, signals: FrameSignals, t_sec: float):
        if self.waiting_action_end is not None:
            return

        for action_code, remaining in list(self.action_reappear_grace_remaining.items()):
            if remaining <= 0:
                continue
            if self.step_map.get(action_code) is not None and self.step_map[action_code].done:
                self.action_reappear_grace_remaining[action_code] = 0
                continue

            signal_name = ACTION_SIGNAL_NAMES[action_code]
            if signals.has_signal(signal_name):
                self.action_reappear_grace_remaining[action_code] = 0
                self._record_event(t_sec, f"动作延续: {ACTION_LABELS[action_code]}（短暂丢检后恢复）")
                self._set_waiting_action_end(action_code)
                return

            self.action_reappear_grace_remaining[action_code] = remaining - 1

    def _required_frames(self, code: str) -> int:
        if code == FLOW_START_CODE:
            return self.config.open_lid_frames
        if code == "feeding":
            return self.config.feeding_frames
        if code == "close_lid":
            return self.config.close_lid_frames
        if code == FLOW_END_CODE:
            return self.config.screen_op_frames
        return 1

    def _expected_step_code(self) -> Optional[str]:
        for step in self.steps:
            if not step.done:
                return step.code
        return None

    def _missing_before(self, code: str) -> List[str]:
        target_index = STEP_ORDER.index(code)
        return [
            STEP_LABELS[step_code]
            for step_code in STEP_ORDER[:target_index]
            if not self.step_map[step_code].done
        ]

    def _next_required_wash_label(self) -> str:
        next_index = min(self.wash_tracker.count + 1, self.config.required_wash_count)
        return f"洗桶第 {next_index} 次"

    def _alert_if_stable_out_of_order(
        self,
        code: str,
        detected: bool,
        t_sec: float,
        message: str,
    ):
        if detected:
            self.out_of_order_hits[code] = self.out_of_order_hits.get(code, 0) + 1
        else:
            self.out_of_order_hits[code] = 0
            return

        if self.out_of_order_hits[code] < self._required_frames(code):
            return

        self._add_anomaly(f"order_{code}", t_sec, message)

    def _alert_if_out_of_order(self, signals: FrameSignals, t_sec: float):
        """非当前顺序动作稳定出现后告警，避免瞬时抖动触发异常。"""
        close_lid_detected = self._is_lid_action_detected("close_lid", signals)
        self.out_of_order_hits[FLOW_END_CODE] = 0

        if not self.step_map["feeding"].done:
            self._alert_if_stable_out_of_order(
                "close_lid",
                close_lid_detected,
                t_sec,
                "顺序异常: 关盖 早于 投料, 洗桶第 1 次, 洗桶第 2 次",
            )
            return

        if self.wash_tracker.count < self.config.required_wash_count:
            next_wash_label = self._next_required_wash_label()
            self._alert_if_stable_out_of_order(
                "close_lid",
                close_lid_detected,
                t_sec,
                f"顺序异常: 关盖 早于 {next_wash_label}",
            )
            return

        if not self.step_map["close_lid"].done:
            self.out_of_order_hits["close_lid"] = 0
        else:
            self.out_of_order_hits[FLOW_END_CODE] = 0
            self.out_of_order_hits["close_lid"] = 0

    def _update_hit(self, code: str, detected: bool) -> Tuple[int, bool]:
        if detected:
            self.action_missing_counts[code] = 0
            self.current_hits[code] = self.current_hits.get(code, 0) + 1
        else:
            if self.action_latched[code]:
                self.action_missing_counts[code] += 1
                stable_missing_frames = self.config.action_end_frames + self.config.action_reappear_grace_frames
                if self.action_missing_counts[code] < stable_missing_frames:
                    return self.current_hits.get(code, 0), False

            self.action_missing_counts[code] = 0
            self.current_hits[code] = 0
            self.action_latched[code] = False
            return 0, False

        threshold = self._required_frames(code)
        triggered = self.current_hits[code] >= threshold and not self.action_latched[code]
        if triggered:
            self.action_latched[code] = True
        elif not self.action_latched[code]:
            pass
        return self.current_hits[code], triggered

    def _record_action_transition(self, code: str, t_sec: float):
        self.action_transition_counts[code] = self.action_transition_counts.get(code, 0) + 1
        if self.action_transition_counts[code] <= 1:
            return

        self._add_anomaly(
            f"repeat_{code}",
            t_sec,
            f"重复动作: {STEP_LABELS[code]} 超过 1 次",
        )

    def _mark_step_done(
        self,
        code: str,
        t_sec: float,
        executed_label: Optional[str] = None,
        record_executed: bool = True,
        wait_action_end: bool = True,
        wash_index: Optional[int] = None,
    ) -> Optional[StepRuntime]:
        step = self.step_map[code]
        if step.done:
            return None

        step.done = True
        step.done_time_sec = t_sec
        step.hit_count = self._required_frames(code)
        display_name = executed_label or step.name
        if record_executed:
            self._add_executed_step(display_name)
        self._add_step_record(code, display_name, t_sec, wash_index=wash_index)
        self._record_event(t_sec, f"步骤完成: {display_name}")
        if wait_action_end and code in ACTION_SIGNAL_NAMES:
            self._set_waiting_action_end(code)
        return step

    def _complete_step(
        self,
        code: str,
        t_sec: float,
        executed_label: Optional[str] = None,
        wait_action_end: bool = True,
        wash_index: Optional[int] = None,
        check_order: bool = True,
    ) -> Optional[StepRuntime]:
        if self.step_map[code].done:
            return None

        missing = self._missing_before(code) if check_order else []
        if missing:
            self._add_anomaly(
                f"order_{code}",
                t_sec,
                f"顺序异常: {STEP_LABELS[code]} 早于 {', '.join(missing)}",
            )
        return self._mark_step_done(code, t_sec, executed_label=executed_label, wait_action_end=wait_action_end, wash_index=wash_index)

    def _log_signal_changes(self, observed: Set[str], t_sec: float):
        if not self.activated:
            self.prev_observed = observed
            return

        appeared = observed - self.prev_observed
        disappeared = self.prev_observed - observed
        if appeared:
            self._record_event(t_sec, f"信号出现: {', '.join(sorted(appeared))}")
        if disappeared:
            self._record_event(t_sec, f"信号消失: {', '.join(sorted(disappeared))}")
        self.prev_observed = observed

    def _maybe_activate(self, signals: FrameSignals, t_sec: float) -> bool:
        open_hit, triggered = self._update_hit(FLOW_START_CODE, self._is_lid_action_detected(FLOW_START_CODE, signals))
        self.step_map[FLOW_START_CODE].hit_count = open_hit
        if not triggered:
            return False

        self._record_action_transition(FLOW_START_CODE, t_sec)
        self.cycle_uuid = uuid.uuid4().hex
        self.activated = True
        self.cycle_start_sec = t_sec
        self._record_event(t_sec, f"流程 {self.current_cycle_id[:8]} 开始")
        self._mark_step_done(FLOW_START_CODE, t_sec, wait_action_end=False)
        return True

    def _update_single_action_step(
        self,
        code: str,
        detected: bool,
        t_sec: float,
        wait_action_end: bool = True,
        wash_index: Optional[int] = None,
        check_order: bool = True,
    ) -> Optional[StepRuntime]:
        hit, triggered = self._update_hit(code, detected)
        self.step_map[code].hit_count = hit
        if not triggered:
            return None
        self._record_action_transition(code, t_sec)
        if self.step_map[code].done:
            return None
        return self._complete_step(
            code,
            t_sec,
            wait_action_end=wait_action_end,
            wash_index=wash_index,
            check_order=check_order,
        )

    def _update_repeated_action_step(
        self,
        code: str,
        detected: bool,
        t_sec: float,
    ) -> Optional[str]:
        hit, triggered = self._update_hit(code, detected)
        self.step_map[code].hit_count = hit
        if not triggered:
            return None

        label = STEP_LABELS[code]
        self._add_executed_step(label)
        self._add_step_record(code, label, t_sec)
        self._record_action_transition(code, t_sec)
        self._record_event(t_sec, f"步骤完成: {label}")
        self._set_waiting_action_end(code)
        return label

    def _update_screen_op_step(self, signals: FrameSignals, t_sec: float) -> Optional[StepRuntime]:
        if self.step_map[FLOW_END_CODE].done:
            return None

        if FLOW_END_CODE in signals.present_steps:
            self.screen_op_hit_times.append(t_sec)

        cutoff = t_sec - self.config.screen_op_window_sec - 1e-9
        self.screen_op_hit_times = [t for t in self.screen_op_hit_times if t >= cutoff]

        hit_count = len(self.screen_op_hit_times)
        self.step_map[FLOW_END_CODE].hit_count = hit_count
        self.current_hits[FLOW_END_CODE] = hit_count

        threshold = self._required_frames(FLOW_END_CODE)
        if hit_count < threshold:
            return None

        self._record_event(
            t_sec,
            f"操作屏幕达标: {self.config.screen_op_window_sec:g}s 内累计 {threshold} 帧",
        )
        self._record_action_transition(FLOW_END_CODE, t_sec)
        self.screen_op_hit_times.clear()
        return self._complete_step(
            FLOW_END_CODE,
            t_sec,
            wait_action_end=True,
            check_order=False,
        )

    def _update_washing(self, signals: FrameSignals, t_sec: float) -> Tuple[List[str], Optional[StepRuntime]]:
        messages: List[str] = []
        completed_step: Optional[StepRuntime] = None

        if (
            not self.step_map["feeding"].done
            or self.step_map[FLOW_END_CODE].done
        ):
            return messages, completed_step

        wash_status, wash_index = self.wash_tracker.update(
            has_water=signals.has_water,
            has_inclined=signals.has_inclined,
            t_sec=t_sec,
            event_writer=lambda message: self._record_event(t_sec, message),
        )

        if wash_status == "water_ready":
            self.washing_started = True
            self._add_step_record("wash_water", "洗桶放水", t_sec, wash_index=self.wash_tracker.count + 1)
            self._add_executed_step("洗桶放水")
            messages.append("洗桶放水")
            self._set_waiting_action_end("wash_water")
            return messages, completed_step

        if wash_status != "wash_done" or wash_index is None:
            return messages, completed_step

        self.washing_started = True
        wash_label = f"洗桶倾倒 (第 {wash_index} 次)"
        self._add_step_record("wash_pour", wash_label, t_sec, wash_index=wash_index)
        self._add_executed_step(wash_label)
        messages.append(wash_label)
        self._set_waiting_action_end("wash_pour")

        if wash_index == self.config.required_wash_count:
            completed_step = self._mark_step_done("washing", t_sec, executed_label="洗桶", record_executed=False, wash_index=wash_index)
            if completed_step is not None:
                completed_step.hit_count = wash_index
                self._reset_action_hit_state("feeding")
        elif wash_index > self.config.required_wash_count:
            self._record_event(t_sec, f"额外洗桶: 第 {wash_index} 次")

        return messages, completed_step

    def _missing_step_issues(self) -> List[str]:
        issues: List[str] = []
        for step in self.steps:
            if step.code == "washing":
                for wash_index in range(self.wash_tracker.count + 1, self.config.required_wash_count + 1):
                    issues.append(f"洗桶第 {wash_index} 次步骤未执行")
                continue
            if not step.done:
                issues.append(f"{step.name}步骤未执行")
        return issues

    def _final_anomalies(self) -> List[str]:
        anomalies: List[str] = []
        close_lid_prerequisites_done = all(
            self.step_map[step_code].done
            for step_code in STEP_ORDER[:STEP_ORDER.index("close_lid")]
        )
        for anomaly in self.anomalies:
            if anomaly.startswith("顺序异常: 操作屏幕 早于 "):
                continue
            if anomaly.startswith("顺序异常: 关盖 早于 ") and not close_lid_prerequisites_done:
                continue
            anomalies.append(anomaly)
        return anomalies

    def _finalize_cycle(self, t_sec: float, extra_issues: Optional[List[str]] = None) -> CycleResult:
        issues: List[str] = self._missing_step_issues()
        issues.extend(self._final_anomalies())
        if extra_issues:
            issues.extend(extra_issues)

        passed = not issues
        if passed:
            self._record_event(t_sec, "合规判定: PASS - 所有步骤已完成，且洗桶次数达标")
        else:
            self._record_event(t_sec, f"合规判定: FAIL - 问题: {', '.join(issues)}")

        result = CycleResult(
            cycle_id=self.cycle_uuid or uuid.uuid4().hex,
            start_time_sec=self.cycle_start_sec if self.cycle_start_sec is not None else t_sec,
            end_time_sec=t_sec,
            passed=passed,
            issues=issues,
            wash_count=self.wash_tracker.count,
            step_records=self.step_records.copy(),
        )
        self.completed_cycles.append(result)
        self.last_cycle_result = result
        self.cycle_closed = True
        return result

    def finalize_current_cycle(self, t_sec: float, reason: str) -> Optional[CycleResult]:
        """Force-finalize the active cycle and return its compliance result."""
        if not self.activated or self.cycle_closed:
            return None

        self._record_event(t_sec, f"流程 {self.current_cycle_id[:8]} 强制结束: {reason}")
        return self._finalize_cycle(t_sec, extra_issues=[f"强制退出: {reason}"])

    def _current_step_timer_start_sec(self) -> Optional[float]:
        if self.step_records:
            return self.step_records[-1].timestamp
        return self.cycle_start_sec

    def _maybe_finalize_step_timeout(self, t_sec: float) -> Optional[CycleResult]:
        timeout_sec = self.config.step_timeout_sec
        if timeout_sec <= 0 or not self.activated or self.cycle_closed:
            return None

        current_step_code = self._expected_step_code()
        timer_start = self._current_step_timer_start_sec()
        if current_step_code is None or timer_start is None:
            return None

        elapsed = t_sec - timer_start
        if elapsed < timeout_sec:
            return None

        step_name = STEP_LABELS.get(current_step_code, current_step_code)
        self._record_event(
            t_sec,
            f"流程 {self.current_cycle_id[:8]} 超时结束: 当前步骤 {step_name} "
            f"等待 {elapsed:.0f}s，超过 {timeout_sec:g}s",
        )
        self.waiting_action_end = None
        self.action_end_hit = 0
        return self._finalize_cycle(
            t_sec,
            extra_issues=[f"步骤超时: {step_name} 超过 {timeout_sec:g}s未完成"],
        )

    def update(self, detections: List[DetectionResult], t_sec: float):
        completed_steps: List[str] = []
        cycle_result: Optional[CycleResult] = None
        started = False

        detections_for_signals = self.operator_gate.process(
            detections,
            t_sec,
            event_writer=lambda message: self._record_event(t_sec, message),
            allow_lock=self.activated and not self.cycle_closed,
        )
        signals = FrameSignals.from_detections(
            detections=detections_for_signals,
            conf_threshold=self.config.conf_threshold,
        )

        if self.cycle_closed:
            if not self._consume_action_end(signals, t_sec):
                return started, completed_steps, cycle_result, signals.observed
            self.reset_current_cycle()

        if not self.activated:
            started = self._maybe_activate(signals, t_sec)
            if started:
                self.operator_gate.try_lock_from_actions(
                    detections,
                    t_sec,
                    event_writer=lambda message: self._record_event(t_sec, message),
                )
                completed_steps.append(STEP_LABELS[FLOW_START_CODE])
            return started, completed_steps, cycle_result, signals.observed

        self._log_signal_changes(signals.current_observed, t_sec)
        self._alert_if_out_of_order(signals, t_sec)
        self._resume_recent_action_if_reappeared(signals, t_sec)

        if not self._consume_action_end(signals, t_sec):
            cycle_result = self._maybe_finalize_step_timeout(t_sec)
            return started, completed_steps, cycle_result, signals.observed

        if self.step_map["close_lid"].done:
            self._update_single_action_step(FLOW_START_CODE, self._is_lid_action_detected(FLOW_START_CODE, signals), t_sec)

        feeding_step = None
        if not self.step_map["feeding"].done:
            feeding_step = self._update_single_action_step("feeding", signals.has_inclined, t_sec)
        if feeding_step:
            completed_steps.append(feeding_step.name)

        wash_messages, washing_step = self._update_washing(signals, t_sec)
        completed_steps.extend(wash_messages)
        if washing_step:
            completed_steps.append(washing_step.name)

        if (
            self.step_map["washing"].done
            and not self.step_map["close_lid"].done
            and not wash_messages
            and not self.wash_tracker.awaiting_pour
        ):
            repeat_feeding = self._update_repeated_action_step("feeding", signals.has_inclined, t_sec)
            if repeat_feeding:
                completed_steps.append(repeat_feeding)

        close_lid_step = None
        if not self.step_map["close_lid"].done:
            close_lid_step = self._update_single_action_step(
                "close_lid",
                self._is_lid_action_detected("close_lid", signals),
                t_sec,
                wait_action_end=False,
            )
        if close_lid_step:
            completed_steps.append(close_lid_step.name)

        screen_op_step = self._update_screen_op_step(signals, t_sec)
        if screen_op_step:
            completed_steps.append(screen_op_step.name)
            self._record_event(t_sec, f"流程 {self.current_cycle_id[:8]} 结束")
            cycle_result = self._finalize_cycle(t_sec)
        else:
            cycle_result = self._maybe_finalize_step_timeout(t_sec)

        return started, completed_steps, cycle_result, signals.observed

    def get_progress(self) -> dict:
        return {
            "activated": self.activated,
            "cycle_id": self.current_cycle_id,
            "completed": sum(1 for step in self.steps if step.done),
            "total": len(self.steps),
            "wash_count": self.wash_tracker.count,
            "required_wash_count": self.config.required_wash_count,
            "steps": self.steps,
            "executed_steps": self.executed_steps,
            "anomalies": self.anomalies,
            "completed_cycles": len(self.completed_cycles),
            "last_cycle_result": self.last_cycle_result,
            "start_hit": self.current_hits[FLOW_START_CODE],
            "end_hit": self.current_hits[FLOW_END_CODE],
            "active_operator_id": self.operator_gate.active_operator_id,
            "current_step": STEP_LABELS.get(self._expected_step_code() or "", "已完成"),
            "wash_phase": "等待倾倒" if self.wash_tracker.awaiting_pour else "等待水流",
        }
