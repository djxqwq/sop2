interface IssueListProps {
  issues?: string[] | null;
  limit?: number;
  inline?: boolean;
}

export default function IssueList({ issues, limit, inline = false }: IssueListProps) {
  const visibleIssues = (issues || []).slice(0, limit);
  if (visibleIssues.length === 0) return <>-</>;

  return (
    <div className={`anomaly-list${inline ? ' anomaly-list-inline' : ''}`}>
      {visibleIssues.map((issue) => (
        <span className="anomaly-pill" key={issue} title={issue}>
          {issue}
        </span>
      ))}
    </div>
  );
}
