import type { ReactNode } from "react";
import {
  cloudflareConnectorStatusLabel,
  cloudflareTunnelStatusLabel,
  exitHealthLabel,
  jobStatusLabel,
  revisionStatusLabel,
  serverStatusLabel,
  cn,
} from "@/lib/utils";

export type StatusTone = "success" | "warning" | "destructive" | "muted" | "primary";

const TONE_CLASSES: Record<StatusTone, string> = {
  success: "border-success/30 bg-success/10 text-success",
  warning: "border-warning/30 bg-warning/10 text-warning",
  destructive: "border-destructive/30 bg-destructive/10 text-destructive",
  muted: "border-border bg-card-alt text-muted-foreground",
  primary: "border-primary/40 bg-primary/15 text-primary",
};

interface StatusBadgeProps {
  tone?: StatusTone;
  children: ReactNode;
  dot?: boolean;
  className?: string;
}

export function StatusBadge({ tone = "muted", children, dot = true, className }: StatusBadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border px-3 py-1.5 text-[12.5px] font-medium leading-none [&_svg]:size-3.5 [&_svg]:shrink-0",
        TONE_CLASSES[tone],
        className,
      )}
    >
      {dot ? <span className="size-2 rounded-full bg-current" aria-hidden /> : null}
      {children}
    </span>
  );
}

const SERVER_TONES: Record<string, StatusTone> = {
  new: "muted",
  provisioning: "primary",
  online: "success",
  degraded: "warning",
  offline: "destructive",
  delete_pending: "warning",
  failed: "destructive",
};

const HEALTH_TONES: Record<string, StatusTone> = {
  up: "success",
  down: "destructive",
  unknown: "muted",
};

const JOB_TONES: Record<string, StatusTone> = {
  queued: "muted",
  running: "primary",
  succeeded: "success",
  failed: "destructive",
  cancelled: "warning",
};

const REVISION_TONES: Record<string, StatusTone> = {
  pending: "warning",
  applied: "success",
  failed: "destructive",
};

const SEVERITY_TONES: Record<string, StatusTone> = {
  info: "muted",
  warning: "warning",
  critical: "destructive",
};

const TUNNEL_TONES: Record<string, StatusTone> = {
  creating: "primary",
  active: "success",
  degraded: "warning",
  awaiting_connector: "primary",
  paused: "warning",
  stopped: "muted",
  deleting: "warning",
  cleanup_required: "destructive",
};

const CONNECTOR_TONES: Record<string, StatusTone> = {
  installing: "primary",
  active: "success",
  failed: "destructive",
  removing: "warning",
};

const SEVERITY_LABELS: Record<string, string> = {
  info: "Инфо",
  warning: "Внимание",
  critical: "Критично",
};

export function ServerStatusBadge({ status }: { status: string }) {
  return <StatusBadge tone={SERVER_TONES[status] ?? "muted"}>{serverStatusLabel(status)}</StatusBadge>;
}

export function ExitHealthBadge({ health }: { health: string }) {
  return <StatusBadge tone={HEALTH_TONES[health] ?? "muted"}>{exitHealthLabel(health)}</StatusBadge>;
}

export function JobStatusBadge({ status }: { status: string }) {
  return <StatusBadge tone={JOB_TONES[status] ?? "muted"}>{jobStatusLabel(status)}</StatusBadge>;
}

export function RevisionStatusBadge({ status }: { status: string }) {
  return <StatusBadge tone={REVISION_TONES[status] ?? "muted"}>{revisionStatusLabel(status)}</StatusBadge>;
}

export function IncidentSeverityBadge({ severity }: { severity: string }) {
  return (
    <StatusBadge tone={SEVERITY_TONES[severity] ?? "muted"}>
      {SEVERITY_LABELS[severity] ?? severity}
    </StatusBadge>
  );
}

export function CloudflareTunnelStatusBadge({ status }: { status: string }) {
  return (
    <StatusBadge tone={TUNNEL_TONES[status] ?? "muted"}>{cloudflareTunnelStatusLabel(status)}</StatusBadge>
  );
}

export function CloudflareConnectorStatusBadge({ status }: { status: string }) {
  return (
    <StatusBadge tone={CONNECTOR_TONES[status] ?? "muted"}>
      {cloudflareConnectorStatusLabel(status)}
    </StatusBadge>
  );
}
