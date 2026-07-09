"""流管理 REST API。"""

import asyncio
import time
from collections import deque
from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel

from core.config import DEFAULT_SCENARIO_ID
from core.scenarios.registry import get_scenario, list_scenarios

router = APIRouter(prefix="/api")

MJPEG_BOUNDARY = "frame"
DEFAULT_LIVE_STREAM_FPS = 25.0
MAX_LIVE_STREAM_FPS = 30.0
DEFAULT_LIVE_STREAM_DELAY_MS = 800


class StreamUpdate(BaseModel):
    name: str
    scenario_id: str = DEFAULT_SCENARIO_ID
    process_name: str = ""
    algorithm_model: str = ""
    location: str = ""
    url: str
    fps: Optional[float] = None
    width: Optional[int] = None
    height: Optional[int] = None


def _clean_text(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail=f"{field_name} 不能为空")
    return cleaned


def _validate_positive_number(value: Optional[float], field_name: str) -> Optional[float]:
    if value is None:
        return None
    if value <= 0:
        raise HTTPException(status_code=422, detail=f"{field_name} 必须大于 0")
    return value


def _validate_positive_int(value: Optional[int], field_name: str) -> Optional[int]:
    if value is None:
        return None
    if value <= 0:
        raise HTTPException(status_code=422, detail=f"{field_name} 必须大于 0")
    return value


def _get_stream_manager(request: Request):
    stream_manager = getattr(request.app.state, "stream_manager", None)
    if stream_manager is None:
        detail = "实时检测服务未初始化"
        error = getattr(request.app.state, "stream_manager_error", None)
        if error:
            detail = f"{detail}: {error}"
        raise HTTPException(status_code=503, detail=detail)
    return stream_manager


@router.get("/streams")
async def list_streams(request: Request):
    db = request.app.state.db
    return db.get_streams()


@router.get("/scenarios")
async def list_detection_scenarios():
    return [
        {"id": scenario.id, "display_name": scenario.display_name}
        for scenario in list_scenarios()
    ]


@router.get("/runtime-config")
async def get_runtime_config(request: Request):
    return {
        "input_type": getattr(request.app.state, "input_type", "file"),
        "input_source": getattr(request.app.state, "input_source", ""),
    }


@router.get("/streams/{stream_id}")
async def get_stream(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        return {"error": "Stream not found"}
    return stream


@router.get("/streams/{stream_id}/live-state")
async def get_stream_live_state(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)
    return {
        "current_cycle_id": stream_manager.get_current_cycle_id(stream_id),
    }


@router.patch("/streams/{stream_id}")
async def update_stream(request: Request, stream_id: str, payload: StreamUpdate):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    name = _clean_text(payload.name, "摄像头名称")
    scenario_id = _clean_text(payload.scenario_id or DEFAULT_SCENARIO_ID, "检测场景")
    try:
        get_scenario(scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    process_name = payload.process_name.strip()
    algorithm_model = payload.algorithm_model.strip()
    location = payload.location.strip()
    url = _clean_text(payload.url, "视频源")
    fps = _validate_positive_number(payload.fps, "FPS")
    width = _validate_positive_int(payload.width, "分辨率宽度")
    height = _validate_positive_int(payload.height, "分辨率高度")
    if (width is None) != (height is None):
        raise HTTPException(status_code=422, detail="分辨率宽度和高度需要同时填写")

    db.update_stream(
        stream_id=stream_id,
        name=name,
        url=url,
        scenario_id=scenario_id,
        process_name=process_name,
        algorithm_model=algorithm_model,
        location=location,
        fps=fps,
        width=width,
        height=height,
    )

    for stream_config in getattr(request.app.state, "streams_config", []):
        if stream_config.get("id") == stream_id:
            stream_config.update(
                {
                    "name": name,
                    "url": url,
                    "scenario_id": scenario_id,
                    "process_name": process_name,
                    "algorithm_model": algorithm_model,
                    "location": location,
                    "fps": fps,
                    "width": width,
                    "height": height,
                }
            )
            break

    return db.get_stream(stream_id)


@router.get("/streams/{stream_id}/frame")
async def get_stream_frame(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)

    frame = stream_manager.get_latest_frame(stream_id)
    if frame is None:
        raise HTTPException(status_code=404, detail="暂无实时画面")
    return Response(content=frame, media_type="image/jpeg")


@router.get("/streams/{stream_id}/frame-stream")
async def stream_frame_stream(
    request: Request,
    stream_id: str,
    fps: float = Query(DEFAULT_LIVE_STREAM_FPS, ge=1.0, le=MAX_LIVE_STREAM_FPS),
    delay_ms: int = Query(DEFAULT_LIVE_STREAM_DELAY_MS, ge=0, le=3000),
):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)
    frame_interval_sec = 1.0 / fps
    delay_sec = delay_ms / 1000.0

    async def generate():
        frame_buffer: deque[tuple[float, bytes]] = deque()
        last_payload: Optional[bytes] = None

        while not await request.is_disconnected():
            frame = await asyncio.to_thread(stream_manager.get_latest_frame, stream_id)
            now = time.monotonic()
            if frame is not None:
                frame_buffer.append((now, frame))

                min_keep_sec = max(delay_sec + 2.0, 2.0)
                while len(frame_buffer) > 1 and frame_buffer[0][0] < now - min_keep_sec:
                    frame_buffer.popleft()

            target_time = now - delay_sec
            while len(frame_buffer) > 1 and frame_buffer[1][0] <= target_time:
                frame_buffer.popleft()

            payload = None
            if frame_buffer and (delay_sec == 0 or frame_buffer[0][0] <= target_time):
                payload = frame_buffer[0][1]
            elif last_payload is not None:
                payload = last_payload

            if payload is not None:
                last_payload = payload
                yield (
                    f"--{MJPEG_BOUNDARY}\r\n"
                    "Content-Type: image/jpeg\r\n"
                    "Cache-Control: no-store\r\n"
                    f"Content-Length: {len(payload)}\r\n"
                    "\r\n"
                ).encode("ascii") + payload + b"\r\n"

            await asyncio.sleep(frame_interval_sec)

    return StreamingResponse(
        generate(),
        media_type=f"multipart/x-mixed-replace; boundary={MJPEG_BOUNDARY}",
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/streams/{stream_id}/start")
async def start_stream(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)

    try:
        stream_manager.start_stream(stream_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.update_stream_status(stream_id, "error", last_error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return db.get_stream(stream_id)


@router.post("/streams/{stream_id}/stop")
async def stop_stream(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)

    stream_manager.stop_stream(stream_id)
    return db.get_stream(stream_id)


@router.post("/streams/{stream_id}/restart")
async def restart_stream(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)

    try:
        stream_manager.restart_stream(stream_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.update_stream_status(stream_id, "error", last_error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return db.get_stream(stream_id)


@router.post("/streams/{stream_id}/pause")
async def pause_stream(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)
    success = stream_manager.pause_stream(stream_id)
    return {"success": success, "paused": success}


@router.post("/streams/{stream_id}/resume")
async def resume_stream(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)
    success = stream_manager.resume_stream(stream_id)
    return {"success": success, "paused": not success}


@router.post("/streams/{stream_id}/seek")
async def seek_stream(request: Request, stream_id: str, seconds: float = Query(..., ge=0)):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)
    success = stream_manager.seek_stream(stream_id, seconds)
    return {"success": success, "current_sec": seconds}


@router.get("/streams/{stream_id}/progress")
async def get_stream_progress(request: Request, stream_id: str):
    db = request.app.state.db
    stream = db.get_stream(stream_id)
    if stream is None:
        raise HTTPException(status_code=404, detail="Stream not found")

    stream_manager = _get_stream_manager(request)
    progress = stream_manager.get_stream_progress(stream_id)
    if progress is None:
        return {"current_sec": 0, "total_sec": 0, "current_frame": 0, "total_frames": 0, "paused": False}
    return progress
