"""批量跑文件夹下的所有视频，检测结果直接入库（可在前端查看）。

复用 CyclePersistence 入库逻辑和 FlavorSopStateMachine.finalize_current_cycle 处理未闭合流程。

用法示例：
    python test/find_anomalous_videos.py --dir /path/to/videos
    python test/find_anomalous_videos.py --dir /path/to/videos --recursive
    python test/find_anomalous_videos.py --dir /path/to/videos --limit 5 --max-seconds 60
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import torch
from ultralytics import YOLO

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.config import AppConfig, load_app_config, parse_time_to_seconds
from core.models import CycleResult
from core.state_machine import FlavorSopStateMachine
from core.detection import parse_detections
from core.flavor_sop_detect import CyclePersistence, FlavorSopRunner
from server.database import Database
from server.stream_identity import make_stream_id


VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".m4v"}


def collect_videos(args: argparse.Namespace) -> List[Path]:
    videos: List[Path] = []
    if args.input:
        videos.extend(Path(item).expanduser().resolve() for item in args.input)

    if args.dir:
        root = Path(args.dir).expanduser().resolve()
        iterator = root.rglob("*") if args.recursive else root.iterdir()
        videos.extend(
            path.resolve()
            for path in iterator
            if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS
        )

    unique: List[Path] = []
    seen = set()
    for video in videos:
        key = str(video)
        if key not in seen:
            seen.add(key)
            unique.append(video)
    return sorted(unique)


def load_model(config: AppConfig):
    print(f"加载模型: {config.model_path}")
    model = YOLO(config.model_path)
    if torch.backends.mps.is_available():
        model.to("mps")
        print("推理设备: MPS")
    else:
        print("推理设备: CPU")
    return model


def analyze_video(
    video: Path,
    base_config: AppConfig,
    model,
    max_seconds: Optional[float] = None,
) -> Tuple[FlavorSopStateMachine, float, int]:
    config = replace(base_config, video_path=str(video), input_type="file")
    runner = FlavorSopRunner(config)
    state = FlavorSopStateMachine(config)
    source = runner.open_video()

    try:
        runtime = runner.build_video_runtime_info(source)
        start_frame = runner.seek_start_time(source, runtime)
        frame_idx = start_frame
        last_detections = []
        processed_frames = 0
        inferred_frames = 0
        last_detect_time = 0.0

        while True:
            if max_seconds is not None and processed_frames / runtime.fps >= max_seconds:
                break

            ret, frame = source.read()
            if not ret:
                break

            now = time.time()
            if now - last_detect_time < config.detect_interval_sec:
                state.update(last_detections, frame_idx / runtime.fps)
                frame_idx += 1
                processed_frames += 1
                continue
            last_detect_time = now

            results = model(frame, imgsz=config.infer_imgsz, verbose=False)
            last_detections = parse_detections(results[0], config.conf_threshold)
            inferred_frames += 1

            state.update(last_detections, frame_idx / runtime.fps)
            frame_idx += 1
            processed_frames += 1

    finally:
        source.release()

    if state.activated and not state.cycle_closed:
        t_sec = max((frame_idx - 1) / runtime.fps, 0.0) if processed_frames else 0.0
        state.finalize_current_cycle(t_sec, "视频结束但流程未闭合")

    duration_sec = round(processed_frames / runtime.fps, 2) if processed_frames else 0.0
    return state, duration_sec, inferred_frames


def parse_args():
    parser = argparse.ArgumentParser(description="批量跑文件夹下的视频，检测结果直接入库")
    parser.add_argument("--config", default=None, help="配置文件路径，默认读取 SOP_CONFIG 或 config.local.yaml")
    parser.add_argument("--input", nargs="*", help="一个或多个视频文件")
    parser.add_argument("--dir", required=True, help="视频文件夹（必填）")
    parser.add_argument("--recursive", action="store_true", help="递归扫描子目录")
    parser.add_argument("--model", help="覆盖配置文件中的模型路径")
    parser.add_argument("--start-time", help="覆盖开始检测时间，支持秒、MM:SS、HH:MM:SS")
    parser.add_argument("--conf-threshold", type=float, help="覆盖置信度阈值")
    parser.add_argument("--limit", type=int, help="最多处理多少个视频，便于小批量试跑")
    parser.add_argument("--max-seconds", type=float, help="每个视频最多分析多少秒，便于试跑")
    parser.add_argument(
        "--ignore-no-cycle",
        action="store_true",
        help="未检测到流程的视频不计入异常",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    config = load_app_config(args.config)
    if args.model:
        config = replace(config, model_path=str(Path(args.model).expanduser().resolve()))
    if args.start_time is not None:
        config = replace(config, start_time_sec=parse_time_to_seconds(args.start_time))
    if args.conf_threshold is not None:
        config = replace(config, conf_threshold=args.conf_threshold)

    videos = collect_videos(args)
    if args.limit is not None:
        videos = videos[: args.limit]
    if not videos:
        raise SystemExit("未找到待处理视频。请使用 --dir 指定视频文件夹。")

    db = Database(config.db_config)
    db.init()

    model = load_model(config)
    flag_no_cycle = not args.ignore_no_cycle

    total_cycles = 0
    total_fail = 0

    for idx, video in enumerate(videos, start=1):
        print(f"[{idx}/{len(videos)}] 分析: {video.name}")

        video_config = replace(
            config,
            video_path=str(video),
            input_type="file",
            stream_id=make_stream_id({"name": video.stem, "url": str(video)}),
            stream_name=video.stem,
        )

        cycle_store = CyclePersistence(video_config)
        cycle_store.db = db
        cycle_store.open()

        try:
            state, duration_sec, inferred_frames = analyze_video(
                video, config, model, max_seconds=args.max_seconds
            )
        except Exception as exc:
            if flag_no_cycle:
                cycle_store.complete_cycle(
                    CycleResult(
                        cycle_id=uuid.uuid4().hex,
                        start_time_sec=0.0,
                        end_time_sec=0.0,
                        passed=False,
                        issues=[str(exc)],
                        wash_count=0,
                        step_records=[],
                    )
                )
            print(f"  ERROR: {exc}")
            continue

        for result in state.completed_cycles:
            cycle_store.complete_cycle(result)

        if not state.completed_cycles and not state.activated and flag_no_cycle:
            cycle_store.complete_cycle(
                CycleResult(
                    cycle_id=uuid.uuid4().hex,
                    start_time_sec=0.0,
                    end_time_sec=0.0,
                    passed=False,
                    issues=["未检测到流程开始/开盖"],
                    wash_count=0,
                    step_records=[],
                )
            )

        pass_count = sum(1 for r in state.completed_cycles if r.passed)
        fail_count = len(state.completed_cycles) - pass_count
        total_cycles += len(state.completed_cycles)
        total_fail += fail_count
        first_issue = ""
        for r in state.completed_cycles:
            if not r.passed and r.issues:
                first_issue = "; ".join(r.issues)
                break
        print(
            f"  cycles={len(state.completed_cycles)} pass={pass_count} fail={fail_count} "
            f"first_issue={first_issue or '-'}"
        )

    db.close()
    print(f"\n完成: {len(videos)} 个视频已入库，共 {total_cycles} 个流程，异常 {total_fail} 个")


if __name__ == "__main__":
    main()