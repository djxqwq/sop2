import type { ReactNode } from 'react';

interface AnomalyTextProps {
  children: ReactNode;
  className?: string;
}

export default function AnomalyText({ children, className = '' }: AnomalyTextProps) {
  return <span className={`anomaly-text ${className}`.trim()}>{children}</span>;
}
