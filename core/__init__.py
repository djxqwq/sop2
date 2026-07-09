"""投香精 生产车间 SOP 检测系统。

core 包提供纯检测逻辑。CLI 入口在 flavor_sop_detect.py。
"""

from core.config import AppConfig, load_app_config, validate_app_config, parse_time_to_seconds
from core.models import DetectionResult, StepRuntime, StepRecord, CycleResult, VideoRuntimeInfo, FrameSignals
from core.state_machine import FlavorSopStateMachine, WashTracker
from core.detection import SharedDetectionState, parse_detections, detect_worker, push_latest_frame
from core.video import build_video_runtime, seek_start_time
from core.log_writer import RunLogger
from core.utils import build_log_path
from core.drawing import draw_detections, draw_debug_overlay
from core.scenarios import get_scenario, list_scenarios
from core.utils import (
    COLORS,
    CLASS_NAMES,
    STEPS,
    STEP_ORDER,
    STEP_LABELS,
    ACTION_SIGNAL_NAMES,
    ACTION_LABELS,
)
