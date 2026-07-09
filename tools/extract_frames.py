"""视频抽帧脚本：每 1 秒抽取一帧，保存为图片。

用法：
    python tools/extract_frames.py --input <视频路径>
    python tools/extract_frames.py --dir <视频目录>   # 批量处理目录下所有视频
    python tools/extract_frames.py                    # 使用默认配置中的 source
"""

import numpy as np
import argparse
import cv2
import os
import sys
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from core.config import get_default_config_path

OUTPUT_BASE = "/Users/senga/Documents/工厂标准步骤检测/抽帧图片"
INTERVAL_SEC = 1


def is_valid_frame(frame):
    """检测帧是否因编码损坏导致大部分区域变灰。

    策略：计算灰度图标准差。正常帧有明暗变化，损坏帧几乎全灰。
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return np.std(gray) > 25.0


def extract_from_video(src, output_dir):
    cap = cv2.VideoCapture(src)
    if not cap.isOpened():
        print(f"  无法打开视频: {src}")
        return 0

    fps = cap.get(cv2.CAP_PROP_FPS)
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = total / fps
    print(f"  FPS: {fps}, 总帧数: {total}, 时长: {duration:.1f}s")

    os.makedirs(output_dir, exist_ok=True)

    frame_interval = int(fps * INTERVAL_SEC)
    count = 0
    idx = 0
    skipped = 0

    while True:
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
        ret, frame = cap.read()
        if not ret:
            break

        if not is_valid_frame(frame):
            skipped += 1
            idx += frame_interval
            continue

        out_path = os.path.join(output_dir, f"frame_{idx:06d}.jpg")
        cv2.imwrite(out_path, frame)
        count += 1

        idx += frame_interval

    cap.release()
    print(f"  跳过 {skipped} 张损坏帧")
    return count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=None, help="单个视频路径")
    parser.add_argument("--dir", default=None, help="视频目录，批量处理所有 mp4")
    parser.add_argument("--output", default=OUTPUT_BASE, help="输出目录")
    parser.add_argument("--config", default=str(get_default_config_path()))
    args = parser.parse_args()

    videos = []

    if args.dir:
        for name in sorted(os.listdir(args.dir)):
            if name.lower().endswith((".mp4", ".avi", ".mov")):
                videos.append(os.path.join(args.dir, name))
        print(f"找到 {len(videos)} 个视频\n")
    elif args.input:
        videos.append(args.input)
    else:
        with open(args.config, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)
        videos.append(cfg["input"]["source"])

    total_count = 0
    for src in videos:
        base_name = os.path.splitext(os.path.basename(src))[0]
        output_dir = os.path.join(args.output, base_name)
        print(f"处理: {os.path.basename(src)}")
        count = extract_from_video(src, output_dir)
        print(f"  抽取 {count} 张帧 -> {output_dir}\n")
        total_count += count

    print(f"总计: {len(videos)} 个视频, {total_count} 张帧, 输出到: {args.output}")


if __name__ == "__main__":
    main()
