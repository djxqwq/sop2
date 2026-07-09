import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { Typography, Descriptions, Table, Card, Tag, Button, Spin } from 'antd';
import { ArrowLeftOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { fetchCycle } from '../api';
import { cycleStatusColor, formatCycleStatus } from '../status';
import { formatDateTime, formatDuration } from '../time';
import type { Cycle, CycleStep } from '../types';

const { Title } = Typography;

export default function CycleDetail() {
  const { cycleId } = useParams<{ cycleId: string }>();
  const navigate = useNavigate();
  const [cycle, setCycle] = useState<Cycle | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!cycleId) return;
    fetchCycle(cycleId)
      .then(setCycle)
      .finally(() => setLoading(false));
  }, [cycleId]);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;
  if (!cycle) return <div>流程未找到</div>;

  const columns: ColumnsType<CycleStep> = [
    {
      title: '步骤',
      key: 'step',
      render: (_: unknown, record) => (
        <>
          {record.step_name}
          {record.wash_index ? (
            <span style={{ color: '#5f6f89', marginLeft: 4 }}>(第 {record.wash_index} 次)</span>
          ) : null}
        </>
      ),
    },
    {
      title: '时间',
      dataIndex: 'timestamp',
      key: 'timestamp',
      render: (v: number) => `${v.toFixed(2)}s`,
    },
    {
      title: '异常',
      dataIndex: 'anomaly',
      key: 'anomaly',
      render: (v: string | null) =>
        v ? <span style={{ color: '#ef4444' }}>{v}</span> : '-',
    },
  ];

  return (
    <>
      <Button
        type="link"
        icon={<ArrowLeftOutlined />}
        onClick={() => navigate('/cycles')}
        style={{ padding: 0, marginBottom: 16 }}
      >
        返回异常管理
      </Button>

      <Title level={3}>
        流程 <code>{cycle.id}</code>{' '}
        <Tag color={cycleStatusColor(cycle.status)}>{formatCycleStatus(cycle.status)}</Tag>
      </Title>

      <Descriptions bordered size="small" column={{ xs: 1, sm: 2, lg: 4 }} style={{ marginBottom: 24 }}>
        <Descriptions.Item label="摄像头">
          <a onClick={() => navigate(`/streams/${cycle.stream_id}`)}>{cycle.stream_id}</a>
        </Descriptions.Item>
        <Descriptions.Item label="开始">{formatDateTime(cycle.start_time)}</Descriptions.Item>
        {cycle.end_time != null && (
          <>
            <Descriptions.Item label="结束">{formatDateTime(cycle.end_time)}</Descriptions.Item>
            <Descriptions.Item label="耗时">{formatDuration(cycle.start_time, cycle.end_time)}</Descriptions.Item>
          </>
        )}
        <Descriptions.Item label="洗桶">
          {cycle.wash_count}/{cycle.required_wash_count}
        </Descriptions.Item>
      </Descriptions>

      {cycle.steps && cycle.steps.length > 0 && (
        <Card title="步骤完成过程" style={{ marginBottom: 16 }}>
          <Table
            rowKey="id"
            columns={columns}
            dataSource={cycle.steps}
            pagination={false}
            size="small"
            rowClassName={(record) => (record.anomaly ? 'ant-table-row-anomaly' : '')}
          />
        </Card>
      )}

    </>
  );
}
