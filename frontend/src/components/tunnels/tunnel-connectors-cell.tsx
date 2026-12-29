import { useMutation, useQuery } from "@tanstack/react-query";
import { Plug, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { CloudflareConnectorStatusBadge } from "@/components/ui/status-badge";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { CloudflareTunnel } from "@/lib/api-types";
import { serversQuery } from "@/lib/queries";
import { useToast } from "@/lib/toast";

/** Серверы, которые нельзя ставить коннектором: удаляются или уже подключены. */
const UNAVAILABLE_SERVER_STATUSES = ["delete_pending", "deleting", "uninstalled"];

export interface TunnelConnectorJob {
  jobId: number;
  title: string;
}

interface TunnelConnectorsCellProps {
  tunnel: CloudflareTunnel;
  onJob: (job: TunnelConnectorJob) => void;
  onConnect: () => void;
}

/**
 * Коннекторы одного туннеля: список со статусами, добавление сервера панели и удаление.
 * Основной коннектор сервера туннеля неудаляем — его снимает удаление туннеля.
 */
export function TunnelConnectorsCell({ tunnel, onJob, onConnect }: TunnelConnectorsCellProps) {
  const { error: toastError } = useToast();
  const servers = useQuery(serversQuery);

  const connectedIds = new Set(tunnel.connectors.map((connector) => connector.server_id));
  const candidates = (servers.data ?? []).filter(
    (server) =>
      !UNAVAILABLE_SERVER_STATUSES.includes(server.status) &&
      server.id !== tunnel.server_id &&
      !connectedIds.has(server.id),
  );

  const add = useMutation({
    mutationFn: (serverId: number) => api.cloudflareTunnels.addConnector(tunnel.id, serverId),
    onSuccess: (response) => {
      const server = (servers.data ?? []).find((item) => item.id === response.server_id);
      onJob({
        jobId: response.job_id,
        title: `Коннектор на сервере «${server?.name ?? `#${response.server_id}`}»`,
      });
    },
    onError: (mutationError) =>
      toastError("Не удалось добавить сервер", errorMessage(mutationError)),
  });

  const remove = useMutation({
    mutationFn: (serverId: number) => api.cloudflareTunnels.removeConnector(tunnel.id, serverId),
    onSuccess: (response) => {
      const server = (servers.data ?? []).find((item) => item.id === response.server_id);
      onJob({
        jobId: response.job_id,
        title: `Снятие коннектора с сервера «${server?.name ?? `#${response.server_id}`}»`,
      });
    },
    onError: (mutationError) =>
      toastError("Не удалось убрать коннектор", errorMessage(mutationError)),
  });

  if (tunnel.config_src === "local") {
    return (
      <p className="rounded-[14px] border border-border bg-card-alt p-4 text-sm text-muted-foreground">
        Старая схема: туннель работает только на сервере панели. Пересоздайте его, чтобы запускать
        где угодно.
      </p>
    );
  }

  const busy = add.isPending || remove.isPending || tunnel.status === "deleting";

  return (
    <div className="space-y-4">
      {tunnel.connectors.length === 0 ? (
        <p className="rounded-[14px] border border-dashed border-border bg-card-alt/60 px-4 py-3 text-sm text-muted-foreground">
          Коннектор не подключён.
        </p>
      ) : (
        <ul className="space-y-2">
          {tunnel.connectors.map((connector) => (
            <li
              key={connector.server_id}
              className="flex items-start gap-2.5 rounded-[14px] border border-border bg-card-alt p-3"
            >
              <CloudflareConnectorStatusBadge status={connector.status} />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-foreground">
                  {connector.server_name ?? `сервер #${connector.server_id}`}
                </span>
                {connector.last_error ? (
                  <span
                    className="block truncate text-xs text-destructive"
                    title={connector.last_error}
                  >
                    {connector.last_error}
                  </span>
                ) : null}
              </span>
              {connector.server_id !== tunnel.server_id ? (
                <Button
                  variant="ghost"
                  size="icon"
                  className="size-7 shrink-0"
                  aria-label={`Убрать коннектор с сервера ${connector.server_name ?? `#${connector.server_id}`}`}
                  title="Убрать"
                  disabled={busy}
                  onClick={() => remove.mutate(connector.server_id)}
                >
                  <X className="size-3.5" />
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          variant="outline"
          size="sm"
          onClick={onConnect}
          disabled={tunnel.status === "deleting"}
        >
          <Plug className="size-3.5" />
          Подключить
        </Button>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="sm"
              disabled={busy || candidates.length === 0}
              title={candidates.length === 0 ? "Нет свободных серверов панели" : undefined}
            >
              <Plus className="size-3.5" />
              Добавить сервер
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuLabel>Коннектор на сервере панели</DropdownMenuLabel>
            <DropdownMenuSeparator />
            {candidates.map((server) => (
              <DropdownMenuItem key={server.id} onClick={() => add.mutate(server.id)}>
                {server.name}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    </div>
  );
}
