"""通用常量与纯工具函数。"""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import ImageFont

# ==================== 固定元数据 ====================

COLORS = {
    0: (0, 0, 255),
    1: (0, 255, 0),
    2: (128, 0, 255),
    3: (0, 255, 255),
    4: (255, 0, 255),
    5: (255, 255, 0),
    6: (255, 128, 0),
    7: (0, 128, 255),
}

CLASS_NAMES = {
    0: "bucket_inclined",
    1: "bucket_vertical",
    2: "filter",
    3: "hand",
    4: "lid_close",
    5: "lid_open",
    6: "person",
    7: "water_stream",
}

LID_CLASS_NAMES = {"lid_close", "lid_open"}
PERSON_CLASS_NAME = "person"
PERSON_LID_OVERLAP_THRESHOLD = 0.60

STEPS = [
    ("S1", "open_lid", "开盖"),
    ("S2", "feeding", "投料"),
    ("S3", "washing", "洗桶"),
    ("S4", "close_lid", "关盖"),
    ("S5", "screen_op", "操作屏幕"),
]

FLOW_START_CODE = "open_lid"
FLOW_END_CODE = "screen_op"
STEP_ORDER = [code for _, code, _ in STEPS]
STEP_LABELS = {code: name for _, code, name in STEPS}
ACTION_SIGNAL_NAMES = {
    "open_lid": "open_lid",
    "feeding": "bucket_inclined",
    "wash_water": "water_stream",
    "wash_pour": "bucket_inclined",
    "close_lid": "close_lid",
    "screen_op": "screen_op",
}
ACTION_LABELS = {
    "open_lid": "开盖",
    "feeding": "投料",
    "wash_water": "洗桶放水",
    "wash_pour": "洗桶倾倒",
    "close_lid": "关盖",
    "screen_op": "操作屏幕",
}

FONT_CANDIDATES = [
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]


# ==================== 字体 ====================

@lru_cache(maxsize=8)
def get_cjk_font(size: int):
    for font_path in FONT_CANDIDATES:
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


# ==================== 日志路径 ====================

def build_log_path(log_dir: str, script_name: str = "flavor_sop_detect") -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return Path(log_dir).expanduser() / f"{script_name}_{ts}.log"


# ==================== 多边形工具 ====================

def polygon_area(points: np.ndarray) -> float:
    return float(abs(cv2.contourArea(points.astype(np.float32))))


def polygon_intersection_area(first: np.ndarray, second: np.ndarray) -> float:
    try:
        area, _ = cv2.intersectConvexConvex(
            first.astype(np.float32),
            second.astype(np.float32),
        )
    except cv2.error:
        return 0.0
    return max(0.0, float(area))


def is_lid_covered_by_person(
    lid,
    persons,
    threshold: float = PERSON_LID_OVERLAP_THRESHOLD,
) -> bool:
    lid_area = polygon_area(lid.points)
    if lid_area <= 0:
        return False

    for person in persons:
        overlap_area = polygon_intersection_area(lid.points, person.points)
        if overlap_area / lid_area > threshold:
            return True
    return False


# ==================== 文本工具 ====================

def split_overlay_text(text: str, max_chars: int = 26) -> list:
    if len(text) <= max_chars:
        return [text]
    return [text[i:i + max_chars] for i in range(0, len(text), max_chars)]