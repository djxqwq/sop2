import axios from 'axios';
import type { Stream, Cycle, Stats, CyclesResponse, DetectionScenario, StreamLiveState } from './types';

const http = axios.create({ baseURL: '/api' });

export async function fetchStats(): Promise<Stats> {
  const { data } = await http.get<Stats>('/stats');
  return data;
}

export async function fetchStreams(): Promise<Stream[]> {
  const { data } = await http.get<Stream[]>('/streams');
  return data;
}

export async function fetchStream(streamId: string): Promise<Stream> {
  const { data } = await http.get<Stream>(`/streams/${streamId}`);
  return data;
}

export async function fetchStreamLiveState(streamId: string): Promise<StreamLiveState> {
  const { data } = await http.get<StreamLiveState>(`/streams/${streamId}/live-state`);
  return data;
}

export async function fetchScenarios(): Promise<DetectionScenario[]> {
  const { data } = await http.get<DetectionScenario[]>('/scenarios');
  return data;
}

export async function fetchCycles(params: {
  stream_id?: string;
  status?: string;
  limit?: number;
  offset?: number;
}): Promise<CyclesResponse> {
  const { data } = await http.get<CyclesResponse>('/cycles', { params });
  return data;
}

export async function fetchCycle(cycleId: string): Promise<Cycle> {
  const { data } = await http.get<Cycle>(`/cycles/${cycleId}`);
  return data;
}
