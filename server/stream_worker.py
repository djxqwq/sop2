"""Background detection worker for a configured video stream."""

from __future__ import annotations

import queue
import re
import threading
import time
from dataclasses import dataclass
from typing import Optional

import cv2
import torch
from ultralytics import YOLO

from core.config import AppConfig
from core.cycle_video import CycleVideoMetadata, CycleVideoRecorder
from core.detection import SharedDetectionState, detect_worker, push_latest_frame
from core.drawing import draw_detections
from core.models import CycleResult, DetectionResult, StepRecord, VideoRuntimeInfo
from core.scenarios.registry import get_scenario
from core.video import FileVideoSource, RTSPVideoSource, VideoSource, build_video_runtime
from server.database import database_now

EVENT_OFFSET_PATTERN = re.compile(r"^\[(?P<offset>\d+(?:\.\d+)?)s\]\s*")


@dataclass(frozen=True)
class LatestFrameSnapshot:
    frame: object
    sequence: int
    source_t_sec: float
    captured_at: float


class LatestFrameBuffer:
    """Thread-safe latest-frame cache for live streams."""

    def __init__(self):
        self._lock = threading.Lock()
        self._frame = None
        self._sequence = 0
        self._source_t_sec = 0.0
        self._captured_at = 0.0

    def update(self, frame, source_t_sec: float):
        with self._lock:
            self._frame = frame.copy()
            self._sequence += 1
            self._source_t_sec = source_t_sec
            self._captured_at = time.monotonic()

    def snapshot(self) -> Optional[LatestFrameSnapshot]:
        with self._lock:
            if self._frame is None:
                return None
            return LatestFrameSnapshot(
                frame=self._frame.copy(),
                sequence=self._sequence,
                source_t_sec=self._source_t_sec,
                captured_at=self._captured_at,
            )


class RTSPFrameReader:
    """Continuously read RTSP frames into a latest-frame buffer."""

    def __init__(
        self,
        video_source: RTSPVideoSource,
        frame_buffer: LatestFrameBuffer,
        stop_event: threading.Event,
    ):
        self.video_source = video_source
        self.frame_buffer = frame_buffer
        self.stop_event = stop_event
        self.started_at = time.monotonic()
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self._thread = threading.Thread(target=self._run, name="rtsp-reader", daemon=True)
        self._thread.start()

    def stop(self):
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def _run(self):
        failure_count = 0
        while not self.stop_event.is_set():
            ret, frame = self.video_source.read()
            if ret:
                failure_count = 0
                self.frame_buffer.update(frame, time.monotonic() - self.started_at)
                continue

            failure_count += 1
            if failure_count >= 50 and not self.stop_event.is_set():
                if self.video_source.reconnect():
                    failure_count = 0
            time.sleep(0.02)


class StreamCyclePersistence:
    """Persist one worker's active cycle state using the shared Database object."""

    def __init__(self, db, config: AppConfig):
        self.db = db
        self.config = config
        self.active_cycle_id: Optional[str] = None
        self.active_cycle_start_time = None
        self.persisted_steps: dict[int, tuple[int, Optional[str]]] = {}

    def start_cycle(self, cycle_id: str, start_time: float):
        if self.active_cycle_id != cycle_id:
            self.active_cycle_id = cycle_id
            self.active_cycle_start_time = database_now()
            self.persisted_steps = {}

        if self.db.get_cycle(cycle_id) is not None:
            return

        self.db.create_cycle(
            cycle_id=cycle_id,
            stream_id=self.config.stream_id,
            required_wash_count=self.config.required_wash_count,
            start_time=self.active_cycle_start_time,
            start_offset_sec=start_time,
        )

    def persist_step_records(self, cycle_id: str, records: list[StepRecord]):
        if self.active_cycle_id != cycle_id:
            return

        for index, record in enumerate(records):
            persisted = self.persisted_steps.get(index)
            if persisted is None:
                step_id = self.db.add_step(
                    cycle_id=cycle_id,
                    step_code=record.step_code,
                    step_name=record.step_name,
                    wash_index=record.wash_index,
                    timestamp=record.timestamp,
                    anomaly=record.anomaly,
                )
                self.persisted_steps[index] = (step_id, record.anomaly)
                continue

            step_id, persisted_anomaly = persisted
            if record.anomaly != persisted_anomaly:
                self.db.update_step_anomaly(step_id, record.anomaly)
                self.persisted_steps[index] = (step_id, record.anomaly)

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


class StreamWorker:
    """Run YOLO inference and SOP state tracking for one stream in a thread."""

    def __init__(
        self,
        stream_id: str,
        stream_name: str,
        video_source: VideoSource,
        model_path: str,
        config: AppConfig,
        db,
        event_bus,
        fps: Optional[float] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
    ):
        self.stream_id = stream_id
        self.stream_name = stream_name
        self.video_source = video_source
        self.model_path = model_path
        self.config = config
        self.db = db
        self.event_bus = event_bus
        self.configured_fps = fps
        self.configured_width = width
        self.configured_height = height
        self.scenario = get_scenario(config.scenario_id)

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()  # set = paused
        self._reset_event = threading.Event()  # set = reset requested
        self._thread: Optional[threading.Thread] = None
        self._latest_frame_lock = threading.Lock()
        self._latest_frame: Optional[bytes] = None
        self._latest_frame_updated_at = 0.0
        self._latest_frame_interval_sec = 0.067
        self._live_frame_buffer = LatestFrameBuffer()
        self._shared_state: Optional[SharedDetectionState] = None
        self._live_jpeg_lock = threading.Lock()
        self._live_jpeg: Optional[bytes] = None
        self._live_jpeg_updated_at = 0.0
        self._live_jpeg_frame_sequence = 0
        self._live_jpeg_detection_sequence = 0
        self._live_frame_max_width = 960
        self._live_jpeg_quality = 75
        self._current_cycle_lock = threading.Lock()
        self._current_cycle_id: Optional[str] = None

    def start(self):
        if self.is_running():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name=f"stream-{self.stream_id[:8]}", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.video_source.release()
        self.db.update_stream_status(self.stream_id, "stopped", last_error=None)

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and not self._stop_event.is_set()

    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def pause(self):
        self._pause_event.set()

    def resume(self):
        self._pause_event.clear()

    def seek_to(self, seconds: float):
        """Seek to a specific time in the video (only for file-based sources).
        
        Thread-safe: pauses detection, performs seek, then resumes.
        """
        if isinstance(self.video_source, FileVideoSource):
            # Pause detection thread to avoid concurrent access to VideoCapture
            was_paused = self._pause_event.is_set()
            if not was_paused:
                self._pause_event.set()
                time.sleep(0.05)  # Wait for detection thread to pause
            
            try:
                fps = self.configured_fps or self.video_source.get_fps() or 25.0
                target_frame = int(seconds * fps)
                self.video_source.set_pos_frame(target_frame)
            finally:
                # Resume if it wasn't paused before
                if not was_paused:
                    self._pause_event.clear()

    def reset_detection(self):
        """重置检测状态机，清空当前步骤记录，回到等待开盖状态。"""
        self._reset_event.set()
        self._clear_current_cycle_steps()
        self._publish({"type": "detection_reset"})

    def _clear_current_cycle_steps(self):
        """清空当前 cycle 的步骤明细。"""
        with self._current_cycle_lock:
            cycle_id = self._current_cycle_id
        if cycle_id:
            self.db.clear_cycle_steps_by_cycle_id(cycle_id)

    def get_progress(self) -> dict:
        """Get current playback progress (only for file-based sources)."""
        if isinstance(self.video_source, FileVideoSource):
            fps = self.configured_fps or self.video_source.get_fps() or 25.0
            current_frame = self.video_source.get_pos_frame()
            total_frames = self.video_source.get_total_frames()
            current_sec = current_frame / fps if fps > 0 else 0
            total_sec = total_frames / fps if fps > 0 else 0
            return {
                "current_sec": current_sec,
                "total_sec": total_sec,
                "current_frame": current_frame,
                "total_frames": total_frames,
                "paused": self.is_paused(),
            }
        return {"current_sec": 0, "total_sec": 0, "current_frame": 0, "total_frames": 0, "paused": self.is_paused()}

    def get_latest_frame(self) -> Optional[bytes]:
        if isinstance(self.video_source, RTSPVideoSource):
            live_frame = self._get_live_rtsp_frame()
            if live_frame is not None:
                return live_frame
        with self._latest_frame_lock:
            return self._latest_frame

    def _get_live_rtsp_frame(self) -> Optional[bytes]:
        frame_snapshot = self._live_frame_buffer.snapshot()
        if frame_snapshot is None:
            return None

        detection_snapshot = (
            self._shared_state.snapshot_with_meta()
            if self._shared_state is not None
            else None
        )
        now = time.monotonic()
        with self._live_jpeg_lock:
            if (
                self._live_jpeg is not None
                and now - self._live_jpeg_updated_at < self._latest_frame_interval_sec
            ):
                return self._live_jpeg

        detections = detection_snapshot.detections if detection_snapshot is not None else []
        detection_sequence = detection_snapshot.sequence if detection_snapshot is not None else 0
        encoded = self._encode_display_frame(frame_snapshot.frame, detections)
        if encoded is None:
            return None

        with self._live_jpeg_lock:
            self._live_jpeg = encoded
            self._live_jpeg_updated_at = now
            self._live_jpeg_frame_sequence = frame_snapshot.sequence
            self._live_jpeg_detection_sequence = detection_sequence
        return encoded

    def _encode_display_frame(self, frame, detections: list[DetectionResult]) -> Optional[bytes]:
        display_frame, scale = self._resize_display_frame(frame)
        display_detections = self._scale_detections(detections, scale)
        annotated = draw_detections(display_frame, display_detections, self.config.conf_threshold)
        ok, encoded = cv2.imencode(
            ".jpg",
            annotated,
            [int(cv2.IMWRITE_JPEG_QUALITY), self._live_jpeg_quality],
        )
        if not ok:
            return None
        return encoded.tobytes()

    def _resize_display_frame(self, frame):
        height, width = frame.shape[:2]
        if width <= self._live_frame_max_width:
            return frame, 1.0
        scale = self._live_frame_max_width / width
        new_size = (self._live_frame_max_width, max(1, int(round(height * scale))))
        return cv2.resize(frame, new_size, interpolation=cv2.INTER_AREA), scale

    @staticmethod
    def _scale_detections(
        detections: list[DetectionResult],
        scale: float,
    ) -> list[DetectionResult]:
        if scale == 1.0:
            return detections
        return [
            DetectionResult(
                cls_id=det.cls_id,
                cls_name=det.cls_name,
                conf=det.conf,
                points=det.points * scale,
                track_id=det.track_id,
            )
            for det in detections
        ]

    def get_current_cycle_id(self) -> Optional[str]:
        with self._current_cycle_lock:
            return self._current_cycle_id

    def _set_current_cycle_id(self, cycle_id: Optional[str]):
        with self._current_cycle_lock:
            self._current_cycle_id = cycle_id

    def _publish(self, event: dict):
        if self.event_bus is not None:
            self.event_bus.push({"stream_id": self.stream_id, **event})

    def _parse_event_offset_sec(self, message: str) -> Optional[float]:
        match = EVENT_OFFSET_PATTERN.match(message)
        if match is None:
            return None
        try:
            return float(match.group("offset"))
        except ValueError:
            return None

    def _handle_state_event(self, cycle_id: Optional[str], message: str):
        self.db.add_cycle_state_event(
            stream_id=self.stream_id,
            cycle_id=cycle_id,
            event_type="state_event",
            event_offset_sec=self._parse_event_offset_sec(message),
            message=message,
        )
        self._publish({"type": "state_event", "cycle_id": cycle_id, "message": message})

    def _load_model(self):
        model = YOLO(self.model_path)
        if torch.cuda.is_available():
            model.to("cuda")
        elif torch.backends.mps.is_available():
            model.to("mps")
        return model

    def _runtime_info(self) -> VideoRuntimeInfo:
        fps = self.configured_fps or self.video_source.get_fps() or 25.0
        width = self.configured_width or self.video_source.get_width() or 1920
        height = self.configured_height or self.video_source.get_height() or 1080
        return build_video_runtime(fps, width, height, self.video_source.get_total_frames())

    def _should_store_latest_frame(self) -> bool:
        return time.monotonic() - self._latest_frame_updated_at >= self._latest_frame_interval_sec

    def _store_latest_frame(self, frame):
        now = time.monotonic()
        if now - self._latest_frame_updated_at < self._latest_frame_interval_sec:
            return
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            return
        with self._latest_frame_lock:
            self._latest_frame = encoded.tobytes()
            self._latest_frame_updated_at = now

    def _mark_error(self, error: str):
        self.db.update_stream_status(self.stream_id, "error", last_error=error)
        self._publish({"type": "stream_error", "error": error})

    def _read_frame(self, failure_count: int):
        ret, frame = self.video_source.read()
        if ret:
            return True, frame, 0

        failure_count += 1
        if isinstance(self.video_source, RTSPVideoSource) and failure_count >= 50:
            if self.video_source.reconnect():
                failure_count = 0
        time.sleep(0.033)
        return False, None, failure_count

    def _finish_cycle_video(
        self,
        cycle_store: StreamCyclePersistence,
        video_recorder: CycleVideoRecorder,
        cycle_result: CycleResult,
    ):
        cycle_store.complete_cycle(cycle_result)
        video_metadata = video_recorder.finish_cycle(cycle_result)
        if video_metadata is not None:
            cycle_store.update_cycle_video(cycle_result.cycle_id, video_metadata)

    def _process_detections(
        self,
        state_machine,
        cycle_store: StreamCyclePersistence,
        video_recorder: CycleVideoRecorder,
        runtime: VideoRuntimeInfo,
        frame,
        detections: list[DetectionResult],
        t_sec: float,
        recording_time_sec: Optional[float],
        store_latest_frame: bool,
    ):
        started, completed_steps, cycle_result, _observed = state_machine.update(detections, t_sec)

        if started and state_machine.current_cycle_id:
            self._set_current_cycle_id(state_machine.current_cycle_id)
            cycle_store.start_cycle(
                state_machine.current_cycle_id,
                state_machine.cycle_start_sec if state_machine.cycle_start_sec is not None else t_sec,
            )
            video_metadata = video_recorder.start_cycle(
                state_machine.current_cycle_id,
                self.stream_id,
                runtime,
            )
            if video_metadata is not None:
                cycle_store.update_cycle_video(state_machine.current_cycle_id, video_metadata)
            elif video_recorder.enabled:
                cycle_store.update_cycle_video(
                    state_machine.current_cycle_id,
                    CycleVideoMetadata(status="recording"),
                )
            self._publish({"type": "cycle_started", "cycle_id": state_machine.current_cycle_id})

        if state_machine.activated and state_machine.current_cycle_id:
            cycle_store.persist_step_records(
                state_machine.current_cycle_id,
                state_machine.step_records,
            )

        annotated = None
        recording_active = video_recorder.is_recording(state_machine.current_cycle_id)
        needs_recording_frame = recording_active and video_recorder.requires_frame_input()
        needs_latest_frame = store_latest_frame and self._should_store_latest_frame()
        if needs_recording_frame or needs_latest_frame:
            annotated = draw_detections(frame, detections, self.config.conf_threshold)

        if needs_recording_frame and annotated is not None:
            video_recorder.write(
                annotated,
                timestamp_sec=recording_time_sec if recording_time_sec is not None else t_sec,
            )
        if needs_latest_frame and annotated is not None:
            self._store_latest_frame(annotated)

        if completed_steps:
            self._publish({"type": "steps_completed", "steps": completed_steps})

        if cycle_result:
            self._finish_cycle_video(cycle_store, video_recorder, cycle_result)
            self._set_current_cycle_id(None)
            self._publish({"type": "cycle_completed", "cycle_id": cycle_result.cycle_id})

        return cycle_result

    def _run(self):
        frame_queue: queue.Queue = queue.Queue(maxsize=1)
        shared_state = SharedDetectionState()
        self._shared_state = shared_state
        detect_stop_event = threading.Event()
        detect_thread = None
        rtsp_reader = None
        cycle_store = StreamCyclePersistence(self.db, self.config)
        video_recorder = CycleVideoRecorder(self.config)
        state_machine = None
        errored = False

        try:
            self._set_current_cycle_id(None)
            model = self._load_model()
            runtime = self._runtime_info()
            self.db.update_stream_status(
                self.stream_id,
                "running",
                fps=runtime.fps,
                width=runtime.width,
                height=runtime.height,
                last_error=None,
            )
            self._publish({"type": "stream_started"})

            detect_thread = threading.Thread(
                target=detect_worker,
                args=(
                    model,
                    frame_queue,
                    shared_state,
                    detect_stop_event,
                    self.config,
                    self.scenario.detection_schema,
                ),
                daemon=True,
            )
            detect_thread.start()

            def handle_state_event(message: str):
                cycle_id = state_machine.current_cycle_id if state_machine and state_machine.current_cycle_id else None
                self._handle_state_event(cycle_id, message)

            state_machine = self.scenario.create_state_machine(
                self.config,
                on_event=handle_state_event,
            )

            frame_idx = 0
            last_t_sec = 0.0
            last_status_update = 0.0
            last_queued_frame_sequence = 0
            last_detection_sequence = 0
            last_detection_enqueue = 0.0
            if isinstance(self.video_source, RTSPVideoSource):
                rtsp_reader = RTSPFrameReader(self.video_source, self._live_frame_buffer, self._stop_event)
                rtsp_reader.start()

            while not self._stop_event.is_set():
                if self._reset_event.is_set():
                    self._reset_event.clear()
                    self._set_current_cycle_id(None)
                    state_machine.reset()
                    cycle_store = StreamCyclePersistence(self.db, self.config)
                    self._publish({"type": "detection_reset"})

                if isinstance(self.video_source, RTSPVideoSource):
                    frame_snapshot = self._live_frame_buffer.snapshot()
                    if frame_snapshot is not None:
                        now_monotonic = time.monotonic()
                        if (
                            frame_snapshot.sequence != last_queued_frame_sequence
                            and now_monotonic - last_detection_enqueue >= self.config.detect_interval_sec
                        ):
                            push_latest_frame(
                                frame_queue,
                                frame_snapshot.frame,
                                source_t_sec=frame_snapshot.source_t_sec,
                                interval_controlled=True,
                            )
                            last_queued_frame_sequence = frame_snapshot.sequence
                            last_detection_enqueue = now_monotonic

                    detection_snapshot = shared_state.snapshot_with_meta()
                    if detection_snapshot.sequence != last_detection_sequence:
                        last_detection_sequence = detection_snapshot.sequence
                        latest_frame = self._live_frame_buffer.snapshot()
                        if latest_frame is not None:
                            t_sec = (
                                detection_snapshot.source_t_sec
                                if detection_snapshot.source_t_sec is not None
                                else latest_frame.source_t_sec
                            )
                            last_t_sec = t_sec
                            self._process_detections(
                                state_machine,
                                cycle_store,
                                video_recorder,
                                runtime,
                                latest_frame.frame,
                                detection_snapshot.detections,
                                t_sec,
                                recording_time_sec=t_sec,
                                store_latest_frame=False,
                            )
                    time.sleep(0.005)
                else:
                    # Check if paused - wait until resumed or stopped
                    if self._pause_event.is_set():
                        time.sleep(0.1)
                        continue

                    ret, frame, _read_failures = self._read_frame(0)
                    if not ret:
                        cycle_result = state_machine.finalize_current_cycle(
                            last_t_sec,
                            "视频读取结束但流程未闭合",
                        )
                        if cycle_result is not None:
                            self._finish_cycle_video(cycle_store, video_recorder, cycle_result)
                            self._set_current_cycle_id(None)
                        
                        # 视频读取结束，更新状态为已完成
                        self.db.update_stream_status(self.stream_id, "completed", last_error=None)
                        self._publish({"type": "stream_completed"})
                        
                        # 等待停止信号（支持重新启动）
                        while not self._stop_event.is_set():
                            time.sleep(0.5)
                            if self._pause_event.is_set():
                                while not self._stop_event.is_set() and self._pause_event.is_set():
                                    time.sleep(0.5)
                        break

                    push_latest_frame(frame_queue, frame)
                    t_sec = frame_idx / runtime.fps
                    last_t_sec = t_sec
                    detections, _infer_ms = shared_state.snapshot()
                    self._process_detections(
                        state_machine,
                        cycle_store,
                        video_recorder,
                        runtime,
                        frame,
                        detections,
                        t_sec,
                        recording_time_sec=t_sec,
                        store_latest_frame=True,
                    )
                    frame_idx += 1

                now = time.time()
                if now - last_status_update >= 1.0:
                    self.db.update_stream_status(
                        self.stream_id,
                        "running",
                        fps=runtime.fps,
                        width=runtime.width,
                        height=runtime.height,
                        last_error=None,
                    )
                    last_status_update = now
        except Exception as exc:
            errored = True
            self._set_current_cycle_id(None)
            self._mark_error(str(exc))
        finally:
            if self._stop_event.is_set():
                self._set_current_cycle_id(None)
            detect_stop_event.set()
            try:
                frame_queue.put_nowait(None)
            except queue.Full:
                pass
            if rtsp_reader is not None:
                rtsp_reader.stop()
            if detect_thread is not None:
                detect_thread.join(timeout=2)
            video_recorder.close(delete_temp=True)
            self.video_source.release()
            self._shared_state = None
            if not errored and not self._stop_event.is_set():
                self.db.update_stream_status(self.stream_id, "stopped", last_error=None)
                self._publish({"type": "stream_stopped"})
