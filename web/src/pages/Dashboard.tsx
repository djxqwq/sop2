import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Row, Col, Card, Statistic, Typography, Spin, Badge, Tag } from 'antd';
import {
  VideoCameraOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  FieldTimeOutlined,
} from '@ant-design/icons';
import { fetchStats, fetchStreams } from '../api';
import type { Stats, Stream } from '../types';

const { Title } = Typography;

interface DashboardStreamGroup {
  key: string;
  name: string;
  sourceLabel: string;
  streams: Stream[];
  status: string;
  processNames: string[];
  algorithmModels: string[];
  fps: number | null;
  lastError: string | null;
  navigateTo: string;
}

function isLocalVideoSource(url: string) {
  const value = url.trim().toLowerCase();
  if (!value) return false;
  if (value.startsWith('file://')) return true;
  if (/^[a-z]:[\\/]/i.test(value)) return true;
  if (value.startsWith('/') || value.startsWith('~')) return true;
  return !/^[a-z][a-z0-9+.-]*:\/\//i.test(value);
}

function cameraGroupKey(stream: Stream) {
  if (isLocalVideoSource(stream.url)) return 'local-video';

  try {
    const parsed = new URL(stream.url);
    return `${parsed.protocol}//${parsed.host}${parsed.pathname}${parsed.search}`;
  } catch {
    return stream.url.trim() || stream.name;
  }
}

function uniqueValues(values: string[]) {
  return Array.from(new Set(values.filter(Boolean)));
}

function mergedStatus(streams: Stream[]) {
  if (streams.some((stream) => stream.status === 'running')) return 'running';
  if (streams.some((stream) => stream.status === 'error')) return 'error';
  return streams[0]?.status || 'stopped';
}

function buildDashboardStreamGroups(streams: Stream[]): DashboardStreamGroup[] {
  const groups = new Map<string, Stream[]>();

  streams.forEach((stream) => {
    const key = cameraGroupKey(stream);
    groups.set(key, [...(groups.get(key) || []), stream]);
  });

  return Array.from(groups.entries()).map(([key, groupStreams]) => {
    const localVideo = key === 'local-video';
    const first = groupStreams[0];
    const name = localVideo ? '本地视频' : first.name;
    const status = mergedStatus(groupStreams);

    return {
      key,
      name,
      sourceLabel: localVideo ? '本地视频源' : first.url,
      streams: groupStreams,
      status,
      processNames: uniqueValues(groupStreams.map((stream) => stream.process_name)),
      algorithmModels: uniqueValues(groupStreams.map((stream) => stream.algorithm_model)),
      fps: groupStreams.find((stream) => stream.fps !== null)?.fps ?? null,
      lastError: groupStreams.find((stream) => stream.last_error)?.last_error ?? null,
      navigateTo: groupStreams.length === 1 ? `/streams/${first.id}` : '/streams',
    };
  });
}

export default function Dashboard() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [streams, setStreams] = useState<Stream[]>([]);
  const [loading, setLoading] = useState(true);
  const navigate = useNavigate();

  useEffect(() => {
    Promise.all([fetchStats(), fetchStreams()])
      .then(([s, st]) => {
        setStats(s);
        setStreams(st);
      })
      .finally(() => setLoading(false));
  }, []);

  if (loading || !stats) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  const streamGroups = buildDashboardStreamGroups(streams);
  const onlineStreamGroups = streamGroups.filter((group) => group.status === 'running').length;

  return (
    <>
      <Title level={3}>总览</Title>

      <Row gutter={[16, 16]} style={{ marginBottom: 32 }}>
        <Col xs={12} sm={8} lg={4}>
          <Card size="small">
            <Statistic
              title="在线摄像头"
              value={onlineStreamGroups}
              suffix={`/ ${streamGroups.length}`}
              prefix={<VideoCameraOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={4}>
          <Card size="small">
            <Statistic title="今日周期" value={stats.today_cycles} prefix={<FieldTimeOutlined />} />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={4}>
          <Card size="small">
            <Statistic
              title="今日通过"
              value={stats.today_pass}
              styles={{ content: { color: '#22c55e' } }}
              prefix={<CheckCircleOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={4}>
          <Card size="small">
            <Statistic
              title="今日异常"
              value={stats.today_fail}
              styles={{ content: { color: '#ef4444' } }}
              prefix={<CloseCircleOutlined />}
            />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={4}>
          <Card size="small">
            <Statistic
              title="总通过率"
              value={`${stats.pass_rate.toFixed(1)}%`}
            />
          </Card>
        </Col>
        <Col xs={12} sm={8} lg={4}>
          <Card size="small">
            <Statistic title="总周期数" value={stats.total_cycles} />
          </Card>
        </Col>
      </Row>

      <Title level={4}>摄像头</Title>
      {streamGroups.length === 0 ? (
        <Card>暂无已配置的摄像头。请在 config.yaml 的 streams 段添加摄像头。</Card>
      ) : (
        <Row gutter={[16, 16]}>
          {streamGroups.map((group) => (
            <Col xs={24} sm={12} lg={8} key={group.key}>
              <Card
                hoverable
                onClick={() => navigate(group.navigateTo)}
                style={{ cursor: 'pointer' }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                  <Badge
                    status={
                      group.status === 'running'
                        ? 'success'
                        : group.status === 'error'
                        ? 'error'
                        : 'default'
                    }
                  />
                  <strong>{group.name}</strong>
                  {group.streams.length > 1 && <Tag>{group.streams.length} 条记录</Tag>}
                </div>
                <div style={{ fontSize: 13, color: '#5f6f89' }}>
                  <div>工序: {group.processNames.join('、') || '-'}</div>
                  <div>算法: {group.algorithmModels.join('、') || '-'}</div>
                  <div>状态: {group.status}</div>
                  <div style={{ wordBreak: 'break-all' }}>来源: {group.sourceLabel}</div>
                  {group.fps && <div>FPS: {group.fps.toFixed(1)}</div>}
                  {group.lastError && (
                    <div style={{ color: '#ef4444' }}>错误: {group.lastError}</div>
                  )}
                </div>
              </Card>
            </Col>
          ))}
        </Row>
      )}
    </>
  );
}
