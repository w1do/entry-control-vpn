import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CircleAlert,
  Cloud,
  Ellipsis,
  ExternalLink,
  KeyRound,
  Loader2,
  Pause,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  ScrollText,
  ShieldCheck,
  Square,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { useState } from "react";
import { JobDialog } from "@/components/common/job-dialog";
import { QueryState } from "@/components/common/query-state";
import { CloudflareSettingsDialog } from "@/components/tunnels/cloudflare-settings-dialog";
import { TunnelCreateDialog } from "@/components/tunnels/tunnel-create-dialog";
import { TunnelConnectorDialog } from "@/components/tunnels/tunnel-connector-dialog";
import {
  TunnelConnectorsCell,
  type TunnelConnectorJob,
} from "@/components/tunnels/tunnel-connectors-cell";
import { TunnelDeleteDialog } from "@/components/tunnels/tunnel-delete-dialog";
import { TunnelOperationsDialog } from "@/components/tunnels/tunnel-operations-dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { PageHeader } from "@/components/ui/page-header";
import { CloudflareTunnelStatusBadge } from "@/components/ui/status-badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type {
  CloudflareTunnel,
  CloudflareTunnelAction,
  CloudflareTunnelStatus,
} from "@/lib/api-types";
import { cloudflareSettingsQuery, cloudflareTunnelsQuery, queryKeys } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { cn, formatDateTime, formatRelative } from "@/lib/utils";

const ACTION_MESSAGES: Record<CloudflareTunnelAction, string> = {
  pause: "Туннель приостановлен",
  resume: "Туннель возобновлён",
  stop: "Сервис cloudflared остановлен",
};

const CHECKABLE_STATUSES: CloudflareTunnelStatus[] = [
  "active",
  "degraded",
  "awaiting_connector",
];

export function CloudflareTunnelsPage() {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const tunnels = useQuery(cloudflareTunnelsQuery);
  const settings = useQuery(cloudflareSettingsQuery);
  const [createOpen, setCreateOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<CloudflareTunnel | null>(null);
  const [operationsTarget, setOperationsTarget] = useState<CloudflareTunnel | null>(null);
  const [cleanupJob, setCleanupJob] = useState<{ id: number; title: string } | null>(null);
  const [connectorTargetId, setConnectorTargetId] = useState<number | null>(null);
  const [connectorJob, setConnectorJob] = useState<TunnelConnectorJob | null>(null);

  const connectorTunnel =
    (tunnels.data ?? []).find((tunnel) => tunnel.id === connectorTargetId) ?? null;

  const configured = Boolean(settings.data?.configured);

  const invalidateTunnels = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.cloudflareTunnels });
  };

  const action = useMutation({
    mutationFn: ({ id, actionName }: { id: number; actionName: CloudflareTunnelAction }) =>
      api.cloudflareTunnels.action(id, actionName),
    onSuccess: (_response, variables) => {
      // stop меняет статус всех туннелей сервера — перечитываем весь список.
      success(ACTION_MESSAGES[variables.actionName]);
      invalidateTunnels();
    },
    onError: (mutationError) =>
      toastError("Не удалось изменить туннель", errorMessage(mutationError)),
  });

  const check = useMutation({
    mutationFn: (id: number) => api.cloudflareTunnels.check(id),
    onSuccess: (response) => {
      if (response.tunnel.status === "active") {
        success("Адрес отвечает");
      } else if (response.tunnel.status === "awaiting_connector") {
        toastError(
          "Коннектор ещё не подключён",
          "Запустите коннектор на машине с приложением — команда в меню «Подключить коннектор»",
        );
      } else {
        toastError(
          "Адрес не отвечает",
          response.tunnel.error ?? "Проверьте приложение на узле и журнал операций",
        );
      }
      invalidateTunnels();
    },
    onError: (mutationError) =>
      toastError("Не удалось проверить туннель", errorMessage(mutationError)),
  });

  const cleanup = useMutation({
    mutationFn: (id: number) => api.cloudflareTunnels.cleanup(id),
    onSuccess: (response) => {
      setCleanupJob({ id: response.job_id, title: "Повторная очистка туннеля" });
      invalidateTunnels();
    },
    onError: (mutationError) =>
      toastError("Не удалось запустить очистку", errorMessage(mutationError)),
  });

  return (
    <div className="space-y-6">
      <PageHeader
        title="Туннели"
        description="Публикация портов серверов по HTTPS через Cloudflare Tunnel: вебхуки Telegram и другие сервисы без входящих портов и собственных сертификатов."
        actions={
          <>
            <Button variant="outline" onClick={() => setSettingsOpen(true)}>
              <KeyRound />
              API-токен Cloudflare
            </Button>
            <Button
              onClick={() => setCreateOpen(true)}
              disabled={!configured}
              title={configured ? undefined : "Сначала настройте API-токен Cloudflare"}
            >
              <Plus />
              Создать туннель
            </Button>
          </>
        }
      />

      {settings.data && !settings.data.configured ? (
        <Alert variant="warning">
          <TriangleAlert aria-hidden />
          <AlertTitle>Токен Cloudflare не настроен</AlertTitle>
          <AlertDescription className="space-y-2">
            <p>
              Без API-токена создание туннелей недоступно. Выпустите токен с правами на Cloudflare
              Tunnel и DNS и сохраните его в панели — он хранится зашифрованным.
            </p>
            <Button variant="outline" size="sm" onClick={() => setSettingsOpen(true)}>
              <KeyRound />
              Настроить токен
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}

      {settings.isError ? (
        <Alert variant="destructive">
          <CircleAlert aria-hidden />
          <AlertTitle>Не удалось загрузить настройки Cloudflare</AlertTitle>
          <AlertDescription className="space-y-2">
            <p>{errorMessage(settings.error)}</p>
            <Button variant="outline" size="sm" onClick={() => void settings.refetch()}>
              Повторить
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}

      {settings.data?.configured && settings.data.token_valid === false ? (
        <Alert variant="destructive">
          <CircleAlert aria-hidden />
          <AlertTitle>Cloudflare отклонил токен</AlertTitle>
          <AlertDescription className="space-y-2">
            <p>{settings.data.last_error ?? "Проверьте токен и сохраните его заново."}</p>
            <Button variant="outline" size="sm" onClick={() => setSettingsOpen(true)}>
              Исправить токен
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}

      {settings.data?.configured && settings.data.token_valid !== false ? (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/20 px-4 py-3 text-sm">
          <ShieldCheck className="size-4 text-success" aria-hidden />
          <span className="font-medium">Cloudflare подключён</span>
          {settings.data.api_token_masked ? (
            <span className="font-mono text-xs text-muted-foreground">
              {settings.data.api_token_masked}
            </span>
          ) : null}
          {settings.data.zone_name ? (
            <Badge variant="outline">{settings.data.zone_name}</Badge>
          ) : null}
          {settings.data.last_checked_at ? (
            <span className="text-xs text-muted-foreground">
              проверен {formatRelative(settings.data.last_checked_at)}
            </span>
          ) : null}
          <Button
            variant="ghost"
            size="sm"
            className="ml-auto"
            onClick={() => setSettingsOpen(true)}
          >
            Настройки
          </Button>
        </div>
      ) : null}

      <QueryState
        isLoading={tunnels.isLoading}
        isError={tunnels.isError}
        error={tunnels.error}
        onRetry={() => void tunnels.refetch()}
        rows={4}
      >
        {(tunnels.data ?? []).length === 0 ? (
          <EmptyState
            icon={Cloud}
            title="Туннелей пока нет"
            description="Создайте туннель: панель по SSH установит cloudflared, создаст туннель и DNS-запись в Cloudflare и выдаст постоянный HTTPS-адрес."
            action={
              <Button
                onClick={() => setCreateOpen(true)}
                disabled={!configured}
                title={configured ? undefined : "Сначала настройте API-токен Cloudflare"}
              >
                <Plus />
                Создать туннель
              </Button>
            }
          />
        ) : (
          <div className="rounded-xl border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Туннель</TableHead>
                  <TableHead>Где работает</TableHead>
                  <TableHead>HTTPS-адрес</TableHead>
                  <TableHead>Коннекторы</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>Создан</TableHead>
                  <TableHead className="w-10" aria-label="Действия" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {(tunnels.data ?? []).map((tunnel) => (
                  <TableRow key={tunnel.id}>
                    <TableCell>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{tunnel.name}</span>
                        {tunnel.config_src === "local" ? (
                          <Badge variant="muted">Старая схема</Badge>
                        ) : null}
                      </div>
                      <div className="text-xs text-muted-foreground">порт {tunnel.port}</div>
                    </TableCell>
                    <TableCell className="text-sm">
                      <div>
                        {tunnel.kind === "external" ? (
                          <Badge variant="outline">Внешний</Badge>
                        ) : (
                          (tunnel.server_name ?? `сервер #${tunnel.server_id}`)
                        )}
                      </div>
                      <div
                        className="max-w-56 truncate text-xs text-muted-foreground"
                        title={tunnel.origin_url}
                      >
                        {tunnel.origin_url}
                      </div>
                      {tunnel.connections !== null ? (
                        <div className="text-xs text-muted-foreground">
                          соединений: {tunnel.connections}
                        </div>
                      ) : null}
                    </TableCell>
                    <TableCell>
                      {tunnel.url && tunnel.hostname ? (
                        <div className="flex items-center gap-1">
                          <a
                            href={tunnel.url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-sm text-primary hover:underline"
                          >
                            {tunnel.hostname}
                            <ExternalLink className="size-3.5" aria-hidden />
                          </a>
                          <CopyButton
                            value={tunnel.url}
                            label=""
                            copiedLabel=""
                            size="icon"
                            variant="ghost"
                            className="size-7"
                            aria-label={`Скопировать адрес ${tunnel.hostname}`}
                          />
                        </div>
                      ) : (
                        <span className="text-sm text-muted-foreground">—</span>
                      )}
                    </TableCell>
                    <TableCell>
                      <TunnelConnectorsCell
                        tunnel={tunnel}
                        onJob={setConnectorJob}
                        onConnect={() => setConnectorTargetId(tunnel.id)}
                      />
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1">
                        <CloudflareTunnelStatusBadge status={tunnel.status} />
                        {tunnel.error ? (
                          <p
                            className={cn(
                              "max-w-56 text-xs line-clamp-2",
                              tunnel.status === "degraded" ? "text-warning" : "text-destructive",
                            )}
                            title={tunnel.error}
                          >
                            {tunnel.error}
                          </p>
                        ) : null}
                        {CHECKABLE_STATUSES.includes(tunnel.status) ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => check.mutate(tunnel.id)}
                            disabled={check.isPending}
                          >
                            {check.isPending ? (
                              <Loader2 className="animate-spin" />
                            ) : (
                              <RefreshCw />
                            )}
                            Проверить
                          </Button>
                        ) : null}
                        {tunnel.status === "cleanup_required" ? (
                          <Button
                            variant="outline"
                            size="sm"
                            onClick={() => cleanup.mutate(tunnel.id)}
                            disabled={cleanup.isPending}
                          >
                            {cleanup.isPending ? (
                              <Loader2 className="animate-spin" />
                            ) : (
                              <RotateCcw />
                            )}
                            Повторить очистку
                          </Button>
                        ) : null}
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="text-sm">{formatDateTime(tunnel.created_at)}</div>
                      <div className="text-xs text-muted-foreground">
                        {formatRelative(tunnel.created_at)}
                      </div>
                    </TableCell>
                    <TableCell>
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <Button
                            variant="ghost"
                            size="icon"
                            aria-label={`Действия для ${tunnel.name}`}
                            disabled={action.isPending}
                          >
                            <Ellipsis className="size-4" />
                          </Button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          {tunnel.status === "active" ? (
                            <DropdownMenuItem
                              onClick={() =>
                                action.mutate({ id: tunnel.id, actionName: "pause" })
                              }
                            >
                              <Pause className="size-4" />
                              Приостановить
                            </DropdownMenuItem>
                          ) : null}
                          {tunnel.status === "paused" || tunnel.status === "stopped" ? (
                            <DropdownMenuItem
                              onClick={() =>
                                action.mutate({ id: tunnel.id, actionName: "resume" })
                              }
                            >
                              <Play className="size-4" />
                              Возобновить
                            </DropdownMenuItem>
                          ) : null}
                          {tunnel.status === "active" || tunnel.status === "paused" ? (
                            <DropdownMenuItem
                              onClick={() =>
                                action.mutate({ id: tunnel.id, actionName: "stop" })
                              }
                            >
                              <Square className="size-4" />
                              Остановить сервис
                            </DropdownMenuItem>
                          ) : null}
                          {tunnel.status === "cleanup_required" ? (
                            <DropdownMenuItem onClick={() => cleanup.mutate(tunnel.id)}>
                              <RotateCcw className="size-4" />
                              Повторить очистку
                            </DropdownMenuItem>
                          ) : null}
                          <DropdownMenuItem onClick={() => setOperationsTarget(tunnel)}>
                            <ScrollText className="size-4" />
                            Журнал операций
                          </DropdownMenuItem>
                          {tunnel.status !== "creating" && tunnel.status !== "deleting" ? (
                            <>
                              <DropdownMenuSeparator />
                              <DropdownMenuItem
                                className="text-destructive focus:text-destructive"
                                onClick={() => setDeleteTarget(tunnel)}
                              >
                                <Trash2 className="size-4" />
                                Удалить
                              </DropdownMenuItem>
                            </>
                          ) : null}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </QueryState>

      <CloudflareSettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} />

      <TunnelCreateDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onConnectorRequest={setConnectorTargetId}
      />

      <TunnelConnectorDialog
        tunnel={connectorTunnel}
        open={connectorTunnel !== null}
        onOpenChange={(open) => {
          if (!open) setConnectorTargetId(null);
        }}
      />

      <TunnelDeleteDialog
        tunnel={deleteTarget}
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
      />

      <TunnelOperationsDialog
        tunnel={operationsTarget}
        open={operationsTarget !== null}
        onOpenChange={(open) => {
          if (!open) setOperationsTarget(null);
        }}
      />

      <JobDialog
        open={cleanupJob !== null}
        onOpenChange={(open) => {
          if (!open) setCleanupJob(null);
        }}
        jobId={cleanupJob?.id ?? null}
        title={cleanupJob?.title ?? "Задача"}
        onDone={() => {
          invalidateTunnels();
          success("Очистка завершена");
        }}
        onError={(message) => toastError("Очистка не завершена", message)}
      />

      <JobDialog
        open={connectorJob !== null}
        onOpenChange={(open) => {
          if (!open) setConnectorJob(null);
        }}
        jobId={connectorJob?.jobId ?? null}
        title={connectorJob?.title ?? "Коннектор"}
        description="Панель ставит cloudflared по SSH и ждёт появления коннектора в Cloudflare."
        onDone={() => {
          invalidateTunnels();
          success("Коннектор обновлён");
          setConnectorJob(null);
        }}
        onError={(message) => {
          invalidateTunnels();
          toastError("Коннектор не обновлён", message);
        }}
      />
    </div>
  );
}
