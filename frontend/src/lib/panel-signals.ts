import { useQuery } from "@tanstack/react-query";
import type { Client, CloudflareTunnel, Incident, RoutingRevision, Server } from "./api-types";
import {
  clientsQuery,
  cloudflareTunnelsQuery,
  incidentsQuery,
  routingRevisionsQuery,
  serversQuery,
} from "./queries";

const LIMIT_WATCH_THRESHOLD = 0.8;

export interface LimitWatchClient {
  client: Client;
  ratio: number;
  remaining: number;
  exceeded: boolean;
}

export interface PanelSignals {
  activeIncidents: Incident[];
  criticalIncidents: number;
  latestRevision: RoutingRevision | undefined;
  appliedRevisions: number;
  unappliedServers: Server[];
  failingServers: Server[];
  cleanupTunnels: CloudflareTunnel[];
  limitWatchClients: LimitWatchClient[];
  loading: boolean;
}

export function selectLimitWatchClients(clients: Client[]): LimitWatchClient[] {
  const result: LimitWatchClient[] = [];
  for (const client of clients) {
    const limit = client.traffic_limit_bytes ?? 0;
    if (!client.enabled || limit <= 0) continue;
    const used = client.traffic_bytes ?? 0;
    const exceeded = used >= limit || client.status === "limit";
    const ratio = exceeded ? 1 : used / limit;
    if (!exceeded && ratio < LIMIT_WATCH_THRESHOLD) continue;
    result.push({
      client,
      ratio,
      remaining: Math.max(limit - used, 0),
      exceeded,
    });
  }
  return result.sort((left, right) => {
    if (left.exceeded !== right.exceeded) return left.exceeded ? -1 : 1;
    return right.ratio - left.ratio;
  });
}

export function usePanelSignals(): PanelSignals {
  const incidents = useQuery(incidentsQuery);
  const servers = useQuery(serversQuery);
  const revisions = useQuery(routingRevisionsQuery);
  const clients = useQuery(clientsQuery);
  const tunnels = useQuery(cloudflareTunnelsQuery);

  const activeIncidents = (incidents.data ?? []).filter(
    (incident) => incident.status !== "resolved",
  );
  const revisionList = revisions.data ?? [];
  const latestRevision = revisionList[0];
  const serverList = servers.data ?? [];
  const unappliedServers = latestRevision
    ? serverList.filter(
        (server) =>
          server.status !== "new" &&
          server.status !== "delete_pending" &&
          (server.revision_id ?? 0) < latestRevision.id,
      )
    : [];
  const failingServers = serverList.filter(
    (server) => server.status === "offline" || server.status === "degraded" || server.status === "failed",
  );
  const cleanupTunnels = (tunnels.data ?? []).filter(
    (tunnel) => tunnel.status === "cleanup_required",
  );

  return {
    activeIncidents,
    criticalIncidents: activeIncidents.filter((incident) => incident.severity === "critical").length,
    latestRevision,
    appliedRevisions: revisionList.filter((revision) => revision.status === "applied").length,
    unappliedServers,
    failingServers,
    cleanupTunnels,
    limitWatchClients: selectLimitWatchClients(clients.data ?? []),
    loading:
      incidents.isLoading ||
      servers.isLoading ||
      revisions.isLoading ||
      clients.isLoading ||
      tunnels.isLoading,
  };
}
