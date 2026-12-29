import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  KeyRound,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldAlert,
  Stethoscope,
  Trash2,
  UserRound,
} from "lucide-react";
import { useState, type ReactNode } from "react";
import { JobDialog } from "@/components/common/job-dialog";
import { QueryState } from "@/components/common/query-state";
import { ServerDeleteDialog } from "@/components/servers/server-delete-dialog";
import { ServerRevisionBadge } from "@/components/servers/server-revision-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { PageHeader } from "@/components/ui/page-header";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ServerStatusBadge } from "@/components/ui/status-badge";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { ServerAction } from "@/lib/api-types";
import {
  queryKeys,
  routingRevisionsQuery,
  serverQuery,
  serversQuery,
} from "@/lib/queries";
import { useToast } from "@/lib/toast";
import {
  formatBytes,
  formatDateTime,
  formatPercent,
  formatRelative,
  jsonPretty,
  normalizeTraffic,
  regionLabel,
  roleLabel,
} from "@/lib/utils";

const ACTION_TITLES: Record<ServerAction, string> = {
  reapply: "Переприменение конфигурации",
  restart: "Перезапуск сервисов",
  reinstall: "Переустановка узла",
  diagnose: "Диагностика узла",
};

function InfoRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-start justify-between gap-4 py-2.5">
      <span className="shrink-0 text-sm text-muted-foreground">{label}</span>
      <span className="min-w-0 break-all text-right text-sm font-medium text-foreground">
        {value}
      </span>
    </div>
  );
}

function CardIcon({ children }: { children: ReactNode }) {
  return (
    <span className="flex size-10 shrink-0 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
      {children}
    </span>
  );
}

export function ServerDetailPage() {
  const params = useParams({ from: "/_app/servers/$serverId" });
  const serverId = Number(params.serverId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();

  const server = useQuery(serverQuery(serverId));
  const revisions = useQuery(routingRevisionsQuery);
  const latestRevision = revisions.data?.[0];
  const [job, setJob] = useState<{ id: number; title: string } | null>(null);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const action = useMutation({
    mutationFn: (actionName: ServerAction) => api.servers.action(serverId, actionName),
    onSuccess: (response, actionName) => {
      setJob({ id: response.job_id, title: ACTION_TITLES[actionName] });
    },
    onError: (mutationError) =>
      toastError("Не удалось запустить задачу", errorMessage(mutationError)),
  });

  const setVariant = useMutation({
    mutationFn: (variant: string) => api.servers.update(serverId, { preferred_variant: variant }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: queryKeys.server(serverId) });
      void queryClient.invalidateQueries({ queryKey: serversQuery.queryKey });
      success("Основной профиль входа обновлён");
    },
    onError: (mutationError) =>
      toastError("Не удалось обновить профиль", errorMessage(mutationError)),
  });

  const data = server.data;
  const traffic = data ? normalizeTraffic(data.traffic_24h) : null;

  return (
    <div className="space-y-4">
      <div>
        <Button asChild variant="ghost" size="sm" className="-ml-2">
          <Link to="/servers">
            <ArrowLeft />
            К списку серверов
          </Link>
        </Button>
      </div>

      <QueryState
        isLoading={server.isLoading}
        isError={server.isError}
        error={server.error}
        onRetry={() => void server.refetch()}
        rows={4}
      >
        {data ? (
          <>
            <PageHeader
              title={data.name}
              description={
                <div className="flex flex-wrap items-center gap-2">
                  <ServerStatusBadge status={data.status} />
                  <Badge variant="outline">{roleLabel(data.roles)}</Badge>
                  <Badge variant="muted">{regionLabel(data.region)}</Badge>
                  <ServerRevisionBadge server={data} latestRevisionId={latestRevision?.id} />
                  {data.last_seen_at ? (
                    <span className="text-xs text-muted-foreground">
                      heartbeat {formatRelative(data.last_seen_at)}
                    </span>
                  ) : null}
                </div>
              }
              actions={
                <>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => action.mutate("reapply")}
                    disabled={action.isPending}
                  >
                    <RefreshCw />
                    Переприменить
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => action.mutate("restart")}
                    disabled={action.isPending}
                  >
                    <RotateCcw />
                    Перезапустить
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => action.mutate("diagnose")}
                    disabled={action.isPending}
                  >
                    <Stethoscope />
                    Диагностика
                  </Button>
                  <Button
                    variant="destructive"
                    size="sm"
                    onClick={() => setDeleteOpen(true)}
                  >
                    <Trash2 />
                    Удалить
                  </Button>
                </>
              }
            />

            {data.status === "offline" ? (
              <Alert variant="destructive">
                <ShieldAlert aria-hidden />
                <div>
                  <AlertTitle>Узел офлайн</AlertTitle>
                  <AlertDescription>
                    Нет heartbeat дольше 90 секунд
                    {data.degraded_reason ? `: ${data.degraded_reason}` : ""}. Выходы этого узла
                    исключены из балансировки, правила с ними блокируются (fail-closed).
                  </AlertDescription>
                </div>
              </Alert>
            ) : null}

            {data.status === "degraded" ? (
              <Alert variant="warning">
                <ShieldAlert aria-hidden />
                <div>
                  <AlertTitle>Дрейф конфигурации</AlertTitle>
                  <AlertDescription>
                    Фактический конфиг на узле отличается от утверждённой ревизии. Перепримените
                    конфигурацию, чтобы восстановить соответствие.
                  </AlertDescription>
                </div>
              </Alert>
            ) : null}

            {data.status === "failed" ? (
              <Alert variant="destructive">
                <ShieldAlert aria-hidden />
                <div>
                  <AlertTitle>Провижининг завершился ошибкой</AlertTitle>
                  <AlertDescription>
                    Проверьте журнал задач и запустите переустановку или удалите запись.
                  </AlertDescription>
                </div>
              </Alert>
            ) : null}

            <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
              <div className="min-w-0 space-y-4">
                <Card>
                  <CardHeader>
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-1">
                        <CardTitle>Подключение и состояние</CardTitle>
                        <CardDescription>
                          Секреты SSH не возвращаются API — только тип и отпечаток.
                        </CardDescription>
                      </div>
                      <CardIcon>
                        <KeyRound className="size-5" aria-hidden />
                      </CardIcon>
                    </div>
                  </CardHeader>
                  <CardContent className="divide-y divide-border">
                    <InfoRow label="Host" value={`${data.host}:${data.ssh_port ?? 22}`} />
                    <InfoRow
                      label="SSH-пользователь"
                      value={
                        <span className="flex items-center justify-end gap-1.5">
                          <UserRound className="size-4 text-muted-foreground" aria-hidden />
                          {data.ssh_user ?? "—"}
                        </span>
                      }
                    />
                    <InfoRow
                      label="Аутентификация"
                      value={data.auth_type === "key" ? "Приватный ключ" : "Пароль"}
                    />
                    <InfoRow
                      label="Отпечаток ключа"
                      value={
                        <span className="font-mono text-xs">
                          {data.host_fingerprint ?? "—"}
                        </span>
                      }
                    />
                    <InfoRow
                      label="Base dir"
                      value={
                        <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-xs">
                          {data.base_dir ?? "~/config/vpn"}
                        </code>
                      }
                    />
                    <InfoRow label="Создан" value={formatDateTime(data.created_at)} />
                  </CardContent>
                </Card>

                {data.entry_ports && data.entry_ports.length > 0 ? (
                  <Card>
                    <CardHeader>
                      <div className="flex items-start justify-between gap-3">
                        <div className="space-y-1">
                          <CardTitle>Транспорт входа</CardTitle>
                          <CardDescription>
                            Панель TCP-пробует каждый порт узла. Если основной порт перестаёт
                            отвечать (например, его блокирует DPI на IP:443), клиентам
                            автоматически выдаётся первый доступный резервный профиль.
                          </CardDescription>
                        </div>
                        <CardIcon>
                          <Server className="size-5" aria-hidden />
                        </CardIcon>
                      </div>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      <div className="grid gap-3 sm:grid-cols-2">
                        {data.entry_ports.map((port) => (
                          <div
                            key={port.id}
                            className="rounded-[14px] border border-border bg-card-alt p-4"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-sm font-medium">{port.label}</span>
                              <Badge
                                variant={
                                  port.healthy === false
                                    ? "destructive"
                                    : port.healthy
                                      ? "success"
                                      : "muted"
                                }
                              >
                                {port.port}/tcp
                              </Badge>
                            </div>
                            <p className="mt-1 text-xs text-muted-foreground">
                              {port.healthy === true
                                ? "доступен" + (port.delay_ms ? ", " + port.delay_ms + " мс" : "")
                                : port.healthy === false
                                  ? "недоступен с панели"
                                  : "ещё не проверялся"}
                            </p>
                            <div className="mt-2 flex flex-wrap gap-1">
                              {port.preferred ? <Badge variant="outline">основной</Badge> : null}
                              {port.recommended ? <Badge variant="success">выдаётся</Badge> : null}
                            </div>
                          </div>
                        ))}
                      </div>
                      <div className="flex flex-wrap items-end gap-3">
                        <div className="space-y-1.5">
                          <Label>Основной профиль для ссылок и QR</Label>
                          <Select
                            value={data.preferred_variant ?? "tcp-vision"}
                            onValueChange={(value) => setVariant.mutate(value)}
                            disabled={setVariant.isPending}
                          >
                            <SelectTrigger className="w-56" aria-label="Основной профиль входа">
                              <SelectValue placeholder="Профиль" />
                            </SelectTrigger>
                            <SelectContent>
                              {(data.entry_ports ?? []).map((port) => (
                                <SelectItem key={port.id} value={port.id}>
                                  {port.label} · {port.port}/tcp
                                </SelectItem>
                              ))}
                            </SelectContent>
                          </Select>
                        </div>
                      </div>
                      {data.preferred_variant !== data.effective_variant ? (
                        <Alert variant="warning">
                          <ShieldAlert aria-hidden />
                          <div>
                            <AlertTitle>Основной порт недоступен</AlertTitle>
                            <AlertDescription>
                              Клиентам выдаётся резервный профиль. Выберите основной профиль
                              вручную или почините порт на узле.
                            </AlertDescription>
                          </div>
                        </Alert>
                      ) : null}
                    </CardContent>
                  </Card>
                ) : null}
              </div>

              <aside className="space-y-4">
                <Card>
                  <CardHeader>
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-1">
                        <CardTitle>Версии и ревизия</CardTitle>
                        <CardDescription>Состояние узла и применение маршрутизации.</CardDescription>
                      </div>
                      <CardIcon>
                        <RefreshCw className="size-4.5" aria-hidden />
                      </CardIcon>
                    </div>
                  </CardHeader>
                  <CardContent className="divide-y divide-border">
                    <InfoRow label="Агент" value={data.agent_version ?? "—"} />
                    <InfoRow label="Xray" value={data.xray_version ?? "—"} />
                    <InfoRow
                      label="Ревизия узла"
                      value={
                        data.revision_id !== null && data.revision_id !== undefined
                          ? `#${data.revision_id}`
                          : "—"
                      }
                    />
                    <InfoRow
                      label="Последняя ревизия"
                      value={latestRevision ? `#${latestRevision.id}` : "—"}
                    />
                    <InfoRow
                      label="Статус ревизии"
                      value={
                        <ServerRevisionBadge
                          server={data}
                          latestRevisionId={latestRevision?.id}
                        />
                      }
                    />
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <div className="flex items-start justify-between gap-3">
                      <div className="space-y-1">
                        <CardTitle>Метрики</CardTitle>
                        <CardDescription>Доступность и трафик за последние сутки.</CardDescription>
                      </div>
                      <CardIcon>
                        <Activity className="size-4.5" aria-hidden />
                      </CardIcon>
                    </div>
                  </CardHeader>
                  <CardContent className="divide-y divide-border">
                    <InfoRow label="Uptime 24 ч" value={formatPercent(data.uptime_24h_pct)} />
                    <InfoRow label="Трафик 24 ч" value={formatBytes(traffic?.total)} />
                    {traffic && (traffic.up > 0 || traffic.down > 0) ? (
                      <>
                        <InfoRow label="Отдано" value={formatBytes(traffic.up)} />
                        <InfoRow label="Принято" value={formatBytes(traffic.down)} />
                      </>
                    ) : null}
                    <InfoRow label="Heartbeat" value={formatRelative(data.last_seen_at)} />
                  </CardContent>
                </Card>

                {data.roles === "entry" || data.roles === "both" ? (
                  <Card>
                    <CardHeader>
                      <CardTitle className="text-base">Клиенты</CardTitle>
                      <CardDescription>
                        Узел принимает VLESS+REALITY подключения.
                      </CardDescription>
                    </CardHeader>
                    <CardContent>
                      <Button asChild variant="outline" size="sm" className="w-full">
                        <Link to="/clients">
                          Открыть клиентов
                          <ArrowRight />
                        </Link>
                      </Button>
                    </CardContent>
                  </Card>
                ) : null}
              </aside>
            </div>

            <ServerDeleteDialog
              server={data}
              open={deleteOpen}
              onOpenChange={setDeleteOpen}
              onDeleted={() => {
                void navigate({ to: "/servers" });
              }}
            />

            <JobDialog
              open={job !== null}
              onOpenChange={(open) => {
                if (!open) setJob(null);
              }}
              jobId={job?.id ?? null}
              title={job?.title ?? "Задача"}
              onDone={() => {
                void queryClient.invalidateQueries({ queryKey: queryKeys.servers });
                void queryClient.invalidateQueries({ queryKey: queryKeys.server(serverId) });
                success("Задача выполнена");
              }}
              renderResult={(result) => (
                <pre className="max-h-64 overflow-auto rounded-[14px] border border-border bg-card-alt p-3 text-xs">
                  {jsonPretty(result)}
                </pre>
              )}
            />
          </>
        ) : null}
      </QueryState>
    </div>
  );
}
