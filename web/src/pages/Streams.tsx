import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Typography, Card, Alert, Space, Badge, Button, Row, Col, App, Popconfirm } from 'antd';
import {
  ReloadOutlined,
  ThunderboltOutlined,
  PauseCircleOutlined,
  HistoryOutlined,
  EyeOutlined,
  DeleteOutlined,
} from '@ant-design/icons';
import { fetchStreams } from '../api';
import type { Stream } from '../types';
import axios from 'axios';

const http = axios.create({ baseURL: '/api' });
const { Title, Text } = Typography;

export default function Streams() {
  const { message: messageApi } = App.useApp();
  const [streams, setStreams] = useState<Stream[]>([]);
  const [loading, setLoading] = useState(true);
  const [startingIds, setStartingIds] = useState<Set<string>>(new Set());
  const [frameVersions, setFrameVersions] = useState<Record<string, number>>({});
  const navigate = useNavigate();

  const loadStreams = () => fetchStreams().then(setStreams).finally(() => setLoading(false));

  useEffect(() => {
    loadStreams();
  }, []);

  useEffect(() => {
    const timer = setInterval(loadStreams, 5000);
    return () => clearInterval(timer);
  }, []);

  const handleStartDetect = async (stream: Stream) => {
    setStartingIds((prev) => new Set(prev).add(stream.id));
    try {
      const { data } = await http.post(`/streams/${stream.id}/start`);
      if (data.success) {
        messageApi.success('检测已启动');
        loadStreams();
      }
    } catch (error: any) {
      messageApi.error(error?.response?.data?.detail || '启动检测失败');
    } finally {
      setStartingIds((prev) => {
        const next = new Set(prev);
        next.delete(stream.id);
        return next;
      });
    }
  };

  const handleStopDetect = async (stream: Stream) => {
    try {
      const { data } = await http.post(`/streams/${stream.id}/stop`);
      if (data.success) {
        messageApi.success('检测已停止');
        loadStreams();
      }
    } catch (error: any) {
      messageApi.error(error?.response?.data?.detail || '停止检测失败');
    }
  };

  const handleDelete = async (stream: Stream) => {
    try {
      const { data } = await http.delete(`/streams/${stream.id}`);
      if (data.success) {
        messageApi.success('摄像头已删除');
        loadStreams();
      }
    } catch (error: any) {
      messageApi.error(error?.response?.data?.detail || '删除失败');
    }
  };

  const refreshFrame = (streamId: string) => {
    setFrameVersions((prev) => ({ ...prev, [streamId]: (prev[streamId] || 0) + 1 }));
  };

  return (
    <>
      <Title level={3}>摄像头管理</Title>
      <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>
        共 {streams.length} 个摄像头，{streams.filter((s) => s.status === 'running').length} 个正在检测
      </Text>

      <Row gutter={[16, 16]}>
        {streams.map((stream) => {
          const frameUrl = `/api/streams/${encodeURIComponent(stream.id)}/frame-stream?fps=10&delay_ms=500&v=${frameVersions[stream.id] || 0}`;
          const isRunning = stream.status === 'running';

          return (
            <Col key={stream.id} xs={24} sm={12} lg={8} xl={6}>
              <Card
                size="small"
                hoverable
                title={
                  <Space>
                    <span>{stream.name}</span>
                    {isRunning ? (
                      <Badge status="processing" text="检测中" />
                    ) : (
                      <Badge status="default" text="未运行" />
                    )}
                  </Space>
                }
                extra={
                  <Button
                    icon={<ReloadOutlined />}
                    size="small"
                    type="text"
                    onClick={(e) => {
                      e.stopPropagation();
                      refreshFrame(stream.id);
                    }}
                  />
                }
                styles={{ body: { padding: 0 } }}
                onClick={() => navigate(`/streams/${stream.id}/live`)}
                style={{
                  cursor: 'pointer',
                  transition: 'all 0.3s',
                }}
              >
                {/* 实时画面区域 - 点击可进入实时监控 */}
                <div style={{ background: '#000', minHeight: 180, position: 'relative' }}>
                  {isRunning ? (
                    <>
                      <img
                        src={frameUrl}
                        alt={`${stream.name} 实时画面`}
                        style={{
                          width: '100%',
                          height: 200,
                          objectFit: 'contain',
                          display: 'block',
                        }}
                        onError={(e) => {
                          (e.target as HTMLImageElement).style.display = 'none';
                        }}
                      />
                      <div style={{
                        position: 'absolute',
                        top: 8,
                        right: 8,
                        background: 'rgba(0,0,0,0.6)',
                        padding: '4px 8px',
                        borderRadius: 4,
                        color: '#fff',
                        fontSize: 12,
                      }}>
                        <EyeOutlined /> 点击进入实时监控
                      </div>
                    </>
                  ) : (
                    <div style={{
                      height: 200,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: '#666',
                    }}>
                      未运行
                    </div>
                  )}
                </div>

                {/* 操作按钮 */}
                <div style={{ padding: '8px 12px', display: 'flex', gap: 8, justifyContent: 'space-between' }} onClick={(e) => e.stopPropagation()}>
                  <div style={{ display: 'flex', gap: 8 }}>
                    {isRunning ? (
                      <>
                        <Button
                          size="small"
                          icon={<EyeOutlined />}
                          onClick={() => navigate(`/streams/${stream.id}/live`)}
                        >
                          实时监控
                        </Button>
                        <Button
                          size="small"
                          icon={<PauseCircleOutlined />}
                          onClick={() => handleStopDetect(stream)}
                        >
                          停止
                        </Button>
                      </>
                    ) : (
                      <>
                        <Button
                          type="primary"
                          size="small"
                          icon={<ThunderboltOutlined />}
                          loading={startingIds.has(stream.id)}
                          onClick={() => handleStartDetect(stream)}
                        >
                          开始检测
                        </Button>
                        <Button
                          size="small"
                          icon={<HistoryOutlined />}
                          onClick={() => navigate(`/streams/${stream.id}`)}
                        >
                          历史
                        </Button>
                      </>
                    )}
                  </div>
                  <Popconfirm
                    title="确定删除此摄像头？"
                    description="删除后将同时清除关联的异常报告、步骤明细和日志记录"
                    okText="确定"
                    cancelText="取消"
                    okButtonProps={{ danger: true }}
                    onConfirm={() => handleDelete(stream)}
                  >
                    <Button
                      size="small"
                      danger
                      icon={<DeleteOutlined />}
                    >
                      删除
                    </Button>
                  </Popconfirm>
                </div>

                {/* 错误信息 */}
                {stream.last_error && (
                  <Alert
                    type="error"
                    showIcon
                    message={stream.last_error}
                    style={{ margin: '0 12px 8px', fontSize: 12 }}
                  />
                )}
              </Card>
            </Col>
          );
        })}
      </Row>

      {streams.length === 0 && !loading && (
        <Alert
          type="info"
          showIcon
          message="暂无摄像头"
          description="请先在视频检测页面上传视频，系统会自动创建摄像头记录"
        />
      )}
    </>
  );
}
