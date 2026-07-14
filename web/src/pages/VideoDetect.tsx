import { useState, useEffect, useCallback, useRef } from 'react';
import { Card, Space, Tag, Modal, Popconfirm, Button, Progress, Table, App, Badge, Upload, Slider } from 'antd';
import {
  PlayCircleOutlined,
  DeleteOutlined,
  VideoCameraOutlined,
  InboxOutlined,
  ThunderboltOutlined,
  PauseCircleOutlined,
  ExclamationCircleOutlined,
  StepBackwardOutlined,
  StepForwardOutlined,
  EyeOutlined,
} from '@ant-design/icons';
import type { UploadProps, TableColumnsType } from 'antd';
import { useNavigate } from 'react-router-dom';
import axios from 'axios';

const http = axios.create({ baseURL: '/api' });

interface VideoInfo {
  id: string;
  filename: string;
  path: string;
  size: number;
  duration?: number;
  uploaded_at: string;
  stream_id?: string;
  stream_status?: string;
}

function formatFileSize(bytes: number): string {
  if (bytes === 0) return '0 B';
  const k = 1024;
  const sizes = ['B', 'KB', 'MB', 'GB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i];
}

function formatDuration(seconds?: number): string {
  if (!seconds) return '-';
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

function formatTime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, '0')}`;
}

function statusTag(status?: string) {
  if (status === 'running') return <Badge status="processing" text="检测中" />;
  if (status === 'stopped') return <Badge status="default" text="已停止" />;
  if (status === 'error') return <Badge status="error" text="异常" />;
  if (status === 'completed') return <Badge status="success" text="已完成" />;
  return <Badge status="default" text="未检测" />;
}

function VideoDetect() {
  const { message: messageApi } = App.useApp();
  const navigate = useNavigate();
  const [videos, setVideos] = useState<VideoInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [playingVideo, setPlayingVideo] = useState<VideoInfo | null>(null);
  const [playerVisible, setPlayerVisible] = useState(false);
  const [startingIds, setStartingIds] = useState<Set<string>>(new Set());

  // 视频播放控制
  const videoRef = useRef<HTMLVideoElement>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);

  const fetchVideos = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await http.get('/videos');
      setVideos(data.videos || []);
    } catch (error) {
      messageApi.error('获取视频列表失败');
    } finally {
      setLoading(false);
    }
  }, [messageApi]);

  useEffect(() => {
    fetchVideos();
  }, [fetchVideos]);

  // 每 5 秒自动刷新检测状态
  useEffect(() => {
    const timer = setInterval(fetchVideos, 5000);
    return () => clearInterval(timer);
  }, [fetchVideos]);

  const handleDelete = async (video: VideoInfo) => {
    try {
      await http.delete(`/videos/${video.id}`);
      messageApi.success('视频已删除');
      fetchVideos();
    } catch (error) {
      messageApi.error('删除失败');
    }
  };

  const handleStartDetect = async (video: VideoInfo) => {
    setStartingIds((prev) => new Set(prev).add(video.id));
    try {
      const { data } = await http.post(`/videos/${video.id}/start-detect`);
      if (data.success) {
        messageApi.success(`检测已启动！`);
        fetchVideos();
      }
    } catch (error: any) {
      const msg = error?.response?.data?.detail || '启动检测失败';
      messageApi.error(msg);
    } finally {
      setStartingIds((prev) => {
        const next = new Set(prev);
        next.delete(video.id);
        return next;
      });
    }
  };

  const handleStopDetect = async (video: VideoInfo) => {
    try {
      const { data } = await http.post(`/videos/${video.id}/stop-detect`);
      if (data.success) {
        messageApi.success('检测已停止');
        fetchVideos();
      }
    } catch (error: any) {
      messageApi.error(error?.response?.data?.detail || '停止检测失败');
    }
  };

  const handlePlay = (video: VideoInfo) => {
    setPlayingVideo(video);
    setPlayerVisible(true);
    setIsPlaying(false);
    setCurrentTime(0);
  };

  const handlePlayerClose = () => {
    setPlayerVisible(false);
    setPlayingVideo(null);
    if (videoRef.current) {
      videoRef.current.pause();
    }
  };

  // 视频播放控制函数
  const togglePlay = () => {
    if (!videoRef.current) return;
    if (isPlaying) {
      videoRef.current.pause();
    } else {
      videoRef.current.play();
    }
    setIsPlaying(!isPlaying);
  };

  const handleSeek = (value: number) => {
    if (!videoRef.current) return;
    videoRef.current.currentTime = value;
    setCurrentTime(value);
  };

  const handleSkipBackward = () => {
    if (!videoRef.current) return;
    videoRef.current.currentTime = Math.max(0, videoRef.current.currentTime - 5);
  };

  const handleSkipForward = () => {
    if (!videoRef.current) return;
    videoRef.current.currentTime = Math.min(duration, videoRef.current.currentTime + 5);
  };

  const handleTimeUpdate = () => {
    if (!videoRef.current) return;
    setCurrentTime(videoRef.current.currentTime);
  };

  const handleLoadedMetadata = () => {
    if (!videoRef.current) return;
    setDuration(videoRef.current.duration);
  };

  const uploadProps: UploadProps = {
    name: 'files',
    multiple: true,
    action: '/api/videos/upload',
    accept: 'video/*',
    onChange(info) {
      const { status } = info.file;
      if (status === 'uploading') setUploading(true);
      if (status === 'done') {
        setUploading(false);
        messageApi.success(`${info.file.name} 上传成功`);
        fetchVideos();
      } else if (status === 'error') {
        setUploading(false);
        messageApi.error(`${info.file.name} 上传失败`);
      }
    },
    onDrop(e) {
      console.log('Dropped files', e.dataTransfer.files);
    },
  };

  const columns: TableColumnsType<VideoInfo> = [
    {
      title: '文件名',
      dataIndex: 'filename',
      key: 'filename',
      render: (text: string) => (
        <Space>
          <VideoCameraOutlined style={{ color: '#1677ff' }} />
          {text}
        </Space>
      ),
    },
    {
      title: '大小',
      dataIndex: 'size',
      key: 'size',
      width: 100,
      render: (size: number) => <Tag>{formatFileSize(size)}</Tag>,
    },
    {
      title: '时长',
      dataIndex: 'duration',
      key: 'duration',
      width: 80,
      render: (v?: number) => formatDuration(v),
    },
    {
      title: '检测状态',
      dataIndex: 'stream_status',
      key: 'stream_status',
      width: 110,
      render: (status?: string) => statusTag(status),
    },
    {
      title: '操作',
      key: 'action',
      width: 280,
      render: (_, record) => (
        <Space wrap>
          {record.stream_status === 'running' ? (
            <Button
              size="small"
              icon={<PauseCircleOutlined />}
              onClick={() => handleStopDetect(record)}
            >
              停止
            </Button>
          ) : (
            <Button
              type="primary"
              size="small"
              icon={<ThunderboltOutlined />}
              loading={startingIds.has(record.id)}
              onClick={() => handleStartDetect(record)}
            >
              开始检测
            </Button>
          )}
          {record.stream_id && (
            <Button
              size="small"
              icon={<EyeOutlined />}
              onClick={() => navigate(`/streams/${record.stream_id}/live`)}
            >
              实时监控
            </Button>
          )}
          <Button
            size="small"
            icon={<PlayCircleOutlined />}
            onClick={() => handlePlay(record)}
          >
            播放原视频
          </Button>
          <Popconfirm
            title="确定要删除这个视频吗？"
            onConfirm={() => handleDelete(record)}
            okText="确定"
            cancelText="取消"
          >
            <Button size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  const runningCount = videos.filter((v) => v.stream_status === 'running').length;

  return (
    <div style={{ padding: 24 }}>
      <Card
        title={
          <Space>
            <span>视频检测</span>
            {runningCount > 0 && (
              <Tag color="processing">正在检测 {runningCount} 个视频</Tag>
            )}
          </Space>
        }
        extra={
          <Button
            icon={<ExclamationCircleOutlined />}
            onClick={() => navigate('/cycles')}
          >
            查看异常管理
          </Button>
        }
        style={{ marginBottom: 16 }}
      >
        <Upload.Dragger {...uploadProps} showUploadList={false}>
          <p className="ant-upload-drag-icon">
            <InboxOutlined />
          </p>
          <p className="ant-upload-text">点击或拖拽视频文件到此区域上传</p>
          <p className="ant-upload-hint">
            支持 MP4、AVI、MOV、MKV、WMV、FLV 格式，可一次上传多个文件
          </p>
        </Upload.Dragger>
        {uploading && <Progress percent={0} status="active" style={{ marginTop: 16 }} />}
      </Card>

      <Card title={`已上传视频 (${videos.length})`}>
        <Table
          columns={columns}
          dataSource={videos}
          rowKey="id"
          loading={loading}
          pagination={false}
          locale={{ emptyText: '暂无视频文件，请上传视频开始检测' }}
        />
      </Card>

      <Modal
        title={playingVideo?.filename}
        open={playerVisible}
        onCancel={handlePlayerClose}
        footer={null}
        width={900}
      >
        {playingVideo && (
          <div>
            <video
              ref={videoRef}
              style={{ width: '100%', maxHeight: 500, background: '#000', borderRadius: 8 }}
              src={`/api/videos/${playingVideo.id}/play`}
              onTimeUpdate={handleTimeUpdate}
              onLoadedMetadata={handleLoadedMetadata}
              onEnded={() => setIsPlaying(false)}
            />

            {/* 自定义播放控制 */}
            <div style={{ marginTop: 16, padding: '12px 16px', background: '#f5f5f5', borderRadius: 8 }}>
              {/* 进度条 */}
              <Slider
                min={0}
                max={duration || 100}
                value={currentTime}
                onChange={handleSeek}
                tooltip={{ formatter: (value) => formatTime(value || 0) }}
                style={{ marginBottom: 12 }}
              />

              {/* 控制按钮 */}
              <Space size="large" style={{ width: '100%', justifyContent: 'space-between' }}>
                <Space>
                  <Button
                    icon={<StepBackwardOutlined />}
                    onClick={handleSkipBackward}
                    title="后退5秒"
                  >
                    -5s
                  </Button>
                  <Button
                    type="primary"
                    icon={isPlaying ? <PauseCircleOutlined /> : <PlayCircleOutlined />}
                    onClick={togglePlay}
                    size="large"
                  >
                    {isPlaying ? '暂停' : '播放'}
                  </Button>
                  <Button
                    icon={<StepForwardOutlined />}
                    onClick={handleSkipForward}
                    title="快进5秒"
                  >
                    +5s
                  </Button>
                </Space>
                <Space>
                  <span style={{ color: '#666' }}>
                    {formatTime(currentTime)} / {formatTime(duration)}
                  </span>
                </Space>
              </Space>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}

export default VideoDetect;
