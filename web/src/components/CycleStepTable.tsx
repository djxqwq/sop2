import { useRef, useState } from 'react';
import { Input, Table, Typography } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import AnomalyText from './AnomalyText';
import { formatDateTime } from '../time';
import type { CycleStep } from '../types';

const { Text } = Typography;

interface CycleStepTableProps {
  steps: CycleStep[];
  loading?: boolean;
  editableFeedback?: boolean;
  onStepFeedbackSave?: (step: CycleStep, content: string) => Promise<void> | void;
}

export default function CycleStepTable({
  steps,
  loading = false,
  editableFeedback = false,
  onStepFeedbackSave,
}: CycleStepTableProps) {
  const [editingStepId, setEditingStepId] = useState<number | null>(null);
  const editingStepIdRef = useRef<number | null>(null);
  const [draftFeedback, setDraftFeedback] = useState('');
  const [savingStepId, setSavingStepId] = useState<number | null>(null);

  const startEditing = (step: CycleStep) => {
    if (!editableFeedback) return;
    editingStepIdRef.current = step.id;
    setEditingStepId(step.id);
    setDraftFeedback(step.feedback_content ?? '');
  };

  const cancelEditing = () => {
    editingStepIdRef.current = null;
    setEditingStepId(null);
    setDraftFeedback('');
  };

  const commitFeedback = async (step: CycleStep) => {
    if (editingStepIdRef.current !== step.id) return;

    const content = draftFeedback.trim();
    editingStepIdRef.current = null;
    setEditingStepId(null);

    if (content === (step.feedback_content ?? '')) {
      setDraftFeedback('');
      return;
    }

    setSavingStepId(step.id);
    try {
      await onStepFeedbackSave?.(step, content);
    } finally {
      setSavingStepId(null);
      setDraftFeedback('');
    }
  };

  const columns: ColumnsType<CycleStep> = [
    {
      title: '序号',
      key: 'index',
      width: 80,
      render: (_: unknown, __: CycleStep, index: number) => index + 1,
    },
    { title: '步骤名称', dataIndex: 'step_name', key: 'step_name' },
    {
      title: '记录时间',
      dataIndex: 'created_at',
      key: 'created_at',
      render: (v: string) => formatDateTime(v),
    },
    {
      title: '异常',
      dataIndex: 'anomaly',
      key: 'anomaly',
      render: (v: string | null) => (v ? <AnomalyText>{v}</AnomalyText> : '-'),
    },
    {
      title: '反馈内容',
      dataIndex: 'feedback_content',
      key: 'feedback_content',
      width: 280,
      render: (_: string | null, step) => {
        if (editingStepId === step.id) {
          return (
            <Input
              autoFocus
              size="small"
              maxLength={1000}
              value={draftFeedback}
              disabled={savingStepId === step.id}
              onChange={(event) => setDraftFeedback(event.target.value)}
              onBlur={() => commitFeedback(step)}
              onPressEnter={() => commitFeedback(step)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  cancelEditing();
                }
              }}
            />
          );
        }

        const content = step.feedback_content?.trim();
        return (
          <div
            className={editableFeedback ? 'step-feedback-cell step-feedback-cell-editable' : 'step-feedback-cell'}
            title={editableFeedback ? '双击编辑反馈' : undefined}
            onDoubleClick={() => startEditing(step)}
          >
            {content ? content : <Text type="secondary">-</Text>}
          </div>
        );
      },
    },
  ];

  return (
    <Table
      rowKey="id"
      columns={columns}
      dataSource={steps}
      loading={loading}
      pagination={false}
      size="small"
      rowClassName={(step) => (step.anomaly ? 'ant-table-row-anomaly' : '')}
    />
  );
}
