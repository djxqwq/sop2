"""Shared scenario interfaces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Optional, Protocol, Set

from core.config import AppConfig


@dataclass(frozen=True)
class DetectionSchema:
    """YOLO class names and post-processing rules for one scenario."""

    class_names: Dict[int, str]
    lid_class_names: Set[str]
    person_class_name: str = "person"
    person_lid_overlap_threshold: float = 0.60


class Scenario(Protocol):
    id: str
    display_name: str
    detection_schema: DetectionSchema

    def create_state_machine(
        self,
        config: AppConfig,
        on_event: Optional[Callable[[str], None]] = None,
    ):
        ...
