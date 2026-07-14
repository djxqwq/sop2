"""视频文件管理 REST API。"""

from __future__ import annotations

import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import cv2
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

router = APIRouter(prefix="/api/videos")

# 配置
UPLOAD_FOLDER = Path("uploads")
RESULT_FOLDER = Path("results")
MAX_UPLOAD_AGE_HOURS = 5
MAX_TOTAL_SIZE_GB = 50
ALLOWED_EXTENSIONS = {"mp4", "avi", "mov", "mkv", "wmv", "flv"}

UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)
RESULT_FOLDER.mkdir(parents=True, exist_ok=True)


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def cleanup_old_files():
    current_time = time.time()
    max_age_seconds = MAX_UPLOAD_AGE_HOURS * 3600
    cleaned_count = 0
    cleaned_size = 0
    for file_path in UPLOAD_FOLDER.glob("*"):
        if file_path.is_file():
            file_age = current_time - os.path.getmtime(file_path)
            if file_age > max_age_seconds:
                file_size = file_path.stat().st_size
                try:
                    file_path.unlink()
                    cleaned_count += 1
                    cleaned_size += file_size
                    print(f"清理过期文件: {file_path.name}")
                except Exception as e:
                    print(f"清理文件失败: {file_path.name}, 错误: {e}")
    if cleaned_count > 0:
        print(f"已清理 {cleaned_count} 个过期文件，释放 {cleaned_size / (1024**3):.2f} GB 空间")
    total_size = sum(f.stat().st_size for f in UPLOAD_FOLDER.glob("*") if f.is_file())
    max_size_bytes = MAX_TOTAL_SIZE_GB * 1024**3
    if total_size > max_size_bytes:
        print("上传目录总大小超过限制，开始清理...")
        files_with_time = [(f, os.path.getmtime(f)) for f in UPLOAD_FOLDER.glob("*") if f.is_file()]
        files_with_time.sort(key=lambda x: x[1])
        while total_size > max_size_bytes and files_with_time:
            file_path, _ = files_with_time.pop(0)
            file_size = file_path.stat().st_size
            try:
                file_path.unlink()
                total_size -= file_size
                print(f"清理文件以释放空间: {file_path.name}")
            except Exception as e:
                print(f"清理文件失败: {file_path.name}, 错误: {e}")


class VideoInfo(BaseModel):
    id: str
    filename: str
    path: str
    size: int
    duration: Optional[float] = None
    uploaded_at: str
    stream_id: Optional[str] = None
    stream_status: Optional[str] = None


class VideoListResponse(BaseModel):
    videos: List[VideoInfo]
    total: int


class UploadResponse(BaseModel):
    success: bool
    video_id: Optional[str] = None
    filename: Optional[str] = None
    path: Optional[str] = None
    duration: Optional[float] = None
    error: Optional[str] = None


def _find_video_path(video_id: str) -> Optional[Path]:
    for file_path in UPLOAD_FOLDER.glob("*"):
        if file_path.stem == video_id and file_path.is_file():
            return file_path
    return None


def _get_video_duration(filepath: Path) -> Optional[float]:
    try:
        cap = cv2.VideoCapture(str(filepath))
        if cap.isOpened():
            fps = cap.get(cv2.CAP_PROP_FPS)
            frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            if fps > 0 and frame_count > 0:
                return frame_count / fps
            cap.release()
    except Exception:
        pass
    return None


def _find_stream_for_video(db, video_path: str) -> Optional[dict]:
    """查找数据库中是否有对应此视频文件的 stream"""
    streams = db.get_streams()
    for s in streams:
        if str(s.get("url") or "").strip() == video_path:
            return s
    return None


@router.get("", response_model=VideoListResponse)
async def list_videos(request: Request):
    """获取已上传的视频列表（含检测状态）"""
    db = request.app.state.db
    videos = []
    for file_path in UPLOAD_FOLDER.glob("*"):
        if file_path.is_file() and allowed_file(file_path.name):
            stat = file_path.stat()
            video_path_str = str(file_path)
            stream = _find_stream_for_video(db, video_path_str)
            videos.append(
                VideoInfo(
                    id=file_path.stem,
                    filename=file_path.name,
                    path=video_path_str,
                    size=stat.st_size,
                    duration=_get_video_duration(file_path),
                    uploaded_at=datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    stream_id=stream["id"] if stream else None,
                    stream_status=stream["status"] if stream else None,
                )
            )
    videos.sort(key=lambda x: x.uploaded_at, reverse=True)
    return VideoListResponse(videos=videos, total=len(videos))


@router.post("/upload", response_model=UploadResponse)
async def upload_video(request: Request, files: List[UploadFile] = File(...)):
    """上传视频文件（支持多文件）"""
    if not files:
        return UploadResponse(success=False, error="没有选择文件")

    uploaded_videos = []
    db = request.app.state.db
    
    for file in files:
        if not file.filename:
            continue
        if not allowed_file(file.filename):
            return UploadResponse(success=False, error=f"不支持的文件格式: {file.filename}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        unique_filename = f"{timestamp}_{file.filename}"
        filepath = UPLOAD_FOLDER / unique_filename
        try:
            with open(filepath, "wb") as f:
                shutil.copyfileobj(file.file, f)
        except Exception as e:
            return UploadResponse(success=False, error=f"保存文件失败: {e}")
        
        video_path_str = str(filepath)
        
        fps = None
        width = None
        height = None
        try:
            cap = cv2.VideoCapture(video_path_str)
            if cap.isOpened():
                raw_fps = cap.get(cv2.CAP_PROP_FPS)
                raw_w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
                raw_h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
                if raw_fps > 0:
                    fps = raw_fps
                if raw_w > 0:
                    width = int(raw_w)
                if raw_h > 0:
                    height = int(raw_h)
                cap.release()
        except Exception:
            pass
        
        from core.config import DEFAULT_SCENARIO_ID
        from server.stream_identity import make_stream_id
        
        stream_def = {
            "name": unique_filename,
            "url": video_path_str,
            "scenario_id": DEFAULT_SCENARIO_ID,
            "process_name": "",
            "algorithm_model": "",
            "location": "",
            "enabled": True,
        }
        stream_id = make_stream_id(stream_def)
        
        db.create_stream_if_not_exists(
            stream_id=stream_id,
            name=unique_filename,
            url=video_path_str,
            scenario_id=DEFAULT_SCENARIO_ID,
            enabled=True,
            fps=fps,
            width=width,
            height=height,
        )

        uploaded_videos.append({
            "video_id": filepath.stem,
            "filename": unique_filename,
            "path": video_path_str,
            "stream_id": stream_id,
        })

    if not uploaded_videos:
        return UploadResponse(success=False, error="没有成功上传任何文件")

    first = uploaded_videos[0]
    return UploadResponse(
        success=True,
        video_id=first["video_id"],
        filename=first["filename"],
        path=first["path"],
    )


@router.get("/{video_id}")
async def get_video(request: Request, video_id: str):
    db = request.app.state.db
    file_path = _find_video_path(video_id)
    if not file_path:
        raise HTTPException(status_code=404, detail="视频不存在")
    video_path_str = str(file_path)
    stream = _find_stream_for_video(db, video_path_str)
    return VideoInfo(
        id=file_path.stem,
        filename=file_path.name,
        path=video_path_str,
        size=file_path.stat().st_size,
        duration=_get_video_duration(file_path),
        uploaded_at=datetime.fromtimestamp(file_path.stat().st_mtime).isoformat(),
        stream_id=stream["id"] if stream else None,
        stream_status=stream["status"] if stream else None,
    )


@router.get("/{video_id}/play")
async def play_video(video_id: str):
    file_path = _find_video_path(video_id)
    if not file_path:
        raise HTTPException(status_code=404, detail="视频不存在")
    return FileResponse(
        str(file_path),
        media_type="video/mp4",
        headers={"Accept-Ranges": "bytes"},
    )


@router.post("/{video_id}/start-detect")
async def start_detect(request: Request, video_id: str):
    """为上传的视频创建 stream 并启动后台检测（支持重复检测）"""
    file_path = _find_video_path(video_id)
    if not file_path:
        raise HTTPException(status_code=404, detail="视频不存在")

    video_path_str = str(file_path)
    video_name = file_path.name

    db = request.app.state.db

    stream_manager = getattr(request.app.state, "stream_manager", None)
    if stream_manager is None:
        raise HTTPException(status_code=503, detail="检测服务未初始化，请检查模型文件是否存在")

    # 检查是否已有对应 stream
    existing = _find_stream_for_video(db, video_path_str)
    if existing:
        stream_id = existing["id"]
        # 如果已经在运行，先停止再重新启动
        if existing["status"] == "running":
            stream_manager.stop_stream(stream_id)
    else:
        # 创建新的 stream 记录
        from core.config import DEFAULT_SCENARIO_ID
        from server.stream_identity import make_stream_id

        fps = None
        width = None
        height = None
        try:
            cap = cv2.VideoCapture(video_path_str)
            if cap.isOpened():
                raw_fps = cap.get(cv2.CAP_PROP_FPS)
                raw_w = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
                raw_h = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
                if raw_fps > 0:
                    fps = raw_fps
                if raw_w > 0:
                    width = int(raw_w)
                if raw_h > 0:
                    height = int(raw_h)
                cap.release()
        except Exception:
            pass

        stream_def = {
            "name": video_name,
            "url": video_path_str,
            "scenario_id": DEFAULT_SCENARIO_ID,
            "process_name": "",
            "algorithm_model": "",
            "location": "",
            "enabled": True,
        }
        stream_id = make_stream_id(stream_def)

        db.create_stream_if_not_exists(
            stream_id=stream_id,
            name=video_name,
            url=video_path_str,
            scenario_id=DEFAULT_SCENARIO_ID,
            enabled=True,
            fps=fps,
            width=width,
            height=height,
        )

    try:
        stream_manager.start_stream(stream_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.update_stream_status(stream_id, "error", last_error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return {
        "success": True,
        "stream_id": stream_id,
        "message": "检测已启动",
        "status": "running",
    }


@router.post("/{video_id}/stop-detect")
async def stop_detect(request: Request, video_id: str):
    """停止视频的后台检测"""
    file_path = _find_video_path(video_id)
    if not file_path:
        raise HTTPException(status_code=404, detail="视频不存在")

    db = request.app.state.db
    video_path_str = str(file_path)
    stream = _find_stream_for_video(db, video_path_str)
    if not stream:
        raise HTTPException(status_code=404, detail="未找到对应的检测任务")

    stream_manager = getattr(request.app.state, "stream_manager", None)
    if stream_manager is None:
        raise HTTPException(status_code=503, detail="检测服务不可用")

    stream_manager.stop_stream(stream["id"])
    return {"success": True, "message": "检测已停止"}


@router.delete("/{video_id}")
async def delete_video(request: Request, video_id: str):
    """删除视频文件及对应 stream"""
    file_path = _find_video_path(video_id)
    if not file_path:
        raise HTTPException(status_code=404, detail="视频不存在")

    db = request.app.state.db
    video_path_str = str(file_path)

    # 先停止并删除对应 stream
    stream = _find_stream_for_video(db, video_path_str)
    if stream:
        stream_manager = getattr(request.app.state, "stream_manager", None)
        if stream_manager:
            stream_manager.stop_stream(stream["id"])
        # 删除 stream 记录
        db.delete_stream(stream["id"])

    # 删除视频文件
    file_path.unlink()

    return {"success": True, "message": "视频及检测任务已删除"}


@router.post("/cleanup")
async def manual_cleanup():
    cleanup_old_files()
    return {"success": True, "message": "清理完成"}
