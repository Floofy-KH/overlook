interface LoadingStatusProps {
  children: string;
  className?: string;
}

export function LoadingStatus({ children, className }: LoadingStatusProps) {
  return (
    <span className={`loading-status${className ? ` ${className}` : ""}`} role="status">
      <span className="loading-spinner" aria-hidden="true" />
      {children}
    </span>
  );
}
