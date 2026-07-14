import { useState } from 'react';
import { Routes, Route, useNavigate, useLocation, Navigate } from 'react-router-dom';
import { Layout, Menu } from 'antd';
import {
  DashboardOutlined,
  VideoCameraOutlined,
  ExclamationCircleOutlined,
  PlayCircleOutlined,
} from '@ant-design/icons';
import Dashboard from './pages/Dashboard';
import Streams from './pages/Streams';
import StreamDetail from './pages/StreamDetail';
import Cycles from './pages/Cycles';
import CycleDetail from './pages/CycleDetail';
import StreamLive from './pages/StreamLive';
import VideoDetect from './pages/VideoDetect';

const { Content, Sider } = Layout;

const menuItems = [
  { key: '/dashboard', icon: <DashboardOutlined />, label: '总览' },
  { key: '/streams', icon: <VideoCameraOutlined />, label: '摄像头管理' },
  { key: '/cycles', icon: <ExclamationCircleOutlined />, label: '异常管理' },
  { key: '/video-detect', icon: <PlayCircleOutlined />, label: '视频检测' },
];

function App() {
  const navigate = useNavigate();
  const location = useLocation();
  const [collapsed, setCollapsed] = useState(false);

  const selectedKey = menuItems.find(
    (item) => location.pathname === item.key || location.pathname.startsWith(item.key + '/')
  )?.key ?? '/dashboard';

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider
        collapsible
        collapsed={collapsed}
        onCollapse={setCollapsed}
        width={200}
        breakpoint="lg"
        collapsedWidth={60}
        theme="light"
      >
        <div
          style={{
            height: 52,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontWeight: 700,
            fontSize: collapsed ? 12 : 15,
            color: '#0f5fd7',
            borderBottom: '1px solid #d6e4f0',
            whiteSpace: 'nowrap',
            overflow: 'hidden',
          }}
        >
          {collapsed ? 'SOP' : 'SOP 检测系统'}
        </div>
        <Menu
          theme="light"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={menuItems}
          onClick={({ key }) => navigate(key)}
        />
      </Sider>
      <Layout>
        <Content className="site-content">
          <Routes>
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/streams" element={<Streams />} />
            <Route path="/streams/:streamId" element={<StreamDetail />} />
            <Route path="/streams/:streamId/live" element={<StreamLive />} />
            <Route path="/cycles" element={<Cycles />} />
            <Route path="/cycles/:cycleId" element={<CycleDetail />} />
            <Route path="/video-detect" element={<VideoDetect />} />
          </Routes>
        </Content>
      </Layout>
    </Layout>
  );
}

export default App;
