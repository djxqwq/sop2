"""
项目配置：AppConfig 数据类 + YAML 加载逻辑。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Tuple

import yaml

from server.database import DEFAULT_MYSQL_CONFIG
from server.stream_identity import make_stream_id

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_ENV_VAR = "SOP_CONFIG"
DEFAULT_CONFIG_FILENAME = "config.local.yaml"
DEFAULT_SCENARIO_ID = "flavor_sop"


def get_default_config_path() -> Path:
    configured_path = os.environ.get(CONFIG_ENV_VAR)
    if configured_path:
        return Path(configured_path).expanduser()
    return PROJECT_ROOT / DEFAULT_CONFIG_FILENAME


@dataclass(frozen=True)
class AppConfig:
    """运行配置，便于脚本外部复用或测试时注入。"""

    video_path: str = ""
    model_path: str = ""
    scenario_id: str = DEFAULT_SCENARIO_ID
    scenario_configs: Dict[str, Any] = field(default_factory=dict)
    input_type: str = "file"          # file | rtsp
    start_time_sec: float = 0.0
    conf_threshold: float = 0.30
    open_lid_frames: int = 8
    feeding_frames: int = 15
    wash_water_stream_frames: int = 5
    wash_water_stream_window_sec: float = 3.0
    wash_bucket_inclined_frames: int = 8
    required_wash_count: int = 2
    close_lid_frames: int = 8
    screen_op_frames: int = 8
    screen_op_window_sec: float = 1.0
    action_end_frames: int = 3
    action_reappear_grace_frames: int = 5
    step_timeout_sec: float = 120.0
    operator_lost_grace_frames: int = 15
    detect_interval_sec: float = 0.1
    infer_imgsz: int = 640
    panel_width: int = 460
    log_dir: str = "core/logs"
    db_config: Dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_MYSQL_CONFIG))
    headless: bool = True
    stream_id: str = ""
    stream_name: str = "CLI检测视频"
    recording_enabled: bool = True
    recording_dir: str = "recordings/anomalies"
    recording_mode: str = "frames"
    recording_codec: str = "avc1"
    recording_extension: str = ".mp4"
    recording_only_fail: bool = True

    @property
    def db_label(self) -> str:
        return (
            f"mysql://{self.db_config['user']}@"
            f"{self.db_config['host']}:{self.db_config['port']}/"
            f"{self.db_config['database']}"
        )


def _read_yaml_config(config_path: Path) -> Dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(f"配置文件不存在: {config_path}")

    with config_path.open("r", encoding="utf-8") as fp:
        data = yaml.safe_load(fp) or {}

    if not isinstance(data, dict):
        raise ValueError(f"配置文件格式错误，顶层必须是 YAML 对象: {config_path}")
    return data


def _get_config_value(config: Dict[str, Any], path: Tuple[str, ...], default: Any) -> Any:
    current: Any = config
    for key in path:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


_URL_SCHEME_PREFIXES = ("rtsp://", "http://", "https://", "ftp://", "file://")


def _resolve_config_path(value: Any, config_dir: Path) -> str:
    if value is None:
        return ""

    text = str(value).strip()
    if not text:
        return ""
    if text.startswith(_URL_SCHEME_PREFIXES):
        return text

    path = Path(text).expanduser()
    if path.is_absolute():
        return str(path)
    return str((config_dir / path).resolve())


def _resolve_cli_stream(
    raw: Dict[str, Any],
    video_path: str,
    config_dir: Path,
    default_name: str,
) -> Dict[str, Any]:
    streams = raw.get("streams", [])
    if isinstance(streams, list):
        for stream in streams:
            if not isinstance(stream, dict):
                continue
            url = str(stream.get("url") or "").strip()
            if url and _resolve_config_path(url, config_dir) == video_path:
                return dict(stream)

    fallback_name = Path(video_path).stem if video_path else default_name
    return {"name": fallback_name or default_name, "url": video_path}


def _load_mysql_config(raw: Dict[str, Any]) -> Dict[str, Any]:
    mysql_cfg = _get_config_value(raw, ("server", "mysql"), {})
    if not isinstance(mysql_cfg, dict):
        mysql_cfg = {}

    database_config = dict(DEFAULT_MYSQL_CONFIG)
    database_config.update({key: mysql_cfg[key] for key in database_config if key in mysql_cfg})
    return database_config


def _load_scenario_configs(raw: Dict[str, Any], config_dir: Path) -> Dict[str, Any]:
    scenarios_cfg = raw.get("scenarios", {})
    if not isinstance(scenarios_cfg, dict):
        return {}

    resolved: Dict[str, Any] = {}
    for scenario_id, scenario_cfg in scenarios_cfg.items():
        if not isinstance(scenario_cfg, dict):
            continue

        item = dict(scenario_cfg)
        model_cfg = item.get("model")
        if isinstance(model_cfg, dict):
            resolved_model = dict(model_cfg)
            if "path" in resolved_model:
                resolved_model["path"] = _resolve_config_path(resolved_model.get("path"), config_dir)
            item["model"] = resolved_model
        resolved[str(scenario_id).strip()] = item
    return resolved


def model_path_for_scenario(config: AppConfig, scenario_id: str | None = None) -> str:
    key = (scenario_id or config.scenario_id or DEFAULT_SCENARIO_ID).strip() or DEFAULT_SCENARIO_ID
    scenario_cfg = config.scenario_configs.get(key, {})
    if isinstance(scenario_cfg, dict):
        model_cfg = scenario_cfg.get("model", {})
        if isinstance(model_cfg, dict):
            model_path = str(model_cfg.get("path") or "").strip()
            if model_path:
                return model_path
    return config.model_path


def parse_time_to_seconds(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        text = str(value).strip()
        if not text:
            return 0.0
        if text.endswith("s"):
            text = text[:-1].strip()
        if ":" in text:
            parts = text.split(":")
            if len(parts) not in (2, 3):
                raise ValueError(f"时间格式错误: {value}，支持 秒、MM:SS 或 HH:MM:SS")
            try:
                numbers = [float(part) for part in parts]
            except ValueError as exc:
                raise ValueError(f"时间格式错误: {value}，支持 秒、MM:SS 或 HH:MM:SS") from exc
            if len(numbers) == 2:
                minutes, seconds_part = numbers
                seconds = minutes * 60 + seconds_part
            else:
                hours, minutes, seconds_part = numbers
                seconds = hours * 3600 + minutes * 60 + seconds_part
        else:
            try:
                seconds = float(text)
            except ValueError as exc:
                raise ValueError(f"时间格式错误: {value}，支持 秒、MM:SS 或 HH:MM:SS") from exc

    if seconds < 0:
        raise ValueError("开始时间必须 >= 0")
    return seconds


def load_app_config(config_path: str | Path | None = None) -> AppConfig:
    """加载投香精 SOP 检测脚本配置。"""

    resolved_config_path = Path(config_path or get_default_config_path()).expanduser().resolve()
    raw = _read_yaml_config(resolved_config_path)
    defaults = AppConfig()
    config_dir = resolved_config_path.parent
    video_path = _resolve_config_path(
        _get_config_value(raw, ("input", "source"), defaults.video_path),
        config_dir,
    )
    stream_def = _resolve_cli_stream(raw, video_path, config_dir, defaults.stream_name)

    input_type = str(_get_config_value(raw, ("input", "type"), "file")).strip().lower()
    scenario_id = str(
        _get_config_value(
            raw,
            ("scenario", "id"),
            _get_config_value(
                raw,
                ("default_scenario",),
                defaults.scenario_id,
            ),
        )
    ).strip() or defaults.scenario_id
    scenario_configs = _load_scenario_configs(raw, config_dir)
    raw_model_path = _get_config_value(raw, ("model", "path"), defaults.model_path)
    scenario_model_path = _get_config_value(
        scenario_configs.get(scenario_id, {}) if isinstance(scenario_configs.get(scenario_id, {}), dict) else {},
        ("model", "path"),
        raw_model_path,
    )

    app_config = AppConfig(
        scenario_id=scenario_id,
        scenario_configs=scenario_configs,
        input_type=input_type,
        video_path=video_path,
        model_path=_resolve_config_path(scenario_model_path, config_dir),
        start_time_sec=parse_time_to_seconds(
            _get_config_value(raw, ("input", "start_time"), defaults.start_time_sec),
        ),
        conf_threshold=float(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "conf_threshold"),
                defaults.conf_threshold,
            )
        ),
        open_lid_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "open_lid_frames"),
                defaults.open_lid_frames,
            )
        ),
        feeding_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "feeding_frames"),
                defaults.feeding_frames,
            )
        ),
        wash_water_stream_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "wash", "water_stream_frames"),
                defaults.wash_water_stream_frames,
            )
        ),
        wash_water_stream_window_sec=float(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "wash", "water_stream_window_sec"),
                defaults.wash_water_stream_window_sec,
            )
        ),
        wash_bucket_inclined_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "wash", "bucket_inclined_frames"),
                defaults.wash_bucket_inclined_frames,
            )
        ),
        required_wash_count=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "wash", "required_count"),
                defaults.required_wash_count,
            )
        ),
        close_lid_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "close_lid_frames"),
                defaults.close_lid_frames,
            )
        ),
        screen_op_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "screen_op_frames"),
                defaults.screen_op_frames,
            )
        ),
        screen_op_window_sec=float(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "screen_op_window_sec"),
                defaults.screen_op_window_sec,
            )
        ),
        action_end_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "action_end_frames"),
                defaults.action_end_frames,
            )
        ),
        action_reappear_grace_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "action_reappear_grace_frames"),
                defaults.action_reappear_grace_frames,
            )
        ),
        step_timeout_sec=float(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "step_timeout_sec"),
                defaults.step_timeout_sec,
            )
        ),
        operator_lost_grace_frames=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "operator_lost_grace_frames"),
                defaults.operator_lost_grace_frames,
            )
        ),
        detect_interval_sec=float(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "detect_interval_sec"),
                defaults.detect_interval_sec,
            )
        ),
        infer_imgsz=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "infer_imgsz"),
                defaults.infer_imgsz,
            )
        ),
        panel_width=int(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "ui", "panel_width"),
                defaults.panel_width,
            )
        ),
        log_dir=str(
            _get_config_value(
                raw,
                ("flavor_sop_detect", "logging", "dir"),
                defaults.log_dir,
            )
        ),
        db_config=_load_mysql_config(raw),
        headless=bool(
            _get_config_value(
                raw,
                ("headless",),
                defaults.headless,
            )
        ),
        stream_id=make_stream_id(stream_def),
        stream_name=str(stream_def.get("name") or defaults.stream_name),
        recording_enabled=bool(
            _get_config_value(
                raw,
                ("recording", "enabled"),
                defaults.recording_enabled,
            )
        ),
        recording_dir=_resolve_config_path(
            _get_config_value(
                raw,
                ("recording", "dir"),
                defaults.recording_dir,
            ),
            config_dir,
        ),
        recording_mode=str(
            _get_config_value(
                raw,
                ("recording", "mode"),
                defaults.recording_mode,
            )
        ),
        recording_codec=str(
            _get_config_value(
                raw,
                ("recording", "codec"),
                defaults.recording_codec,
            )
        ),
        recording_extension=str(
            _get_config_value(
                raw,
                ("recording", "extension"),
                defaults.recording_extension,
            )
        ),
        recording_only_fail=bool(
            _get_config_value(
                raw,
                ("recording", "only_fail"),
                defaults.recording_only_fail,
            )
        ),
    )
    validate_app_config(app_config)
    return app_config


def validate_app_config(config: AppConfig):
    model_path = model_path_for_scenario(config)
    if not model_path:
        raise ValueError("配置文件缺少 model.path")
    if not Path(model_path).expanduser().exists():
        raise FileNotFoundError(f"模型文件不存在: {model_path}")
    t = config.input_type
    if t == "file":
        # 服务模式下允许空视频源（视频通过上传动态指定）
        if config.video_path:
            source_path = Path(config.video_path).expanduser()
            if not source_path.exists():
                raise FileNotFoundError(f"视频文件不存在: {config.video_path}")
    elif t == "rtsp":
        if not config.video_path.startswith("rtsp://"):
            raise ValueError("rtsp 模式需要 input.source 以 rtsp:// 开头")
    else:
        raise ValueError(f"不支持的 input.type: {t}")

    if config.recording_enabled:
        if not config.recording_dir:
            raise ValueError("recording.dir 不能为空")
        if config.recording_mode not in {"auto", "frames", "rtsp_copy"}:
            raise ValueError("recording.mode 必须是 auto、frames 或 rtsp_copy")
        if len(config.recording_codec) != 4:
            raise ValueError("recording.codec 必须是 4 个字符的 OpenCV FourCC")
        if not config.recording_extension.startswith("."):
            raise ValueError("recording.extension 必须以 . 开头")
