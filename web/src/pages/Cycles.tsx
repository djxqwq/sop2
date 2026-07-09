import { useEffect, useState, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Table, Typography, Tag, Select, Space, Card, Button, Popconfirm, message } from 'antd';
import { DeleteOutlined, ClearOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { fetchCycles, fetchStreams } from '../api';
import { cycleStatusColor, formatCycleStatus } from '../status';
import { formatDateTime, formatDuration } from '../time';
import type { Cycle, Stream } from '../types';
import axios from 'axios';

const http = axios.create({ baseURL: '/api' });
const { Title, Text } = Typography;
const PAGE_SIZE = 50;

export default function Cycles() {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();

  const filterStreamId = searchParams.get('stream_id') || '';
  const currentPage = parseInt(searchParams.get('page') || '1', 10);

  const [cycles, setCycles] = useState<Cycle[]>([]);
  const [total, setTotal] = useState(0);
  const [streams, setStreams] = useState<Stream[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [deleting, setDeleting] = useState(false);
  const [clearingLogs, setClearingLogs] = useState(false);

  const streamMap = Object.fromEntries(streams.map((s) => [s.id, s.name]));

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const [cyclesRes, streamsRes] = await Promise.all([
        fetchCycles({
          stream_id: filterStreamId || undefined,
          status: 'fail',
          limit: PAGE_SIZE,
          offset: (currentPage - 1) * PAGE_SIZE,
        }),
        fetchStreams(),
      ]);
      setCycles(cyclesRes.cycles);
      setTotal(cyclesRes.total);
      setStreams(streamsRes);
    } finally {
      setLoading(false);
    }
  }, [filterStreamId, currentPage]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const updateFilter = (key: string, value: string) => {
    const params = new URLSearchParams(searchParams);
    if (value) {
      params.set(key, value);
    } else {
      params.delete(key);
    }
    params.set('page', '1');
    setSearchParams(params);
  };

  const handleBatchDelete = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要删除的记录');
      return;
    }
    setDeleting(true);
    try {
      const { data } = await http.post('/cycles/batch-delete', {
        cycle_ids: selectedRowKeys.map(String),
      });
      message.success(data.message);
      setSelectedRowKeys([]);
      loadData();
    } catch (error) {
      message.error('删除失败');
    } finally {
      setDeleting(false);
    }
  };

  const handleClearLogs = async () => {
    setClearingLogs(true);
    try {
      const { data } = await http.post('/cycles/clear-state-events', null, {
        params: { stream_id: filterStreamId || undefined },
      });
      message.success(data.message);
    } catch (error) {
      message.error('清空日志失败');
    } finally {
      setClearingLogs(false);
    }
  };

  const columns: ColumnsType<Cycle> = [
    {
      title: '流程ID',
      dataIndex: 'id',
      key: 'id',
      render: (id: string) => (
        <a onClick={(e) => { e.stopPropagation(); navigate(`/cycles/${id}`); }}>
          <code>{id}</code>
        </a>
      ),
    },
    {
      title: '摄像头名称',
      dataIndex: 'stream_id',
      key: 'stream_id',
      render: (sid: string) => (
        <a onClick={(e) => { e.stopPropagation(); navigate(`/streams/${sid}`); }}>{streamMap[sid] || sid}</a>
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
      title: '异常行为描述',
      dataIndex: 'issues',
      key: 'issues',
      ellipsis: true,
      width: 300,
      render: (issues: string[]) => (issues || []).slice(0, 3).join('; ') || '-',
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
  ];

  return (
    <>
      <Title level={3}>异常管理</Title>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space wrap>
            <span>摄像头:</span>
            <Select
              style={{ width: 200 }}
              value={filterStreamId || undefined}
              onChange={(v) => updateFilter('stream_id', v || '')}
              allowClear
              placeholder="全部摄像头"
            >
              {streams.map((s) => (
                <Select.Option key={s.id} value={s.id}>
                  {s.name}
                </Select.Option>
              ))}
            </Select>
            <Text type="secondary">共 {total} 条异常</Text>
          </Space>
          <Space>
            <Popconfirm
              title="确认清空日志"
              description="确定要清空所有日志吗？此操作不可恢复。"
              onConfirm={handleClearLogs}
              okText="确定"
              cancelText="取消"
            >
              <Button
                icon={<ClearOutlined />}
                loading={clearingLogs}
              >
                清空日志
              </Button>
            </Popconfirm>
            <Popconfirm
              title={`确认删除 ${selectedRowKeys.length} 条记录`}
              description="确定要删除选中的记录吗？此操作不可恢复。"
              onConfirm={handleBatchDelete}
              okText="确定"
              cancelText="取消"
              disabled={selectedRowKeys.length === 0}
            >
              <Button
                danger
                icon={<DeleteOutlined />}
                loading={deleting}
                disabled={selectedRowKeys.length === 0}
              >
                批量删除 ({selectedRowKeys.length})
              </Button>
            </Popconfirm>
          </Space>
        </Space>
      </Card>

      <Table
        rowKey="id"
        columns={columns}
        dataSource={cycles}
        loading={loading}
        rowSelection={{
          selectedRowKeys,
          onChange: setSelectedRowKeys,
        }}
        pagination={{
          current: currentPage,
          pageSize: PAGE_SIZE,
          total,
          onChange: (page) => {
            const params = new URLSearchParams(searchParams);
            params.set('page', String(page));
            setSearchParams(params);
          },
          showSizeChanger: false,
          showTotal: (t) => `共 ${t} 条`,
        }}
        onRow={(record) => ({
          onClick: () => navigate(`/cycles/${record.id}`),
          style: { cursor: 'pointer' },
        })}
      />
    </>
  );
}
