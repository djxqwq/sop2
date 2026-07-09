export function formatCycleStatus(status: string) {
  if (status === 'fail') return '异常操作';
  if (status === 'pass') return '正常操作';
  return status;
}

export function cycleStatusColor(status: string) {
  if (status === 'pass') return 'green';
  if (status === 'fail') return 'red';
  return 'blue';
}
