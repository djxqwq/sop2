export interface Stream {
  id: string;
  name: string;
  url: string;
  process_name: string;
  algorithm_model: string;
  location: string;
  enabled: number;
  status: string;
  fps: number | null;
  width: number | null;
  height: number | null;
  last_frame_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface Cycle {
  id: string;
  stream_id: string;
  status: string;
  start_time: string;
  end_time: string | null;
  start_offset_sec: number | null;
  end_offset_sec: number | null;
  wash_count: number;
  required_wash_count: number;
  issues: string[];
  created_at: string;
  updated_at: string;
  steps?: CycleStep[];
}

export interface CycleStep {
  id: number;
  cycle_id: string;
  step_code: string;
  step_name: string;
  wash_index: number | null;
  timestamp: number;
  anomaly: string | null;
  feedback_content: string | null;
  created_at: string;
}

export interface Stats {
  total_cycles: number;
  pass_cycles: number;
  fail_cycles: number;
  in_progress_cycles: number;
  pass_rate: number;
  today_cycles: number;
  today_pass: number;
  today_fail: number;
  online_streams: number;
  total_streams: number;
}

export interface CyclesResponse {
  cycles: Cycle[];
  total: number;
  limit: number;
  offset: number;
}

export interface DetectionScenario {
  id: string;
  display_name: string;
}

export interface StreamLiveState {
  current_cycle_id: string | null;
}
