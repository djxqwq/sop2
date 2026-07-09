import { useEffect, useState } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { Typography, Descriptions, Table, Card, Button, Spin, Tag } from 'antd';
import { ArrowLeftOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { fetchCycle, fetchCycles, fetchStream } from '../api';
import { cycleStatusColor, formatCycleStatus } from '../status';
import { formatDateTime, formatDuration } from '../time';
import type { Cycle, CycleStep, Stream } from '../types';

const { Title } = Typography;
const PAGE_SIZE = 20;

export default function StreamDetail() {
  const { streamId } = useParams<{ streamId: string }>();
  const navigate = useNavigate();
  const [stream, setStream] = useState<Stream | null>(null);
  const [cycles, setCycles] = useState<Cycle[]>([]);
  const [cycleTotal, setCycleTotal] = useState(0);
  const [currentPage, setCurrentPage] = useState(1);
  const [cycleSteps, setCycleSteps] = useState<Record<string, CycleStep[]>>({});
  const [stepLoading, setStepLoading] = useState<Record<string, boolean>>({});
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!streamId) return;
    setLoading(true);
    Promise.all([
      fetchStream(streamId),
      fetchCycles({
        stream_id: streamId,
        limit: PAGE_SIZE,
        offset: (currentPage - 1) * PAGE_SIZE,
      }),
    ])
      .then(([s, cycleRes]) => {
        setStream(s);
        setCycles(cycleRes.cycles);
        setCycleTotal(cycleRes.total);
      })
      .finally(() => setLoading(false));
  }, [streamId, currentPage]);

  useEffect(() => {
    setCurrentPage(1);
    setCycleSteps({});
    setStepLoading({});
  }, [streamId]);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;
  if (!stream) return <div>摄像头未找到</div>;

  const loadCycleSteps = (cycleId: string) => {
    if (cycleSteps[cycleId] || stepLoading[cycleId]) return;
    setStepLoading((prev) => ({ ...prev, [cycleId]: true }));
    fetchCycle(cycleId)
      .then((cycle) => {
        setCycleSteps((prev) => ({ ...prev, [cycleId]: cycle.steps || [] }));
      })
      .finally(() => {
        setStepLoading((prev) => ({ ...prev, [cycleId]: false }));
      });
  };

  const stepColumns: ColumnsType<CycleStep> = [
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
      render: (v: string | null) => (v ? <span style={{ color: '#ef4444' }}>{v}</span> : '-'),
    },
  ];

  const cycleColumns: ColumnsType<Cycle> = [
    {
      title: '流程ID',
      dataIndex: 'id',
      key: 'id',
      render: (id: string) => (
        <a onClick={() => navigate(`/cycles/${id}`)}>
          <code>{id}</code>
        </a>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      render: (status: string) => (
        <Tag color={cycleStatusColor(status)}>{formatCycleStatus(status)}</Tag>
      ),
    },
    {
      title: '洗桶',
      key: 'wash',
      render: (_: unknown, record) => `${record.wash_count}/${record.required_wash_count}`,
    },
    {
      title: '开始时间',
      dataIndex: 'start_time',
      key: 'start_time',
      render: (v: string) => formatDateTime(v),
    },
    {
      title: '耗时',
      key: 'duration',
      render: (_: unknown, record) => formatDuration(record.start_time, record.end_time),
    },
    {
      title: '异常行为描述',
      dataIndex: 'issues',
      key: 'issues',
      ellipsis: true,
      width: 300,
      render: (issues: string[]) => (issues || []).slice(0, 3).join('; ') || '-',
    },
  ];

  return (
    <>
      <Button
        type="link"
        icon={<ArrowLeftOutlined />}
        onClick={() => navigate('/streams')}
        style={{ padding: 0, marginBottom: 16 }}
      >
        返回摄像头管理
      </Button>

      <Title level={3}>{stream.name}</Title>

      <Descriptions bordered size="small" column={{ xs: 1, sm: 2, lg: 3 }} style={{ marginBottom: 24 }}>
        <Descriptions.Item label="流ID"><code>{stream.id}</code></Descriptions.Item>
        <Descriptions.Item label="工序">{stream.process_name}</Descriptions.Item>
        <Descriptions.Item label="算法模型">{stream.algorithm_model}</Descriptions.Item>
        <Descriptions.Item label="FPS">{stream.fps ? stream.fps.toFixed(1) : '-'}</Descriptions.Item>
        <Descriptions.Item label="分辨率">
          {stream.width && stream.height ? `${stream.width}x${stream.height}` : '-'}
        </Descriptions.Item>
        <Descriptions.Item label="视频源" span={3}>{stream.url}</Descriptions.Item>
        {stream.last_error && (
          <Descriptions.Item label="错误" span={3}>
            <span style={{ color: '#ef4444' }}>{stream.last_error}</span>
          </Descriptions.Item>
        )}
      </Descriptions>

      <Card title="检测步骤明细">
        <Table
          rowKey="id"
          columns={cycleColumns}
          dataSource={cycles}
          loading={loading}
          pagination={{
            current: currentPage,
            pageSize: PAGE_SIZE,
            total: cycleTotal,
            showSizeChanger: false,
            showTotal: (total) => `共 ${total} 条`,
            onChange: setCurrentPage,
          }}
          size="small"
          expandable={{
            onExpand: (expanded, record) => {
              if (expanded) loadCycleSteps(record.id);
            },
            expandedRowRender: (record) => (
              <Table
                rowKey="id"
                columns={stepColumns}
                dataSource={cycleSteps[record.id] || []}
                loading={stepLoading[record.id]}
                pagination={false}
                size="small"
                rowClassName={(step) => (step.anomaly ? 'ant-table-row-anomaly' : '')}
              />
            ),
          }}
          rowClassName={(record) => (record.status === 'fail' ? 'ant-table-row-anomaly' : '')}
        />
      </Card>
    </>
  );
}
