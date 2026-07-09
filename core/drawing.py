"""检测结果绘制与叠加层。"""

from __future__ import annotations

from typing import List

import cv2
import numpy as np
from PIL import Image, ImageDraw

from core.config import AppConfig
from core.models import DetectionResult
from core.utils import COLORS, get_cjk_font, split_overlay_text


def draw_detections(frame, detections: List[DetectionResult], conf_threshold: float):
    annotated = frame.copy()
    for det in detections:
        if det.conf < conf_threshold:
            continue

        color = COLORS.get(det.cls_id, (0, 255, 0))
        b, g, r = color
        luminance = 0.299 * r + 0.587 * g + 0.114 * b
        text_color = (0, 0, 0) if luminance > 150 else (255, 255, 255)
        pts = det.points.astype(np.int32)
        overlay = annotated.copy()
        cv2.fillPoly(overlay, [pts], color=color)
        cv2.addWeighted(overlay, 0.16, annotated, 0.84, 0, annotated)
        cv2.polylines(annotated, [pts], isClosed=True, color=color, thickness=2)

        track_label = f" #{det.track_id}" if det.track_id is not None else ""
        label = f"{det.cls_name}{track_label} {det.conf:.2f}"
        x, y = int(pts[0][0]), int(pts[0][1])
        font_scale = 0.55
        text_thickness = 1
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, font_scale, text_thickness)
        cv2.rectangle(annotated, (x, y - th - 6), (x + tw + 4, y), color, -1)
        cv2.putText(
            annotated,
            label,
            (x + 2, y - 3),
            cv2.FONT_HERSHEY_SIMPLEX,
            font_scale,
            text_color,
            text_thickness,
        )
    return annotated


def draw_overlay_text(draw: ImageDraw.ImageDraw, text: str, x: int, y: int, color, scale: float):
    size = max(16, int(28 * scale))
    font = get_cjk_font(size)
    rgb = (int(color[2]), int(color[1]), int(color[0]))
    draw.text((x, y - size), text, font=font, fill=rgb)


def build_overlay_lines(progress: dict, observed: List[str], infer_ms: int, t_sec: float, config: AppConfig):
    cycle_id = progress.get("cycle_id") or ""
    title = f"已执行步骤 {cycle_id[:8]}" if cycle_id else "已执行步骤"
    lines = [(title, (255, 255, 255), 0.8)]

    if not progress.get("activated"):
        lines.append(("等待开盖启动流程", (180, 180, 180), 0.6))
        return lines

    active_operator_id = progress.get("active_operator_id")
    operator_text = f"作业人员 #{active_operator_id}" if active_operator_id is not None else "作业人员 未锁定"
    lines.append((operator_text, (180, 220, 255), 0.55))

    executed_steps = progress.get("executed_steps") or []
    if not executed_steps:
        lines.append(("-", (180, 180, 180), 0.6))
    else:
        for index, step_name in enumerate(executed_steps[-8:], start=max(1, len(executed_steps) - 7)):
            wrapped = split_overlay_text(f"{index}. {step_name}")
            for line_index, line in enumerate(wrapped):
                prefix = "" if line_index == 0 else "   "
                lines.append((f"{prefix}{line}", (160, 255, 160), 0.55))

    anomalies = progress.get("anomalies") or []
    if not anomalies:
        return lines

    lines.append(("当前流程异常", (255, 255, 255), 0.65))
    for issue in anomalies[-3:]:
        wrapped = split_overlay_text(f"- {issue}")
        for idx, line in enumerate(wrapped):
            prefix = "" if idx == 0 else "  "
            lines.append((f"{prefix}{line}", (80, 80, 255), 0.55))

    return lines


def draw_debug_overlay(frame, progress: dict, t_sec: float, observed: List[str], infer_ms: int, config: AppConfig):
    overlay = frame.copy()
    h, w = frame.shape[:2]
    panel_w = config.panel_width
    lines = build_overlay_lines(progress, observed, infer_ms, t_sec, config)

    top_margin = 10
    bottom_margin = 14
    line_area_h = sum(28 if scale >= 0.7 else 24 for _, _, scale in lines)
    panel_h = min(h - 20, max(160, 25 + line_area_h + bottom_margin))

    cv2.rectangle(overlay, (w - panel_w - 10, top_margin), (w - 10, top_margin + panel_h), (20, 20, 20), -1)
    cv2.addWeighted(overlay, 0.85, frame, 0.15, 0, frame)

    pil_img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil_img)
    y = 35

    for text, color, scale in lines:
        draw_overlay_text(draw, text, w - panel_w + 10, y, color, scale)
        y += 28 if scale >= 0.7 else 22

    return cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
