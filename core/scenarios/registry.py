"""Scenario lookup for runtime stream routing."""

from __future__ import annotations

from typing import Dict

from core.scenarios.base import Scenario
from core.scenarios.flavor_sop import FlavorSopScenario

DEFAULT_SCENARIO_ID = "flavor_sop"

_SCENARIOS: Dict[str, Scenario] = {
    FlavorSopScenario.id: FlavorSopScenario(),
}


def get_scenario(scenario_id: str | None) -> Scenario:
    key = (scenario_id or DEFAULT_SCENARIO_ID).strip() or DEFAULT_SCENARIO_ID
    scenario = _SCENARIOS.get(key)
    if scenario is None:
        available = ", ".join(sorted(_SCENARIOS))
        raise ValueError(f"未知检测场景: {key}，可用场景: {available}")
    return scenario


def list_scenarios() -> list[Scenario]:
    return list(_SCENARIOS.values())
