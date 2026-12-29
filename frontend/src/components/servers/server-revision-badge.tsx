import { StatusBadge, type StatusTone } from "@/components/ui/status-badge";
import type { Server } from "@/lib/api-types";

export interface ServerRevisionState {
  label: string;
  tone: StatusTone;
}

export function isServerRevisionBehind(server: Server, latestRevisionId?: number): boolean {
  if (latestRevisionId === undefined) return false;
  if (server.status === "new" || server.status === "delete_pending") return false;
  return (server.revision_id ?? 0) < latestRevisionId;
}

export function serverRevisionState(server: Server, latestRevisionId?: number): ServerRevisionState {
  const revisionId = server.revision_id ?? null;
  if (server.status === "new" || server.status === "delete_pending") {
    return revisionId === null
      ? { label: "Ревизия не назначена", tone: "muted" }
      : { label: `Ревизия #${revisionId}`, tone: "muted" };
  }
  if (revisionId === null) {
    return latestRevisionId === undefined
      ? { label: "Ревизий ещё нет", tone: "muted" }
      : { label: `Отстаёт от #${latestRevisionId}`, tone: "warning" };
  }
  if (latestRevisionId === undefined) {
    return { label: `Ревизия #${revisionId}`, tone: "muted" };
  }
  if (revisionId < latestRevisionId) {
    return { label: `Ревизия #${revisionId} · отстаёт от #${latestRevisionId}`, tone: "warning" };
  }
  return { label: `Ревизия #${revisionId} · применена`, tone: "success" };
}

export function ServerRevisionBadge({
  server,
  latestRevisionId,
}: {
  server: Server;
  latestRevisionId?: number;
}) {
  const state = serverRevisionState(server, latestRevisionId);
  return <StatusBadge tone={state.tone}>{state.label}</StatusBadge>;
}
