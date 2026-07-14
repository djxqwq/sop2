export function formatCycleStatus(status: string) {
  if (status === 'fail') return '异常操作';
  if (status === 'pass') return '正常操作';
  if (status === 'in_progress') return '进行中';
  return status;
}

export function cycleStatusColor(status: string) {
  if (status === 'pass') return 'green';
  if (status === 'fail') return 'red';
  if (status === 'in_progress') return '#1677ff';
  return '#999';
}
