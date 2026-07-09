"""周期与统计数据 REST API。"""

from __future__ import annotations

import csv
import io
import shutil
import subprocess
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel

router = APIRouter(prefix="/api")

BROWSER_VIDEO_SUFFIX = ".browser.mp4"
VIDEO_DELETED_MESSAGE = "异常视频文件已被手动删除或移动。"
_transcode_locks: dict[Path, threading.Lock] = {}
_transcode_locks_guard = threading.Lock()
VIDEO_CHUNK_SIZE = 1024 * 1024


class CycleFeedbackPayload(BaseModel):
    verdict: Literal["correct", "incorrect", "uncertain", "unsupported"]
    note: Optional[str] = None


class CycleStepFeedbackPayload(BaseModel):
    content: Optional[str] = None


def _get_transcode_lock(cache_path: Path) -> threading.Lock:
    with _transcode_locks_guard:
        lock = _transcode_locks.get(cache_path)
        if lock is None:
            lock = threading.Lock()
            _transcode_locks[cache_path] = lock
        return lock


def _browser_video_cache_path(video_path: Path) -> Path:
    return video_path.with_name(f"{video_path.stem}{BROWSER_VIDEO_SUFFIX}")


def _is_cache_current(cache_path: Path, source_path: Path) -> bool:
    return (
        cache_path.exists()
        and cache_path.is_file()
        and cache_path.stat().st_mtime >= source_path.stat().st_mtime
    )


def _probe_video_codec(video_path: Path) -> str | None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        return None

    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=codec_name",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return (result.stdout.strip().splitlines() or [""])[0].lower() or None


def _is_browser_playable_mp4(video_path: Path) -> bool:
    if video_path.suffix.lower() != ".mp4":
        return False

    codec = _probe_video_codec(video_path)
    if codec is None:
        return video_path.name.endswith(BROWSER_VIDEO_SUFFIX)
    return codec == "h264"


def _transcode_browser_mp4(source_path: Path, target_path: Path) -> str | None:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        return "服务器未安装 ffmpeg，无法生成浏览器可播放的视频。"

    temp_path = target_path.with_name(
        f".{target_path.stem}.{uuid.uuid4().hex}.tmp{target_path.suffix}"
    )
    if temp_path.exists():
        temp_path.unlink()

    try:
        result = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-i",
                str(source_path),
                "-an",
                "-vf",
                "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-pix_fmt",
                "yuv420p",
                "-tag:v",
                "avc1",
                "-movflags",
                "+faststart",
                str(temp_path),
            ],
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        if temp_path.exists():
            temp_path.unlink()
        return "ffmpeg 转码异常或超时。"
    if result.returncode != 0:
        if temp_path.exists():
            temp_path.unlink()
        stderr = result.stderr.strip().splitlines()
        reason = stderr[-1] if stderr else "未知错误"
        return f"ffmpeg 转码失败: {reason}"

    temp_path.replace(target_path)
    return None


def _resolve_browser_video_path(video_path: Path) -> Path:
    if _is_browser_playable_mp4(video_path):
        return video_path

    cache_path = _browser_video_cache_path(video_path)
    if _is_cache_current(cache_path, video_path) and _is_browser_playable_mp4(cache_path):
        return cache_path

    if shutil.which("ffmpeg") is None:
        codec = _probe_video_codec(video_path)
        if video_path.suffix.lower() == ".mp4" and codec is None:
            return video_path
        raise HTTPException(
            status_code=503,
            detail="异常视频需要转码后才能播放，但服务器未安装 ffmpeg。",
        )

    lock = _get_transcode_lock(cache_path)
    with lock:
        if _is_cache_current(cache_path, video_path) and _is_browser_playable_mp4(cache_path):
            return cache_path

        error = _transcode_browser_mp4(video_path, cache_path)
        if error is None:
            return cache_path

    raise HTTPException(
        status_code=503,
        detail=f"异常视频需要转码后才能播放，但转码失败：{error}",
    )


def _parse_range_header(range_header: str, file_size: int) -> tuple[int, int] | None:
    unit, separator, value = range_header.strip().partition("=")
    if unit.lower() != "bytes" or separator != "=" or "," in value:
        return None

    start_text, dash, end_text = value.partition("-")
    if dash != "-":
        return None

    if not start_text and not end_text:
        return None

    try:
        if start_text:
            start = int(start_text)
            end = int(end_text) if end_text else file_size - 1
        else:
            suffix_length = int(end_text)
            if suffix_length <= 0:
                return None
            start = max(file_size - suffix_length, 0)
            end = file_size - 1
    except ValueError:
        return None

    if start < 0 or start >= file_size or end < start:
        return None
    return start, min(end, file_size - 1)


def _iter_file_range(path: Path, start: int, end: int):
    with path.open("rb") as fp:
        fp.seek(start)
        remaining = end - start + 1
        while remaining > 0:
            chunk = fp.read(min(VIDEO_CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


def _video_file_response(request: Request, video_path: Path):
    file_size = video_path.stat().st_size
    range_header = request.headers.get("range")
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Disposition": f'inline; filename="{video_path.name}"',
    }
    if not range_header:
        return FileResponse(
            str(video_path),
            media_type="video/mp4",
            filename=video_path.name,
            headers=headers,
            content_disposition_type="inline",
        )

    parsed_range = _parse_range_header(range_header, file_size)
    if parsed_range is None:
        return Response(
            status_code=416,
            headers={
                "Accept-Ranges": "bytes",
                "Content-Range": f"bytes */{file_size}",
            },
        )

    start, end = parsed_range
    content_length = end - start + 1
    headers.update(
        {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(content_length),
        }
    )
    return StreamingResponse(
        _iter_file_range(video_path, start, end),
        status_code=206,
        media_type="video/mp4",
        headers=headers,
    )


def _is_allowed_video_path(video_path: Path, recording_root: Path) -> bool:
    try:
        return video_path.is_relative_to(recording_root)
    except ValueError:
        return False


def _attach_video_file_state(cycle: dict, recording_root: Path) -> dict:
    if cycle.get("video_status") != "ready" or not cycle.get("video_path"):
        return cycle

    video_path = Path(str(cycle["video_path"])).expanduser().resolve()
    if not _is_allowed_video_path(video_path, recording_root):
        cycle["video_status"] = "failed"
        cycle["video_error"] = "异常视频路径不在允许的录制目录内。"
        return cycle

    if not video_path.exists() or not video_path.is_file():
        cycle["video_status"] = "deleted"
        cycle["video_error"] = VIDEO_DELETED_MESSAGE
    return cycle


def _attach_video_file_states(cycles: list[dict], recording_root: Path) -> list[dict]:
    return [_attach_video_file_state(cycle, recording_root) for cycle in cycles]


def _clean_feedback_note(note: str | None) -> str | None:
    if note is None:
        return None

    cleaned = note.strip()
    if not cleaned:
        return None
    if len(cleaned) > 1000:
        raise HTTPException(status_code=422, detail="反馈备注不能超过 1000 个字符")
    return cleaned


def _clean_step_feedback_content(content: str | None) -> str | None:
    if content is None:
        return None

    cleaned = content.strip()
    if not cleaned:
        return None
    if len(cleaned) > 1000:
        raise HTTPException(status_code=422, detail="步骤反馈不能超过 1000 个字符")
    return cleaned


def _build_cycle_detail(request: Request, cycle_id: str) -> dict:
    db = request.app.state.db
    cycle = db.get_cycle(cycle_id)
    if cycle is None:
        raise HTTPException(status_code=404, detail="Cycle not found")

    steps = db.get_steps(cycle_id)
    state_events = db.get_cycle_state_events(cycle_id)
    recording_root = Path(request.app.state.recording_root).expanduser().resolve()
    cycle = _attach_video_file_state(cycle, recording_root)
    cycle["steps"] = steps
    cycle["state_events"] = state_events
    return cycle


def _parse_feedback_filter(value: str) -> bool | None:
    if value == "feedback":
        return True
    if value == "none":
        return False
    return None


def _parse_feedback_verdict_filter(value: str) -> str | None:
    if not value:
        return None
    if value in {"correct", "incorrect", "uncertain", "unsupported"}:
        return value
    raise HTTPException(status_code=422, detail="核查结果筛选值不正确")


def _parse_created_date_filter(value: str) -> str | None:
    if not value:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期格式必须为 YYYY-MM-DD") from exc
    return value


@router.get("/cycles")
async def list_cycles(
    request: Request,
    stream_id: str = "",
    status: str = "",
    feedback: str = "",
    feedback_verdict: str = "",
    created_date: str = "",
    limit: int = Query(default=50, le=200),
    offset: int = 0,
):
    db = request.app.state.db
    has_feedback = _parse_feedback_filter(feedback)
    feedback_verdict_filter = _parse_feedback_verdict_filter(feedback_verdict)
    created_date_filter = _parse_created_date_filter(created_date)
    cycles = db.get_cycles(
        stream_id=stream_id or None,
        status=status or None,
        has_feedback=has_feedback,
        feedback_verdict=feedback_verdict_filter,
        created_date=created_date_filter,
        limit=limit,
        offset=offset,
    )
    total = db.get_cycle_count(
        stream_id=stream_id or None,
        status=status or None,
        has_feedback=has_feedback,
        feedback_verdict=feedback_verdict_filter,
        created_date=created_date_filter,
    )
    recording_root = Path(request.app.state.recording_root).expanduser().resolve()
    cycles = _attach_video_file_states(cycles, recording_root)
    feedback_flags = db.get_cycle_feedback_flags([str(cycle["id"]) for cycle in cycles])
    for cycle in cycles:
        cycle["has_feedback"] = feedback_flags.get(str(cycle["id"]), False)
    return {"cycles": cycles, "total": total, "limit": limit, "offset": offset}


def _cycle_video_url(request: Request, cycle: dict) -> str:
    if cycle.get("video_status") != "ready" or not cycle.get("video_path"):
        return ""
    return str(request.url_for("get_cycle_video", cycle_id=str(cycle.get("id", ""))))


@router.get("/cycles/export")
async def export_cycles(
    request: Request,
    feedback: str = "",
    feedback_verdict: str = "",
    created_date: str = "",
):
    db = request.app.state.db
    has_feedback = _parse_feedback_filter(feedback)
    feedback_verdict_filter = _parse_feedback_verdict_filter(feedback_verdict)
    created_date_filter = _parse_created_date_filter(created_date)

    cycles = db.get_cycles(
        status="fail",
        has_feedback=has_feedback,
        feedback_verdict=feedback_verdict_filter,
        created_date=created_date_filter,
        limit=100000,
        offset=0,
    )
    recording_root = Path(request.app.state.recording_root).expanduser().resolve()
    cycles = _attach_video_file_states(cycles, recording_root)

    buffer = io.StringIO()
    buffer.write("\ufeff")
    writer = csv.writer(buffer)
    writer.writerow(["流程id", "视频链接", "备注"])
    for cycle in cycles:
        writer.writerow(
            [
                str(cycle.get("id", "")),
                _cycle_video_url(request, cycle),
                cycle.get("feedback_note") or "",
            ]
        )

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"异常管理_{timestamp}.csv"
    ascii_filename = f"anomaly_cycles_{timestamp}.csv"
    content_disposition = (
        f'attachment; filename="{ascii_filename}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": content_disposition},
    )


@router.get("/cycles/{cycle_id}")
async def get_cycle(request: Request, cycle_id: str):
    return _build_cycle_detail(request, cycle_id)


@router.patch("/cycles/{cycle_id}/feedback")
async def update_cycle_feedback(
    request: Request,
    cycle_id: str,
    payload: CycleFeedbackPayload,
):
    db = request.app.state.db
    if db.get_cycle(cycle_id) is None:
        raise HTTPException(status_code=404, detail="Cycle not found")

    cleaned_note = _clean_feedback_note(payload.note)
    if payload.verdict in {"incorrect", "uncertain"} and not cleaned_note:
        raise HTTPException(
            status_code=422,
            detail="核查结果为「检测错误」或「无法判断」时，反馈备注必填",
        )

    db.update_cycle_feedback(
        cycle_id=cycle_id,
        feedback_verdict=payload.verdict,
        feedback_note=cleaned_note,
    )
    return _build_cycle_detail(request, cycle_id)


@router.patch("/cycles/{cycle_id}/steps/{step_id}/feedback")
async def update_cycle_step_feedback(
    request: Request,
    cycle_id: str,
    step_id: int,
    payload: CycleStepFeedbackPayload,
):
    db = request.app.state.db
    if db.get_cycle(cycle_id) is None:
        raise HTTPException(status_code=404, detail="Cycle not found")

    step = db.update_step_feedback(
        cycle_id=cycle_id,
        step_id=step_id,
        feedback_content=_clean_step_feedback_content(payload.content),
    )
    if step is None:
        raise HTTPException(status_code=404, detail="Cycle step not found")
    return step


@router.get("/cycles/{cycle_id}/steps")
async def get_cycle_steps(request: Request, cycle_id: str):
    db = request.app.state.db
    return db.get_steps(cycle_id)


@router.get("/cycles/{cycle_id}/state-events")
async def get_cycle_state_events(request: Request, cycle_id: str):
    db = request.app.state.db
    if db.get_cycle(cycle_id) is None:
        raise HTTPException(status_code=404, detail="Cycle not found")
    return db.get_cycle_state_events(cycle_id)


@router.get("/cycles/{cycle_id}/video")
def get_cycle_video(request: Request, cycle_id: str):
    db = request.app.state.db
    cycle = db.get_cycle(cycle_id)
    if cycle is None:
        raise HTTPException(status_code=404, detail="Cycle not found")

    if cycle.get("video_status") != "ready" or not cycle.get("video_path"):
        raise HTTPException(status_code=404, detail="Cycle video not available")

    recording_root = Path(request.app.state.recording_root).expanduser().resolve()
    video_path = Path(str(cycle["video_path"])).expanduser().resolve()
    if not _is_allowed_video_path(video_path, recording_root):
        raise HTTPException(status_code=403, detail="Cycle video path is not allowed")
    if not video_path.exists() or not video_path.is_file():
        raise HTTPException(status_code=410, detail=VIDEO_DELETED_MESSAGE)

    response_path = _resolve_browser_video_path(video_path)
    return _video_file_response(request, response_path)


@router.get("/stats")
async def get_stats(request: Request):
    db = request.app.state.db
    return db.get_stats()


class BatchDeleteRequest(BaseModel):
    cycle_ids: list[str]


@router.post("/cycles/batch-delete")
async def batch_delete_cycles(request: Request, payload: BatchDeleteRequest):
    """批量删除指定的 cycles 及其关联的 steps、state_events"""
    db = request.app.state.db
    if not payload.cycle_ids:
        return {"deleted": 0, "message": "未选择任何记录"}

    deleted_count = db.batch_delete_cycles(payload.cycle_ids)
    return {"deleted": deleted_count, "message": f"已删除 {deleted_count} 条记录"}


@router.post("/cycles/clear-state-events")
async def clear_state_events(request: Request, stream_id: Optional[str] = None):
    """清空日志（state_events），可按 stream_id 过滤"""
    db = request.app.state.db
    deleted_count = db.clear_state_events(stream_id=stream_id)
    return {"deleted": deleted_count, "message": f"已清空 {deleted_count} 条日志"}
