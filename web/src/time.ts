export function formatDateTime(value: string | null) {
  if (!value) return '-';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('zh-CN', { hour12: false });
}

export function formatDuration(start: string, end: string | null) {
  if (!end) return '-';
  const startMs = new Date(start).getTime();
  const endMs = new Date(end).getTime();
  if (Number.isNaN(startMs) || Number.isNaN(endMs)) return '-';
  return `${((endMs - startMs) / 1000).toFixed(1)}s`;
}

export function formatOffset(value: number | null) {
  return value == null ? '-' : `${value.toFixed(2)}s`;
}
