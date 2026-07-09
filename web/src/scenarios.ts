import type { DetectionScenario } from './types';

export function buildScenarioDisplayNameMap(scenarios: DetectionScenario[]) {
  return new Map(scenarios.map((scenario) => [scenario.id, scenario.display_name]));
}

export function formatScenarioDisplayName(
  scenarioId: string | null | undefined,
  scenarioDisplayNameMap: Map<string, string>,
) {
  if (!scenarioId) return '-';
  return scenarioDisplayNameMap.get(scenarioId) || scenarioId;
}
