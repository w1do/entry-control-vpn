import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearch } from "@tanstack/react-router";
import {
  ArrowRight,
  CircleAlert,
  Cloud,
  Copy,
  Ellipsis,
  ExternalLink,
  KeyRound,
  Loader2,
  Pause,
  Play,
  Plug,
  Plus,
  RefreshCw,
  RotateCcw,
  ScrollText,
  Search,
  ShieldCheck,
  Square,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { useMemo, useState } from "react";
import { JobDialog } from "@/components/common/job-dialog";
import { QueryState } from "@/components/common/query-state";
import { ListPage } from "@/components/domain/list-page";
import { ListRow } from "@/components/domain/list-row";
import { ReminderCard, type ReminderItem } from "@/components/domain/reminder-card";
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
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { CloudflareTunnelStatusBadge } from "@/components/ui/status-badge";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type {
  CloudflareTunnel,
  CloudflareTunnelAction,
  CloudflareTunnelStatus,
} from "@/lib/api-types";
import { cloudflareSettingsQuery, cloudflareTunnelsQuery, queryKeys } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import {
  cn,
  cloudflareTunnelStatusLabel,
  copyToClipboard,
  formatRelative,
} from "@/lib/utils";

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

const STATUS_FILTERS: CloudflareTunnelStatus[] = [
  "active",
  "degraded",
  "awaiting_connector",
  "paused",
  "stopped",
  "cleanup_required",
  "creating",
  "deleting",
];

type StatusFilter = "all" | CloudflareTunnelStatus;

function tunnelLocation(tunnel: CloudflareTunnel): string {
  if (tunnel.server_name) return tunnel.server_name;
  return tunnel.kind === "external" ? "Внешний туннель" : `сервер #${tunnel.server_id}`;
}

export function CloudflareTunnelsPage() {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const tunnels = useQuery(cloudflareTunnelsQuery);
  const settings = useQuery(cloudflareSettingsQuery);
  const search = useSearch({ from: "/_app/cloudflare-tunnels" });
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(search.status ?? "all");
  const [createOpen, setCreateOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<CloudflareTunnel | null>(null);
  const [operationsTarget, setOperationsTarget] = useState<CloudflareTunnel | null>(null);
  const [connectorsTargetId, setConnectorsTargetId] = useState<number | null>(null);
  const [cleanupJob, setCleanupJob] = useState<{ id: number; title: string } | null>(null);
  const [connectorTargetId, setConnectorTargetId] = useState<number | null>(null);
  const [connectorJob, setConnectorJob] = useState<TunnelConnectorJob | null>(null);

  const tunnelList = tunnels.data ?? [];
  const connectorsTunnel = tunnelList.find((tunnel) => tunnel.id === connectorsTargetId) ?? null;
  const connectorTunnel = tunnelList.find((tunnel) => tunnel.id === connectorTargetId) ?? null;

  const configured = Boolean(settings.data?.configured);
  const tokenRejected = Boolean(settings.data?.configured) && settings.data?.token_valid === false;

  const filteredTunnels = useMemo(() => {
    const term = query.trim().toLowerCase();
    return tunnelList.filter((tunnel) => {
      if (statusFilter !== "all" && tunnel.status !== statusFilter) return false;
      if (!term) return true;
      const haystack = [
        tunnel.name,
        tunnel.server_name ?? "",
        tunnel.hostname ?? "",
        tunnel.origin_url,
        String(tunnel.port),
        cloudflareTunnelStatusLabel(tunnel.status),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(term);
    });
  }, [tunnelList, query, statusFilter]);

  const cleanupTunnels = tunnelList.filter((tunnel) => tunnel.status === "cleanup_required");
  const degradedTunnels = tunnelList.filter((tunnel) => tunnel.status === "degraded");

  const cleanupItems: ReminderItem[] = cleanupTunnels.map((tunnel) => ({
    id: tunnel.id,
    title: tunnel.name,
    meta: tunnel.error ?? tunnelLocation(tunnel),
    tone: "destructive",
  }));
  const degradedItems: ReminderItem[] = degradedTunnels.map((tunnel) => ({
    id: tunnel.id,
    title: tunnel.name,
    meta: tunnel.error ?? tunnelLocation(tunnel),
    tone: "warning",
  }));

  const filtersActive = query.trim() !== "" || statusFilter !== "all";

  const resetFilters = () => {
    setQuery("");
    setStatusFilter("all");
  };

  const applyStatusFilter = (value: StatusFilter) => {
    setQuery("");
    setStatusFilter(value);
  };

  const invalidateTunnels = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.cloudflareTunnels });
  };

  const action = useMutation({
    mutationFn: ({ id, actionName }: { id: number; actionName: CloudflareTunnelAction }) =>
      api.cloudflareTunnels.action(id, actionName),
    onSuccess: (_response, variables) => {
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

  const copyAddress = async (url: string) => {
    try {
      await copyToClipboard(url);
      success("Адрес скопирован");
    } catch {
      toastError("Не удалось скопировать", "Скопируйте адрес вручную");
    }
  };

  const header = (
    <PageHeader
      title="Туннели"
      description="Публикация портов серверов по HTTPS через Cloudflare Tunnel: вебхуки Telegram и другие сервисы без входящих портов и собственных сертификатов."
      count={filteredTunnels.length}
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
      search={
        <div className="relative">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Поиск по имени, серверу или адресу"
            aria-label="Поиск туннелей"
            className="pl-9"
          />
        </div>
      }
      filter={
        <Select value={statusFilter} onValueChange={(value) => setStatusFilter(value as StatusFilter)}>
          <SelectTrigger className="w-full sm:w-56" aria-label="Фильтр по статусу туннеля">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Все статусы</SelectItem>
            {STATUS_FILTERS.map((status) => (
              <SelectItem key={status} value={status}>
                {cloudflareTunnelStatusLabel(status)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      }
    />
  );

  const aside = (
    <>
      <section className="rounded-card border border-border bg-card p-5">
        <header className="flex flex-wrap items-start justify-between gap-x-3 gap-y-1.5">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="hidden size-9 shrink-0 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground xl:flex">
              {tokenRejected ? (
                <TriangleAlert className="size-4.5 text-destructive" aria-hidden />
              ) : (
                <ShieldCheck className="size-4.5" aria-hidden />
              )}
            </span>
            <h2 className="text-sm font-semibold leading-tight text-foreground">Cloudflare API</h2>
          </div>
          <Badge
            variant={!configured ? "muted" : tokenRejected ? "destructive" : "success"}
            className="shrink-0"
          >
            {settings.isLoading ? "Проверяется" : !configured ? "Не настроен" : tokenRejected ? "Отклонён" : "Подключён"}
          </Badge>
        </header>
        <dl className="mt-4 space-y-2.5 text-sm">
          <div className="flex items-center justify-between gap-3">
            <dt className="text-muted-foreground">Токен</dt>
            <dd className="max-w-40 truncate font-mono text-xs text-foreground">
              {settings.data?.api_token_masked ?? "не задан"}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-3">
            <dt className="text-muted-foreground">Зона DNS</dt>
            <dd className="max-w-40 truncate text-foreground">
              {settings.data?.zone_name ?? "не определена"}
            </dd>
          </div>
          <div className="flex items-center justify-between gap-3">
            <dt className="text-muted-foreground">Проверка</dt>
            <dd className="text-foreground">
              {settings.data?.last_checked_at
                ? formatRelative(settings.data.last_checked_at)
                : "не проводилась"}
            </dd>
          </div>
        </dl>
        <Button
          variant="outline"
          size="sm"
          className="mt-4 w-full"
          onClick={() => setSettingsOpen(true)}
        >
          <KeyRound />
          {configured ? "Настроить токен" : "Задать токен"}
        </Button>
      </section>

      <ReminderCard
        title="Требует очистки"
        count={cleanupTunnels.length}
        icon={RotateCcw}
        tone="destructive"
        items={cleanupItems}
        loading={tunnels.isLoading}
        emptyText="Туннелей, требующих очистки, нет"
        action={
          cleanupTunnels.length > 0 ? (
            <button
              type="button"
              className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
              onClick={() => applyStatusFilter("cleanup_required")}
            >
              Показать в списке
              <ArrowRight className="size-4" />
            </button>
          ) : undefined
        }
      />

      <ReminderCard
        title="Не отвечают"
        count={degradedTunnels.length}
        icon={TriangleAlert}
        tone="warning"
        items={degradedItems}
        loading={tunnels.isLoading}
        emptyText="Все туннели отвечают"
        action={
          degradedTunnels.length > 0 ? (
            <button
              type="button"
              className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
              onClick={() => applyStatusFilter("degraded")}
            >
              Показать в списке
              <ArrowRight className="size-4" />
            </button>
          ) : undefined
        }
      />
    </>
  );

  return (
    <ListPage header={header} aside={aside}>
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

      <QueryState
        isLoading={tunnels.isLoading}
        isError={tunnels.isError}
        error={tunnels.error}
        onRetry={() => void tunnels.refetch()}
        rows={4}
      >
        {tunnelList.length === 0 ? (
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
        ) : filteredTunnels.length === 0 && filtersActive ? (
          <EmptyState
            icon={Search}
            title="Ничего не найдено"
            description="Измените запрос или сбросьте фильтр — туннели остались на месте."
            action={
              <Button variant="outline" onClick={resetFilters}>
                Сбросить фильтр
              </Button>
            }
          />
        ) : (
          <div className="space-y-2.5">
            {filteredTunnels.map((tunnel) => (
              <ListRow
                key={tunnel.id}
                icon={Cloud}
                className={cn(
                  tunnel.status === "degraded" && "border-warning/40",
                  tunnel.status === "cleanup_required" && "border-destructive/40",
                )}
                title={
                  <>
                    {tunnel.name}
                    {tunnel.config_src === "local" ? (
                      <Badge variant="muted" className="ml-2 align-middle font-normal">
                        Старая схема
                      </Badge>
                    ) : null}
                  </>
                }
                subtitle={
                  <span className="flex min-w-0 items-center gap-1.5">
                    <span className="truncate">{tunnelLocation(tunnel)}</span>
                    <span aria-hidden>·</span>
                    {tunnel.url && tunnel.hostname ? (
                      <>
                        <a
                          href={tunnel.url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex min-w-0 items-center gap-1 text-primary hover:underline"
                        >
                          <span className="truncate">{tunnel.hostname}</span>
                          <ExternalLink className="size-3 shrink-0" aria-hidden />
                        </a>
                        <CopyButton
                          value={tunnel.url}
                          label=""
                          copiedLabel=""
                          size="icon"
                          variant="ghost"
                          className="size-9 shrink-0"
                          aria-label={`Скопировать адрес ${tunnel.hostname}`}
                        />
                      </>
                    ) : (
                      <span className="truncate">адрес не назначен</span>
                    )}
                  </span>
                }
                type={`порт ${tunnel.port}`}
                period={
                  <span>{formatRelative(tunnel.created_at)}</span>
                }
                status={
                  <div className="flex flex-col items-end gap-1.5">
                    <CloudflareTunnelStatusBadge status={tunnel.status} />
                    {tunnel.connections !== null ? (
                      <span className="text-[12.5px] leading-snug text-muted-foreground">
                        соединений: {tunnel.connections}
                      </span>
                    ) : null}
                    {tunnel.error ? (
                      <p
                        className={cn(
                          "max-w-56 text-xs",
                          tunnel.status === "degraded" ? "text-warning" : "text-destructive",
                        )}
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
                }
                menu={
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-9"
                        aria-label={`Действия для ${tunnel.name}`}
                        disabled={action.isPending}
                      >
                        <Ellipsis className="size-4" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      {tunnel.status === "active" ? (
                        <DropdownMenuItem
                          onClick={() => action.mutate({ id: tunnel.id, actionName: "pause" })}
                        >
                          <Pause className="size-4" />
                          Приостановить
                        </DropdownMenuItem>
                      ) : null}
                      {tunnel.status === "paused" || tunnel.status === "stopped" ? (
                        <DropdownMenuItem
                          onClick={() => action.mutate({ id: tunnel.id, actionName: "resume" })}
                        >
                          <Play className="size-4" />
                          Возобновить
                        </DropdownMenuItem>
                      ) : null}
                      {tunnel.status === "active" || tunnel.status === "paused" ? (
                        <DropdownMenuItem
                          onClick={() => action.mutate({ id: tunnel.id, actionName: "stop" })}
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
                      <DropdownMenuSeparator />
                      <DropdownMenuItem onClick={() => setConnectorsTargetId(tunnel.id)}>
                        <Plug className="size-4" />
                        Коннекторы
                        {tunnel.connectors.length > 0 ? ` (${tunnel.connectors.length})` : ""}
                      </DropdownMenuItem>
                      <DropdownMenuItem onClick={() => setConnectorTargetId(tunnel.id)}>
                        <Plug className="size-4" />
                        Подключить коннектор
                      </DropdownMenuItem>
                      {tunnel.url ? (
                        <DropdownMenuItem onClick={() => void copyAddress(tunnel.url!)}>
                          <Copy className="size-4" />
                          Скопировать адрес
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
                            destructive
                            onClick={() => setDeleteTarget(tunnel)}
                          >
                            <Trash2 className="size-4" />
                            Удалить
                          </DropdownMenuItem>
                        </>
                      ) : null}
                    </DropdownMenuContent>
                  </DropdownMenu>
                }
              />
            ))}
          </div>
        )}
      </QueryState>

      <CloudflareSettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} />

      <TunnelCreateDialog
        open={createOpen}
        onOpenChange={setCreateOpen}
        onConnectorRequest={setConnectorTargetId}
      />

      <Dialog
        open={connectorsTunnel !== null}
        onOpenChange={(open) => {
          if (!open) setConnectorsTargetId(null);
        }}
      >
        <DialogContent className="max-w-xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <Plug className="size-5 text-muted-foreground" aria-hidden />
              Коннекторы туннеля
            </DialogTitle>
            <DialogDescription>
              Туннель «{connectorsTunnel?.name ?? ""}»: коннекторы на серверах панели и запуск на
              своей машине. Основной коннектор снимается вместе с туннелем.
            </DialogDescription>
          </DialogHeader>
          {connectorsTunnel ? (
            <TunnelConnectorsCell
              tunnel={connectorsTunnel}
              onJob={(job) => {
                setConnectorsTargetId(null);
                setConnectorJob(job);
              }}
              onConnect={() => {
                const tunnelId = connectorsTunnel.id;
                setConnectorsTargetId(null);
                setConnectorTargetId(tunnelId);
              }}
            />
          ) : null}
        </DialogContent>
      </Dialog>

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
    </ListPage>
  );
}
