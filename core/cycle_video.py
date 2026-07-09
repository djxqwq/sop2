"""周期级异常视频录制。"""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import cv2

from core.config import AppConfig
from core.models import CycleResult, VideoRuntimeInfo


@dataclass
class CycleVideoMetadata:
    status: str
    path: Optional[str] = None
    size_bytes: Optional[int] = None
    duration_sec: Optional[float] = None
    error: Optional[str] = None


@dataclass
class QueuedVideoFrame:
    frame: object
    timestamp_sec: Optional[float]


class CycleVideoRecorder:
    """Write one temporary video per cycle and keep it only when needed."""

    def __init__(self, config: AppConfig):
        self.config = config
        self.active_cycle_id: Optional[str] = None
        self.writer: Optional[cv2.VideoWriter] = None
        self.temp_path: Optional[Path] = None
        self.final_path: Optional[Path] = None
        self.frame_count = 0
        self.fps = 0.0
        self.frame_size: tuple[int, int] = (0, 0)
        self.error: Optional[str] = None
        self.first_frame_time_sec: Optional[float] = None
        self.last_frame = None
        self.frame_queue: Optional[queue.Queue[Optional[QueuedVideoFrame]]] = None
        self.writer_thread: Optional[threading.Thread] = None
        self.worker_error: Optional[str] = None
        self.dropped_frame_count = 0
        self.ffmpeg_process: Optional[subprocess.Popen] = None
        self.recording_backend = "frames"

    @property
    def enabled(self) -> bool:
        return self.config.recording_enabled

    def is_recording(self, cycle_id: Optional[str] = None) -> bool:
        if self.active_cycle_id is None:
            return False
        if cycle_id is not None and self.active_cycle_id != cycle_id:
            return False
        return self.writer is not None or self.ffmpeg_process is not None

    def requires_frame_input(self) -> bool:
        return self.recording_backend == "frames"

    def start_cycle(
        self,
        cycle_id: str,
        stream_id: str,
        runtime: VideoRuntimeInfo,
    ) -> Optional[CycleVideoMetadata]:
        if not self.enabled:
            return None

        if self.is_recording(cycle_id):
            return None

        self.close(delete_temp=True)
        self.active_cycle_id = cycle_id
        self.frame_count = 0
        self.fps = runtime.fps
        self.frame_size = (runtime.width, runtime.height)
        self.error = None
        self.first_frame_time_sec = None
        self.last_frame = None
        self.frame_queue = None
        self.writer_thread = None
        self.worker_error = None
        self.dropped_frame_count = 0
        self.ffmpeg_process = None
        self.recording_backend = "frames"

        try:
            date_dir = datetime.now().strftime("%Y%m%d")
            safe_stream_id = self._safe_name(stream_id)
            output_dir = Path(self.config.recording_dir).expanduser() / safe_stream_id / date_dir
            output_dir.mkdir(parents=True, exist_ok=True)

            extension = self.config.recording_extension
            final_path = output_dir / f"{self._safe_name(cycle_id)}{extension}"
            temp_path = output_dir / f".{self._safe_name(cycle_id)}.part{extension}"

            if self._should_use_rtsp_copy():
                process = self._create_rtsp_copy_process(temp_path)
                if process is not None:
                    self.temp_path = temp_path
                    self.final_path = final_path
                    self.ffmpeg_process = process
                    self.recording_backend = "rtsp_copy"
                    return None

                if self.config.recording_mode == "rtsp_copy":
                    raise RuntimeError("recording.mode=rtsp_copy 需要服务器安装 ffmpeg")

            writer = self._create_writer(temp_path, runtime.fps, self.frame_size)
            if writer is None:
                raise RuntimeError(f"无法创建视频文件: {temp_path}")

            self.writer = writer
            self.temp_path = temp_path
            self.final_path = final_path
            self._start_writer_thread(runtime.fps)
        except Exception as exc:
            error = str(exc)
            self.close(delete_temp=True)
            self.active_cycle_id = cycle_id
            self.error = error
            return CycleVideoMetadata(status="failed", error=error)

        return None

    def write(self, frame, timestamp_sec: Optional[float] = None):
        if not self.requires_frame_input() or self.writer is None:
            return

        try:
            if self.worker_error:
                self.error = self.worker_error
                return
            if frame.shape[1] != self.frame_size[0] or frame.shape[0] != self.frame_size[1]:
                frame = cv2.resize(frame, self.frame_size)
            self._enqueue_frame(QueuedVideoFrame(frame.copy(), timestamp_sec))
        except Exception as exc:
            self.error = str(exc)

    def finish_cycle(self, cycle_result: CycleResult) -> Optional[CycleVideoMetadata]:
        if not self.enabled or self.active_cycle_id != cycle_result.cycle_id:
            return None

        keep_video = (not self.config.recording_only_fail) or (not cycle_result.passed)
        if self.recording_backend == "rtsp_copy":
            return self._finish_rtsp_copy_cycle(cycle_result, keep_video)

        self._stop_writer_thread()
        temp_path = self.temp_path
        final_path = self.final_path
        frame_count = self.frame_count
        fps = self.fps
        error = self.error or self.worker_error
        self._release_writer()

        try:
            if error:
                self._delete_file(temp_path)
                if keep_video:
                    return CycleVideoMetadata(status="failed", error=error)
                return CycleVideoMetadata(status="none")

            if temp_path is None or final_path is None or frame_count <= 0:
                self._delete_file(temp_path)
                if keep_video:
                    return CycleVideoMetadata(status="failed", error="周期视频未写入任何帧")
                return CycleVideoMetadata(status="none")

            if not keep_video:
                self._delete_file(temp_path)
                return CycleVideoMetadata(status="none")

            if final_path.exists():
                final_path.unlink()
            os.replace(temp_path, final_path)
            size_bytes = final_path.stat().st_size
            duration_sec = frame_count / fps if fps > 0 else None
            self._write_cycle_log(final_path, cycle_result, size_bytes, duration_sec)
            return CycleVideoMetadata(
                status="ready",
                path=str(final_path),
                size_bytes=size_bytes,
                duration_sec=duration_sec,
            )
        except Exception as exc:
            self._delete_file(temp_path)
            return CycleVideoMetadata(status="failed", error=str(exc))
        finally:
            self._reset_state()

    def close(self, delete_temp: bool = False):
        temp_path = self.temp_path
        self._stop_rtsp_copy_process()
        self._stop_writer_thread()
        self._release_writer()
        if delete_temp:
            self._delete_file(temp_path)
        self._reset_state()

    def _release_writer(self):
        if self.writer is not None:
            self.writer.release()
            self.writer = None

    def _reset_state(self):
        self.active_cycle_id = None
        self.temp_path = None
        self.final_path = None
        self.frame_count = 0
        self.fps = 0.0
        self.frame_size = (0, 0)
        self.error = None
        self.first_frame_time_sec = None
        self.last_frame = None
        self.frame_queue = None
        self.writer_thread = None
        self.worker_error = None
        self.dropped_frame_count = 0
        self.ffmpeg_process = None
        self.recording_backend = "frames"

    def _should_use_rtsp_copy(self) -> bool:
        if self.config.recording_mode == "frames":
            return False
        if self.config.input_type != "rtsp":
            return False
        return self.config.video_path.startswith("rtsp://")

    def _create_rtsp_copy_process(self, temp_path: Path) -> Optional[subprocess.Popen]:
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            return None

        return subprocess.Popen(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-rtsp_transport",
                "tcp",
                "-use_wallclock_as_timestamps",
                "1",
                "-i",
                self.config.video_path,
                "-an",
                "-c:v",
                "copy",
                "-avoid_negative_ts",
                "make_zero",
                "-movflags",
                "+faststart",
                str(temp_path),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _finish_rtsp_copy_cycle(
        self,
        cycle_result: CycleResult,
        keep_video: bool,
    ) -> Optional[CycleVideoMetadata]:
        temp_path = self.temp_path
        final_path = self.final_path
        stop_error = self._stop_rtsp_copy_process()

        try:
            if temp_path is None or final_path is None:
                if keep_video:
                    return CycleVideoMetadata(status="failed", error="RTSP 录制文件路径无效")
                return CycleVideoMetadata(status="none")

            file_ready = temp_path.exists() and temp_path.stat().st_size > 0
            if not file_ready:
                self._delete_file(temp_path)
                if keep_video:
                    return CycleVideoMetadata(
                        status="failed",
                        error=stop_error or "RTSP 录制未生成有效视频文件",
                    )
                return CycleVideoMetadata(status="none")

            if not keep_video:
                self._delete_file(temp_path)
                return CycleVideoMetadata(status="none")

            if final_path.exists():
                final_path.unlink()
            os.replace(temp_path, final_path)
            size_bytes = final_path.stat().st_size
            duration_sec = max(0.0, cycle_result.end_time_sec - cycle_result.start_time_sec)
            self._write_cycle_log(final_path, cycle_result, size_bytes, duration_sec)
            return CycleVideoMetadata(
                status="ready",
                path=str(final_path),
                size_bytes=size_bytes,
                duration_sec=duration_sec,
            )
        except Exception as exc:
            self._delete_file(temp_path)
            return CycleVideoMetadata(status="failed", error=str(exc))
        finally:
            self._reset_state()

    def _stop_rtsp_copy_process(self) -> Optional[str]:
        process = self.ffmpeg_process
        if process is None:
            return None

        error: Optional[str] = None
        try:
            if process.poll() is None:
                try:
                    if process.stdin is not None:
                        process.stdin.write(b"q\n")
                        process.stdin.flush()
                except (BrokenPipeError, OSError):
                    pass
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
            if process.returncode not in (0, None):
                error = f"ffmpeg 录制进程退出码: {process.returncode}"
        except Exception as exc:
            error = str(exc)
        finally:
            self.ffmpeg_process = None

        return error

    def _start_writer_thread(self, fps: float):
        queue_size = max(8, min(45, int(round(fps * 1.5))))
        self.frame_queue = queue.Queue(maxsize=queue_size)
        self.writer_thread = threading.Thread(
            target=self._writer_loop,
            name=f"cycle-video-{self.active_cycle_id}",
            daemon=True,
        )
        self.writer_thread.start()

    def _stop_writer_thread(self):
        thread = self.writer_thread
        frame_queue = self.frame_queue
        if thread is None or frame_queue is None:
            return

        while thread.is_alive():
            try:
                frame_queue.put(None, timeout=0.2)
                break
            except queue.Full:
                continue
        thread.join()
        self.writer_thread = None
        self.frame_queue = None

    def _enqueue_frame(self, item: QueuedVideoFrame):
        frame_queue = self.frame_queue
        if frame_queue is None:
            self._write_timed_frame(item.frame, item.timestamp_sec)
            return

        try:
            frame_queue.put_nowait(item)
            return
        except queue.Full:
            pass

        try:
            frame_queue.get_nowait()
            frame_queue.task_done()
            self.dropped_frame_count += 1
        except queue.Empty:
            pass

        try:
            frame_queue.put_nowait(item)
        except queue.Full:
            self.dropped_frame_count += 1

    def _writer_loop(self):
        frame_queue = self.frame_queue
        if frame_queue is None:
            return

        try:
            while True:
                item = frame_queue.get()
                try:
                    if item is None:
                        return
                    self._write_timed_frame(item.frame, item.timestamp_sec)
                finally:
                    frame_queue.task_done()
        except Exception as exc:
            self.worker_error = str(exc)
            self._drain_writer_queue(frame_queue)

    @staticmethod
    def _drain_writer_queue(frame_queue: queue.Queue[Optional[QueuedVideoFrame]]):
        while True:
            try:
                frame_queue.get_nowait()
                frame_queue.task_done()
            except queue.Empty:
                return

    def _write_raw_frame(self, frame):
        if self.writer is None:
            return
        self.writer.write(frame)
        self.frame_count += 1
        self.last_frame = frame.copy()

    def _write_timed_frame(self, frame, timestamp_sec: Optional[float]):
        if timestamp_sec is None or self.fps <= 0:
            self._write_raw_frame(frame)
            return

        if self.first_frame_time_sec is None:
            self.first_frame_time_sec = timestamp_sec
            self._write_raw_frame(frame)
            return

        elapsed = max(0.0, timestamp_sec - self.first_frame_time_sec)
        target_frame_count = int(round(elapsed * self.fps)) + 1
        missing_frames = target_frame_count - self.frame_count
        if missing_frames <= 0:
            # Keep real-time video duration when the source temporarily delivers
            # frames faster than the target CFR timeline.
            self.last_frame = frame.copy()
            return

        max_padding_frames = max(1, int(round(self.fps * 2.0)))
        if missing_frames > max_padding_frames + 1:
            missing_frames = max_padding_frames + 1
            self.first_frame_time_sec = timestamp_sec - (
                (self.frame_count + missing_frames - 1) / self.fps
            )

        padding_frame = self.last_frame if self.last_frame is not None else frame
        for _ in range(missing_frames - 1):
            self._write_raw_frame(padding_frame)
        self._write_raw_frame(frame)

    @staticmethod
    def _safe_name(value: str) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("._")
        return cleaned or "unknown"

    def _create_writer(
        self,
        path: Path,
        fps: float,
        frame_size: tuple[int, int],
    ) -> Optional[cv2.VideoWriter]:
        for codec in self._codec_candidates():
            fourcc = cv2.VideoWriter_fourcc(*codec)
            writer = cv2.VideoWriter(str(path), fourcc, fps, frame_size)
            if writer.isOpened():
                return writer
            writer.release()
        return None

    def _codec_candidates(self) -> list[str]:
        configured = self.config.recording_codec
        candidates = [configured]
        for fallback in ("avc1", "H264", "mp4v"):
            if fallback not in candidates:
                candidates.append(fallback)
        return candidates

    def _write_cycle_log(
        self,
        video_path: Path,
        cycle_result: CycleResult,
        size_bytes: Optional[int],
        duration_sec: Optional[float],
    ):
        log_path = video_path.with_suffix(".log")
        issues = cycle_result.issues or []
        lines = [
            f"cycle_id: {cycle_result.cycle_id}",
            f"status: {'PASS' if cycle_result.passed else 'FAIL'}",
            f"start_time_sec: {cycle_result.start_time_sec:.2f}",
            f"end_time_sec: {cycle_result.end_time_sec:.2f}",
            f"duration_sec: {duration_sec:.2f}" if duration_sec is not None else "duration_sec: -",
            f"video_path: {video_path}",
            f"video_size_bytes: {size_bytes}" if size_bytes is not None else "video_size_bytes: -",
            f"wash_count: {cycle_result.wash_count}/{self.config.required_wash_count}+",
            "issues:",
        ]
        if issues:
            lines.extend(f"- {issue}" for issue in issues)
        else:
            lines.append("-")

        lines.append("steps:")
        if cycle_result.step_records:
            for record in cycle_result.step_records:
                line = f"- [{record.timestamp:.2f}s] {record.step_name}"
                if record.wash_index is not None:
                    line += f" (wash_index={record.wash_index})"
                if record.anomaly:
                    line += f" anomaly={record.anomaly}"
                lines.append(line)
        else:
            lines.append("-")

        try:
            log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _delete_file(path: Optional[Path]):
        if path is None:
            return
        try:
            if path.exists():
                path.unlink()
        except OSError:
            pass
