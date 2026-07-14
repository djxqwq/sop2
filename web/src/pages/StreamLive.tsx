import { useCallback, useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  Alert,
  Badge,
  Button,
  Card,
  Col,
  Descriptions,
  Row,
  Space,
  Spin,
  Statistic,
  Table,
  Typography,
  Slider,
  message,
} from 'antd';
import {
  ArrowLeftOutlined,
  HistoryOutlined,
  ReloadOutlined,
  VideoCameraOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  StepBackwardOutlined,
  StepForwardOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { fetchCycle, fetchStream, fetchStreamLiveState } from '../api';
import AnomalyText from '../components/AnomalyText';
import IssueList from '../components/IssueList';
import { formatCycleStatus, cycleStatusColor } from '../status';
import { formatDateTime } from '../time';
import type { Cycle, CycleStep, Stream } from '../types';
import axios from 'axios';

const http = axios.create({ baseURL: '/api' });
const { Title, Text } = Typography;
const REFRESH_INTERVAL_MS = 1500;
const DEFAULT_LIVE_FRAME_FPS = 15;
const MAX_LIVE_FRAME_FPS = 25;
const LIVE_FRAME_DELAY_MS = 300;

function formatStreamStatus(status: string) {
  if (status === 'running') return '检测中';
  if (status === 'error') return '异常';
  if (status === 'stopped') return '未运行';
  if (status === 'completed') return '已完成';
  return status || '-';
}

function streamBadgeStatus(status: string) {
  if (status === 'running') return 'success';
  if (status === 'error') return 'error';
  return 'default';
}

function formatResolution(stream: Stream) {
  return stream.width && stream.height ? `${stream.width}x${stream.height}` : '-';
}

function resolveLiveFrameFps(stream: Stream) {
  const sourceFps = stream.fps && Number.isFinite(stream.fps)
    ? stream.fps
    : DEFAULT_LIVE_FRAME_FPS;
  return Math.min(MAX_LIVE_FRAME_FPS, Math.max(1, Math.round(sourceFps)));
}

function formatTime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

export default function StreamLive() {
  const { streamId } = useParams<{ streamId: string }>();
  const navigate = useNavigate();
  const [stream, setStream] = useState<Stream | null>(null);
  const [currentCycle, setCurrentCycle] = useState<Cycle | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [lastUpdatedAt, setLastUpdatedAt] = useState<Date | null>(null);
  const [frameStreamVersion, setFrameStreamVersion] = useState(0);
  const [frameAvailable, setFrameAvailable] = useState(true);

  // 播放控制状态
  const [isPaused, setIsPaused] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [totalTime, setTotalTime] = useState(0);
  const [frameVersion, setFrameVersion] = useState(0);

  const loadData = useCallback(async () => {
    if (!streamId) return;

    setRefreshing(true);
    try {
      const [streamData, liveState] = await Promise.all([
        fetchStream(streamId),
        fetchStreamLiveState(streamId),
      ]);

      const cycleDetail = liveState.current_cycle_id
        ? await fetchCycle(liveState.current_cycle_id)
        : null;

      setStream(streamData);
      setCurrentCycle(cycleDetail);
      setLastUpdatedAt(new Date());
      setLoadError(null);
    } catch {
      setLoadError('实时检测数据加载失败，请检查服务状态。');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [streamId]);

  // 获取播放进度
  const fetchProgress = useCallback(async () => {
    if (!streamId) return;
    try {
      const { data } = await http.get(`/streams/${streamId}/progress`);
      setCurrentTime(data.current_sec || 0);
      setTotalTime(data.total_sec || 0);
      setIsPaused(data.paused || false);
    } catch (error) {
      // 忽略错误，可能是 RTSP 流
    }
  }, [streamId]);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;

    const refresh = async () => {
      if (cancelled) return;
      await loadData();
      await fetchProgress();
      if (!cancelled) {
        timer = window.setTimeout(refresh, REFRESH_INTERVAL_MS);
      }
    };

    refresh();
    return () => {
      cancelled = true;
      if (timer !== undefined) {
        window.clearTimeout(timer);
      }
    };
  }, [loadData, fetchProgress]);

  // 播放控制函数
  const handlePause = async () => {
    if (!streamId) return;
    try {
      await http.post(`/streams/${streamId}/pause`);
      setIsPaused(true);
    } catch (error) {
      console.error('暂停失败', error);
    }
  };

  const handleResume = async () => {
    if (!streamId) return;
    try {
      await http.post(`/streams/${streamId}/resume`);
      setIsPaused(false);
    } catch (error) {
      console.error('恢复失败', error);
    }
  };

  const handleSeek = async (seconds: number) => {
    if (!streamId) return;
    try {
      await http.post(`/streams/${streamId}/seek?seconds=${seconds}`);
      setCurrentTime(seconds);
      setFrameVersion((v) => v + 1);
    } catch (error) {
      console.error('跳转失败', error);
    }
  };

  const handleSkipBackward = () => {
    handleSeek(Math.max(0, currentTime - 5));
  };

  const handleSkipForward = () => {
    handleSeek(Math.min(totalTime, currentTime + 5));
  };

  const stepColumns: ColumnsType<CycleStep> = [
    {
      title: '序号',
      key: 'index',
      width: 72,
      render: (_: unknown, __: CycleStep, index: number) => index + 1,
    },
    { title: '步骤名称', dataIndex: 'step_name', key: 'step_name' },
    {
      title: '检测时间',
      dataIndex: 'created_at',
      key: 'created_at',
      render: (value: string) => formatDateTime(value),
    },
    {
      title: '异常',
      dataIndex: 'anomaly',
      key: 'anomaly',
      render: (value: string | null) => (value ? <AnomalyText>{value}</AnomalyText> : '-'),
    },
  ];

  if (loading && !stream) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;
  if (!stream) return <Alert type="error" showIcon message={loadError || '摄像头未找到'} />;

  const currentSteps = currentCycle?.steps || [];
  const currentCycleLabel = currentCycle ? currentCycle.id : '-';
  const currentCycleStatus = currentCycle ? formatCycleStatus(currentCycle.status) : '-';
  const liveFrameFps = resolveLiveFrameFps(stream);
  const liveFrameUrl = `/api/streams/${encodeURIComponent(stream.id)}/frame-stream?fps=${liveFrameFps}&delay_ms=${LIVE_FRAME_DELAY_MS}&v=${frameStreamVersion}-${frameVersion}`;

  return (
    <>
      <Space style={{ marginBottom: 16 }}>
        <Button
          type="link"
          icon={<ArrowLeftOutlined />}
          onClick={() => navigate('/streams')}
          style={{ padding: 0 }}
        >
          返回摄像头管理
        </Button>
        <Button
          icon={<HistoryOutlined />}
          onClick={() => navigate(`/streams/${stream.id}`)}
        >
          历史数据
        </Button>
      </Space>

      <div className="stream-live-title-row">
        <Title level={3} style={{ margin: 0 }}>
          <VideoCameraOutlined /> 实时检测 - {stream.name}
        </Title>
        <Space>
          <Text type="secondary">
            最近刷新: {lastUpdatedAt ? formatDateTime(lastUpdatedAt.toISOString()) : '-'}
          </Text>
          <Button
            icon={<ReloadOutlined />}
            loading={refreshing}
            onClick={() => {
              setFrameAvailable(true);
              setFrameStreamVersion((version) => version + 1);
              void loadData();
            }}
          >
            刷新
          </Button>
        </Space>
      </div>

      {loadError && (
        <Alert
          type="warning"
          showIcon
          message={loadError}
          style={{ marginBottom: 16 }}
        />
      )}

      {/* 左右两栏布局：左边视频+控制，右边状态信息 */}
      <Row gutter={[16, 16]}>
        {/* 左侧：视频画面 + 播放控制 */}
        <Col xs={24} lg={16}>
          <Card title="实时画面" style={{ marginBottom: 16 }}>
            {!frameAvailable && (
              <Alert
                type="info"
                showIcon
                message={stream.status === 'running' ? '暂无实时画面' : '检测未运行，请点击下方按钮开始检测'}
                style={{ marginBottom: 12 }}
              />
            )}
            <img
              className="stream-live-frame"
              src={liveFrameUrl}
              alt={`${stream.name} 实时检测画面`}
              onLoad={() => setFrameAvailable(true)}
              onError={() => setFrameAvailable(false)}
            />

            {/* 播放控制栏 */}
            <div style={{ marginTop: 16, padding: '12px 16px', background: '#f5f5f5', borderRadius: 8 }}>
              <Slider
                min={0}
                max={totalTime || 100}
                value={currentTime}
                onChange={handleSeek}
                tooltip={{ formatter: (value) => formatTime(value || 0) }}
                style={{ marginBottom: 12 }}
              />

              <Space size="large" style={{ width: '100%', justifyContent: 'space-between' }}>
                <Space>
                  <Button icon={<StepBackwardOutlined />} onClick={handleSkipBackward} title="后退5秒">-5s</Button>
                  {isPaused ? (
                    <Button type="primary" icon={<PlayCircleOutlined />} onClick={handleResume} size="large">播放</Button>
                  ) : (
                    <Button type="primary" icon={<PauseCircleOutlined />} onClick={handlePause} size="large">暂停</Button>
                  )}
                  <Button icon={<StepForwardOutlined />} onClick={handleSkipForward} title="快进5秒">+5s</Button>
                  {stream.status !== 'running' && (
                    <Button
                      type="primary"
                      icon={<ThunderboltOutlined />}
                      onClick={async () => {
                        try { await http.post(`/streams/${streamId}/start`); loadData(); }
                        catch (error) { console.error('启动检测失败', error); }
                      }}
                    >
                      开始检测
                    </Button>
                  )}
                </Space>
                <Space>
                  <span style={{ color: '#666' }}>
                    {formatTime(currentTime)} / {formatTime(totalTime)}
                  </span>
                </Space>
              </Space>
            </div>
          </Card>

          {/* 异常行为描述 */}
          {currentCycle?.issues && currentCycle.issues.length > 0 && (
            <Card title="当前异常行为描述" style={{ marginBottom: 16 }}>
              <IssueList issues={currentCycle.issues} />
            </Card>
          )}

          {/* 摄像头信息 */}
          <Card size="small" title="摄像头信息" style={{ marginBottom: 16 }}>
            <Descriptions column={2} size="small" bordered={false}>
              <Descriptions.Item label="工序">{stream.process_name || '-'}</Descriptions.Item>
              <Descriptions.Item label="算法模型">{stream.algorithm_model || '-'}</Descriptions.Item>
              <Descriptions.Item label="场所">{stream.location || '-'}</Descriptions.Item>
              <Descriptions.Item label="FPS">{stream.fps ? stream.fps.toFixed(1) : '-'}</Descriptions.Item>
              <Descriptions.Item label="分辨率">{formatResolution(stream)}</Descriptions.Item>
              <Descriptions.Item label="最后帧">{formatDateTime(stream.last_frame_at)}</Descriptions.Item>
              <Descriptions.Item label="视频源" span={2}>{stream.url}</Descriptions.Item>
            </Descriptions>
          </Card>
        </Col>

        {/* 右侧：状态信息 + 步骤明细 */}
        <Col xs={24} lg={8}>
          {/* 检测状态 */}
          <Card size="small" style={{ marginBottom: 16 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <span style={{ fontSize: 14, color: '#666' }}>检测状态</span>
              <Badge status={streamBadgeStatus(stream.status)} text={formatStreamStatus(stream.status)} />
            </div>
          </Card>

          {/* 当前流程指标 */}
          <Row gutter={[8, 8]} style={{ marginBottom: 16 }}>
            <Col span={12}>
              <Card size="small">
                <div className="stream-live-metric-title">当前流程</div>
                <div className="stream-live-cycle-id" title={currentCycle?.id || undefined} style={{ fontSize: 12 }}>
                  {currentCycleLabel}
                </div>
              </Card>
            </Col>
            <Col span={12}>
              <Card size="small">
                <Statistic
                  title="流程状态"
                  value={currentCycleStatus}
                  valueStyle={{ fontSize: 16, color: currentCycle ? cycleStatusColor(currentCycle.status) : undefined }}
                />
              </Card>
            </Col>
            <Col span={12}>
              <Card size="small">
                <Statistic title="已记录步骤" value={currentSteps.length} />
              </Card>
            </Col>
            <Col span={12}>
              <Card size="small">
                <Statistic
                  title="当前步骤"
                  value={currentSteps.length > 0 ? currentSteps[currentSteps.length - 1].step_name : '-'}
                  valueStyle={{ fontSize: 14 }}
                />
              </Card>
            </Col>
          </Row>

          {/* 实时步骤明细 */}
          <Card
            title="实时步骤明细"
            style={{ marginBottom: 16 }}
            extra={
              <Button
                size="small"
                danger
                onClick={async () => {
                  try {
                    const { data } = await http.post(`/streams/${streamId}/reset-detection`);
                    if (data.success) {
                      message.success('检测已重置');
                      loadData();
                    }
                  } catch (error: any) {
                    message.error(error?.response?.data?.detail || '重置失败');
                  }
                }}
              >
                清空日志
              </Button>
            }
          >
            <Table
              rowKey="id"
              columns={stepColumns}
              dataSource={currentSteps}
              pagination={false}
              size="small"
              locale={{ emptyText: '暂无实时步骤数据' }}
              rowClassName={(step) => (step.anomaly ? 'ant-table-row-anomaly' : '')}
            />
          </Card>
        </Col>
      </Row>
    </>
  );
}
