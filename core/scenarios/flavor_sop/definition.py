"""Scenario definition for the existing flavor SOP detector."""

from __future__ import annotations

from typing import Callable, Optional

from core.config import AppConfig
from core.scenarios.base import DetectionSchema
from core.state_machine import FlavorSopStateMachine
from core.utils import (
    CLASS_NAMES,
    LID_CLASS_NAMES,
    PERSON_CLASS_NAME,
    PERSON_LID_OVERLAP_THRESHOLD,
)


class FlavorSopScenario:
    id = "flavor_sop"
    display_name = "投香精 SOP"
    detection_schema = DetectionSchema(
        class_names=CLASS_NAMES,
        lid_class_names=LID_CLASS_NAMES,
        person_class_name=PERSON_CLASS_NAME,
        person_lid_overlap_threshold=PERSON_LID_OVERLAP_THRESHOLD,
    )

    def create_state_machine(
        self,
        config: AppConfig,
        on_event: Optional[Callable[[str], None]] = None,
    ) -> FlavorSopStateMachine:
        return FlavorSopStateMachine(config, on_event=on_event)
