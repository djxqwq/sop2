"""
投香精 SOP（标准操作规程）步骤检测系统 — CLI 入口与运行器。
"""

from __future__ import annotations

import argparse
import queue
import re
import threading
from dataclasses import replace
from datetime import datetime
from typing import Dict, List, Optional

import cv2
import torch
from ultralytics import YOLO

from core.config import (
    AppConfig,
    CONFIG_ENV_VAR,
    DEFAULT_CONFIG_FILENAME,
    load_app_config,
    model_path_for_scenario,
    parse_time_to_seconds,
    validate_app_config,
)
from core.cycle_video import CycleVideoMetadata, CycleVideoRecorder
from core.detection import (
    SharedDetectionState,
    detect_worker,
    push_latest_frame,
)
from core.drawing import draw_debug_overlay, draw_detections
from core.log_writer import RunLogger
from core.models import CycleResult, StepRecord, VideoRuntimeInfo
from core.scenarios.registry import get_scenario
from core.state_machine import FlavorSopStateMachine
from core.utils import build_log_path
from core.video import build_video_runtime, VideoSource, create_video_source, seek_start_time_source
from server.database import Database, database_now

EVENT_OFFSET_PATTERN = re.compile(r"^\[(?P<offset>\d+(?:\.\d+)?)s\]\s*")


class CyclePersistence:
    """Persist CLI detection cycles and step details into MySQL."""

    def __init__(self, config: AppConfig):
        self.config = config
        self.db = Database(config.db_config)
        self.active_cycle_id: Optional[str] = None
        self.active_cycle_start_time: Optional[datetime] = None
        self.persisted_steps: Dict[int, tuple[int, Optional[str]]] = {}

    def open(self):
        self.db.init()
        # 以 url 作为摄像头的唯一性判定：若数据库已存在同 url 的摄像头，
        # 复用其记录（id），避免再创建新的 stream 行
        existing_stream = self.db.get_stream_by_url(self.config.video_path)
        if existing_stream and existing_stream["id"] != self.config.stream_id:
            self.config = replace(self.config, stream_id=existing_stream["id"])
        self.db.upsert_stream(
            stream_id=self.config.stream_id,
            name=self.config.stream_name,
            url=self.config.video_path,
            scenario_id=self.config.scenario_id,
            process_name="",
            algorithm_model="",
            location="",
            enabled=True,
        )

    def close(self):
        self.db.close()

    def start_cycle(self, cycle_id: str, start_time: float):
        if self.active_cycle_id != cycle_id:
            self.active_cycle_id = cycle_id
            self.active_cycle_start_time = database_now()
            self.persisted_steps = {}

        if self.db.get_cycle(cycle_id) is not None:
            return

        if self.active_cycle_start_time is None:
            self.active_cycle_start_time = database_now()

        self.db.create_cycle(
            cycle_id=cycle_id,
            stream_id=self.config.stream_id,
            required_wash_count=self.config.required_wash_count,
            start_time=self.active_cycle_start_time,
            start_offset_sec=start_time,
        )

    def persist_step_records(self, cycle_id: str, records: List[StepRecord]):
        if self.active_cycle_id != cycle_id:
            return

        for index, rec in enumerate(records):
            persisted = self.persisted_steps.get(index)
            if persisted is None:
                step_id = self.db.add_step(
                    cycle_id=cycle_id,
                    step_code=rec.step_code,
                    step_name=rec.step_name,
                    wash_index=rec.wash_index,
                    timestamp=rec.timestamp,
                    anomaly=rec.anomaly,
                )
                self.persisted_steps[index] = (step_id, rec.anomaly)
                continue

            step_id, persisted_anomaly = persisted
            if rec.anomaly != persisted_anomaly:
                self.db.update_step_anomaly(step_id, rec.anomaly)
                self.persisted_steps[index] = (step_id, rec.anomaly)

    def complete_cycle(self, cycle_result: CycleResult):
        self.start_cycle(cycle_result.cycle_id, cycle_result.start_time_sec)
        self.persist_step_records(cycle_result.cycle_id, cycle_result.step_records)
        self.db.complete_cycle(
            cycle_id=cycle_result.cycle_id,
            status="pass" if cycle_result.passed else "fail",
            end_time=database_now(),
            end_offset_sec=cycle_result.end_time_sec,
            wash_count=cycle_result.wash_count,
            issues=cycle_result.issues,
        )

    def update_cycle_video(self, cycle_id: str, metadata: CycleVideoMetadata):
        self.db.update_cycle_video(
            cycle_id=cycle_id,
            video_status=metadata.status,
            video_path=metadata.path,
            video_size_bytes=metadata.size_bytes,
            video_duration_sec=metadata.duration_sec,
            video_error=metadata.error,
        )

    def add_state_event(
        self,
        message: str,
        cycle_id: Optional[str] = None,
        event_type: str = "state_event",
    ) -> int:
        match = EVENT_OFFSET_PATTERN.match(message)
        event_offset_sec = None
        if match is not None:
            try:
                event_offset_sec = float(match.group("offset"))
            except ValueError:
                event_offset_sec = None
        return self.db.add_cycle_state_event(
            stream_id=self.config.stream_id,
            cycle_id=cycle_id,
            event_type=event_type,
            event_offset_sec=event_offset_sec,
            message=message,
        )


class FlavorSopRunner:
    """封装完整运行流程，便于脚本外部复用。"""

    def __init__(self, config: AppConfig):
        self.config = config
        self.scenario = get_scenario(config.scenario_id)

    def load_model(self, logger: RunLogger):
        model_path = model_path_for_scenario(self.config)
        logger.log(f"加载模型: {model_path}")
        model = YOLO(model_path)
        if torch.backends.mps.is_available():
            model.to("mps")
            logger.log("推理设备: MPS")
        else:
            logger.log("推理设备: CPU")
        return model

    def open_video(self) -> VideoSource:
        source = create_video_source(self.config)
        if not source.is_alive():
            raise RuntimeError(f"无法打开视频源: type={self.config.input_type}")
        return source

    def build_video_runtime_info(self, source: VideoSource) -> VideoRuntimeInfo:
        fps = source.get_fps()
        if fps <= 0:
            fps = 25.0
        width = source.get_width() or 1920
        height = source.get_height() or 1080
        total_frames = source.get_total_frames()
        return build_video_runtime(fps, width, height, total_frames)

    def seek_start_time(self, source: VideoSource, runtime: VideoRuntimeInfo) -> int:
        return seek_start_time_source(source, runtime, self.config.start_time_sec)

    def log_runtime_config(self, logger: RunLogger, runtime: VideoRuntimeInfo):
        logger.log(
            f"视频信息: {runtime.width}x{runtime.height}, "
            f"{runtime.fps:.2f}fps, {runtime.total_frames} frames"
        )
        logger.log(
            "参数: "
            f"OPEN_LID_FRAMES={self.config.open_lid_frames}, "
            f"FEEDING_FRAMES={self.config.feeding_frames}, "
            f"WASH_WATER_FRAMES={self.config.wash_water_stream_frames}, "
            f"WASH_WATER_WINDOW_SEC={self.config.wash_water_stream_window_sec:g}, "
            f"WASH_POUR_FRAMES={self.config.wash_bucket_inclined_frames}, "
            f"REQUIRED_WASH_COUNT={self.config.required_wash_count}, "
            f"CLOSE_LID_FRAMES={self.config.close_lid_frames}, "
            f"SCREEN_OP_FRAMES={self.config.screen_op_frames}, "
            f"ACTION_END_FRAMES={self.config.action_end_frames}, "
            f"ACTION_REAPPEAR_GRACE_FRAMES={self.config.action_reappear_grace_frames}, "
            f"STEP_TIMEOUT_SEC={self.config.step_timeout_sec:g}, "
            f"OPERATOR_LOST_GRACE_FRAMES={self.config.operator_lost_grace_frames}, "
            f"DETECT_INTERVAL_SEC={self.config.detect_interval_sec}, "
            f"INFER_IMGSZ={self.config.infer_imgsz}, "
            f"START_TIME_SEC={self.config.start_time_sec:.2f}"
        )

    def start_detect_thread(
        self,
        model,
        frame_queue: queue.Queue,
        shared_state: SharedDetectionState,
        stop_event: threading.Event,
    ) -> threading.Thread:
        thread = threading.Thread(
            target=detect_worker,
            args=(
                model,
                frame_queue,
                shared_state,
                stop_event,
                self.config,
                self.scenario.detection_schema,
            ),
            daemon=True,
        )
        thread.start()
        return thread

    def log_cycle_result(self, logger: RunLogger, t_sec: float, cycle_result: CycleResult):
        logger.section_only(f"流程 {cycle_result.cycle_id[:8]}")
        for rec in cycle_result.step_records:
            line = f"[{rec.timestamp:.2f}s] {rec.step_name}"
            if rec.anomaly:
                line += f" (异常: {rec.anomaly})"
            logger.write_only(line)
        issues = ", ".join(cycle_result.issues) if cycle_result.issues else "-"
        logger.log(
            f"[{t_sec:.2f}s] 流程 {cycle_result.cycle_id[:8]} 结果: "
            f"{'PASS' if cycle_result.passed else 'FAIL'} "
            f"[{cycle_result.start_time_sec:.2f}s -> {cycle_result.end_time_sec:.2f}s] "
            f"洗桶={cycle_result.wash_count}/{self.config.required_wash_count}+ 问题={issues}"
        )

    def persist_cycle_result(
        self,
        cycle_store: CyclePersistence,
        video_recorder: CycleVideoRecorder,
        cycle_result: CycleResult,
    ):
        cycle_store.complete_cycle(cycle_result)
        video_metadata = video_recorder.finish_cycle(cycle_result)
        if video_metadata is not None:
            cycle_store.update_cycle_video(cycle_result.cycle_id, video_metadata)

    def log_final_report(self, logger: RunLogger, state_machine: FlavorSopStateMachine):
        logger.section("Final Report")
        if state_machine.completed_cycles:
            for result in state_machine.completed_cycles:
                logger.section_only(f"流程 {result.cycle_id[:8]} 详情")
                for rec in result.step_records:
                    line = f"[{rec.timestamp:.2f}s] {rec.step_name}"
                    if rec.anomaly:
                        line += f" (异常: {rec.anomaly})"
                    logger.write_only(line)
                issues = ", ".join(result.issues) if result.issues else "-"
                logger.log(
                    f"流程 {result.cycle_id[:8]}: "
                    f"{'PASS' if result.passed else 'FAIL'} "
                    f"[{result.start_time_sec:.2f}s -> {result.end_time_sec:.2f}s] "
                    f"洗桶={result.wash_count}/{self.config.required_wash_count}+ 问题={issues}"
                )
        else:
            logger.log("未完成任何流程。")

        if state_machine.activated and not state_machine.cycle_closed:
            pending = ", ".join(step.name for step in state_machine.steps if not step.done) or "-"
            logger.section_only(f"流程 {state_machine.current_cycle_id[:8]} 未闭合详情")
            for event in state_machine.current_cycle_events:
                logger.write_only(event)
            logger.log(
                f"未闭合流程 {state_machine.current_cycle_id[:8]}: "
                f"started @ {state_machine.cycle_start_sec:.2f}s "
                f"洗桶={state_machine.wash_tracker.count}/{self.config.required_wash_count}+ "
                f"待完成={pending} 异常={', '.join(state_machine.anomalies) or '-'} (当前判定: FAIL)"
            )
        logger.log("Done.")

    def finalize_interrupted_cycle(
        self,
        cycle_store: CyclePersistence,
        video_recorder: CycleVideoRecorder,
        state_machine: Optional[FlavorSopStateMachine],
        t_sec: float,
        reason: str,
        logger: RunLogger,
    ):
        if state_machine is None:
            return

        cycle_result = state_machine.finalize_current_cycle(t_sec, reason)
        if cycle_result is None:
            return

        self.persist_cycle_result(cycle_store, video_recorder, cycle_result)
        self.log_cycle_result(logger, t_sec, cycle_result)
        logger.log(
            f"强制退出收尾: 流程 {cycle_result.cycle_id[:8]} 已更新为 "
            f"{'pass' if cycle_result.passed else 'fail'}"
        )

    def cleanup(self, stop_event, frame_queue, det_thread, source):
        if stop_event is not None:
            stop_event.set()
        if frame_queue is not None:
            try:
                frame_queue.put_nowait(None)
            except queue.Full:
                pass
        if det_thread is not None:
            det_thread.join(timeout=2)
        if source is not None:
            source.release()
        if not self.config.headless:
            cv2.destroyAllWindows()

    def run(self, headless: bool | None = None):
        """运行完整检测流程。

        Args:
            headless: 若为 None，从 config.headless 读取；若为 True，跳过 GUI 窗口。
        """
        if headless is None:
            headless = self.config.headless
        source = None
        det_thread = None
        frame_queue = None
        stop_event = None
        cycle_store = CyclePersistence(self.config)
        video_recorder = CycleVideoRecorder(self.config)

        with RunLogger(build_log_path(self.config.log_dir)) as logger:
            logger.section("Run Start")
            logger.log(f"日志文件: {logger.log_path}")
            logger.log(f"视频源类型: {self.config.input_type}")
            logger.log(f"视频源: {self.config.video_path}")
            logger.log(f"模型文件: {model_path_for_scenario(self.config)}")
            logger.log(f"检测场景: {self.scenario.display_name} ({self.config.scenario_id})")
            logger.log(f"数据库: {self.config.db_label}")
            logger.log(f"流记录: {self.config.stream_name} ({self.config.stream_id})")

            try:
                cycle_store.open()
                model = self.load_model(logger)
                source = self.open_video()
                runtime = self.build_video_runtime_info(source)
                start_frame = self.seek_start_time(source, runtime)
                is_live = self.config.input_type == "rtsp"
                self.log_runtime_config(logger, runtime)
                if start_frame > 0:
                    logger.log(
                        f"从 {start_frame / runtime.fps:.2f}s 开始检测 "
                        f"(frame {start_frame})"
                    )
                last_t_sec = start_frame / runtime.fps

                def handle_state_event(message: str):
                    cycle_id = state_machine.current_cycle_id if state_machine and state_machine.current_cycle_id else None
                    print(message)
                    cycle_store.add_state_event(message, cycle_id=cycle_id)

                state_machine = self.scenario.create_state_machine(
                    self.config,
                    on_event=handle_state_event,
                )
                frame_queue = queue.Queue(maxsize=1)
                shared_state = SharedDetectionState()
                stop_event = threading.Event()
                det_thread = self.start_detect_thread(model, frame_queue, shared_state, stop_event)

                frame_idx = start_frame
                paused = False
                while True:
                    if not paused:
                        ret, frame = source.read()
                        if not ret:
                            if is_live:
                                import time
                                time.sleep(0.02)  # 海康帧未就绪，稍等再读
                                continue
                            self.finalize_interrupted_cycle(
                                cycle_store,
                                video_recorder,
                                state_machine,
                                last_t_sec,
                                "视频读取结束但流程未闭合",
                                logger,
                            )
                            break

                        push_latest_frame(frame_queue, frame)

                        t_sec = frame_idx / runtime.fps
                        last_t_sec = t_sec
                        detections, infer_ms = shared_state.snapshot()
                        started, completed_steps, cycle_result, observed = state_machine.update(detections, t_sec)

                        if started and state_machine.current_cycle_id:
                            cycle_store.start_cycle(
                                state_machine.current_cycle_id,
                                state_machine.cycle_start_sec if state_machine.cycle_start_sec is not None else t_sec,
                            )
                            video_metadata = video_recorder.start_cycle(
                                state_machine.current_cycle_id,
                                self.config.stream_id,
                                runtime,
                            )
                            if video_metadata is not None:
                                cycle_store.update_cycle_video(
                                    state_machine.current_cycle_id,
                                    video_metadata,
                                )
                            elif video_recorder.enabled:
                                cycle_store.update_cycle_video(
                                    state_machine.current_cycle_id,
                                    CycleVideoMetadata(status="recording"),
                                )

                        if state_machine.activated and state_machine.current_cycle_id:
                            cycle_store.persist_step_records(
                                state_machine.current_cycle_id,
                                state_machine.step_records,
                            )

                        annotated = None
                        if video_recorder.is_recording(state_machine.current_cycle_id):
                            annotated = draw_detections(frame, detections, self.config.conf_threshold)
                            video_recorder.write(annotated)

                        if cycle_result:
                            self.persist_cycle_result(cycle_store, video_recorder, cycle_result)
                            self.log_cycle_result(logger, t_sec, cycle_result)

                        if not headless:
                            if annotated is None:
                                annotated = draw_detections(frame, detections, self.config.conf_threshold)
                            progress = state_machine.get_progress()
                            annotated = draw_debug_overlay(annotated, progress, t_sec, observed, infer_ms, self.config)
                            cv2.imshow("Flavor SOP Detection", annotated)
                        frame_idx += 1

                    if headless:
                        continue

                    key = cv2.waitKey(runtime.wait_ms) & 0xFF
                    if key == ord("q"):
                        self.finalize_interrupted_cycle(
                            cycle_store,
                            video_recorder,
                            state_machine,
                            last_t_sec,
                            "用户强制退出",
                            logger,
                        )
                        break
                    if key == ord(" "):
                        paused = not paused
                        logger.log("暂停" if paused else "继续")
                    elif key == ord("r"):
                        state_machine.reset()
                        logger.log("手动重置")

                self.log_final_report(logger, state_machine)
            except KeyboardInterrupt:
                logger.log("收到中断信号，正在收尾当前流程")
                self.finalize_interrupted_cycle(
                    cycle_store,
                    video_recorder,
                    state_machine,
                    last_t_sec,
                    "用户中断",
                    logger,
                )
                if state_machine is not None:
                    self.log_final_report(logger, state_machine)
            except Exception as exc:
                logger.log(f"错误: {exc}")
                raise
            finally:
                video_recorder.close(delete_temp=True)
                cycle_store.close()
                self.cleanup(stop_event, frame_queue, det_thread, source)


def parse_args():
    parser = argparse.ArgumentParser(description="投香精 SOP 步骤检测")
    parser.add_argument(
        "--config",
        default=None,
        help=(
            f"配置文件路径，默认读取环境变量 {CONFIG_ENV_VAR}；"
            f"未设置时读取项目根目录 {DEFAULT_CONFIG_FILENAME}"
        ),
    )
    parser.add_argument(
        "--start-time",
        default=None,
        help="指定视频开始检测时间，支持秒数、MM:SS 或 HH:MM:SS；会覆盖配置文件的 input.start_time",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    config = load_app_config(args.config)
    if args.start_time is not None:
        config = replace(config, start_time_sec=parse_time_to_seconds(args.start_time))
        validate_app_config(config)
    runner = FlavorSopRunner(config)
    runner.run()


if __name__ == "__main__":
    main()
