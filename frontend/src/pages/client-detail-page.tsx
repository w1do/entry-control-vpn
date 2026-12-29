import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "@tanstack/react-router";
import {
  ArrowLeft,
  Folder,
  Link2,
  Loader2,
  Pencil,
  Server,
  Trash2,
  TriangleAlert,
  Users,
} from "lucide-react";
import { useState } from "react";
import { ClientFormDialog } from "@/components/clients/client-form-dialog";
import { ConnectDialog } from "@/components/clients/connect-dialog";
import { QueryState } from "@/components/common/query-state";
import { StatCard } from "@/components/common/stat-card";
import { ListRow } from "@/components/domain/list-row";
import { PageHeader } from "@/components/domain/page-header";
import { ServerStatusBadge, StatusBadge, type StatusTone } from "@/components/domain/status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { CopyButton } from "@/components/ui/copy-button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Progress } from "@/components/ui/progress";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { Client, ClientStats } from "@/lib/api-types";
import { clientQuery, clientStatsQuery, queryKeys, serversQuery } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import {
  formatBytes,
  formatDateTime,
  formatRelative,
  normalizeTraffic,
  percent,
} from "@/lib/utils";

function rangeTotal(value: ClientStats["traffic_24h"]): number {
  return normalizeTraffic(value).total;
}

function clientStatus(client: Client, used: number): { label: string; tone: StatusTone } {
  const limit = client.traffic_limit_bytes ?? null;
  const exceeded = client.status === "limit" || Boolean(limit && used >= limit);
  if (exceeded) return { label: "Лимит исчерпан", tone: "destructive" };
  if (!client.enabled || client.status === "disabled") return { label: "Отключён", tone: "muted" };
  if (limit && used / limit >= 0.8) return { label: "Лимит на исходе", tone: "warning" };
  return { label: "Активен", tone: "success" };
}

export function ClientDetailPage() {
  const params = useParams({ from: "/_app/clients/$clientId" });
  const clientId = Number(params.clientId);
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const client = useQuery(clientQuery(clientId));
  const data = client.data;
  const stats = useQuery(clientStatsQuery(clientId));
  const servers = useQuery(serversQuery);
  const [connectOpen, setConnectOpen] = useState(false);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.clients });
    void queryClient.invalidateQueries({ queryKey: queryKeys.client(clientId) });
  };

  const toggle = useMutation({
    mutationFn: (enabled: boolean) => api.clients.update(clientId, { enabled }),
    onSuccess: (_data, enabled) => {
      success(enabled ? "Клиент включён" : "Клиент отключён");
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось изменить клиента", errorMessage(mutationError)),
  });

  const remove = useMutation({
    mutationFn: () => api.clients.remove(clientId),
    onSuccess: () => {
      success("Клиент удалён");
      void queryClient.invalidateQueries({ queryKey: queryKeys.clients });
      void navigate({ to: "/clients" });
    },
    onError: (mutationError) => toastError("Не удалось удалить клиента", errorMessage(mutationError)),
  });

  const statsData = stats.data;
  const total30 = rangeTotal(statsData?.traffic_30d) || statsData?.total_bytes || 0;
  const usedTotal = data?.traffic_bytes ?? total30;
  const limit = data?.traffic_limit_bytes ?? null;
  const limitPercent = limit ? percent(usedTotal, limit) : 0;
  const limitReached = Boolean(limit && usedTotal >= limit);
  const status = data ? clientStatus(data, usedTotal) : null;
  const entryNodes = (servers.data ?? []).filter(
    (server) =>
      (server.roles === "entry" || server.roles === "both") &&
      (!data?.group_entry_server_id || server.id === data.group_entry_server_id),
  );

  return (
    <div className="space-y-4">
      <div>
        <Button asChild variant="ghost" size="sm" className="-ml-2">
          <Link to="/clients">
            <ArrowLeft />
            К списку клиентов
          </Link>
        </Button>
      </div>

      <QueryState
        isLoading={client.isLoading}
        isError={client.isError}
        error={client.error}
        onRetry={() => void client.refetch()}
        rows={4}
      >
        {data && status ? (
          <>
            <PageHeader
              title={data.name}
              description={
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge tone={status.tone}>{status.label}</StatusBadge>
                  <Badge variant="muted" className="font-mono font-normal">
                    {data.email_tag}
                  </Badge>
                  {data.last_seen_at ? (
                    <span className="text-xs text-muted-foreground">
                      последняя активность {formatRelative(data.last_seen_at)}
                    </span>
                  ) : null}
                </div>
              }
              actions={
                <>
                  <Button onClick={() => setConnectOpen(true)}>
                    <Link2 />
                    Подключиться
                  </Button>
                  <Button variant="outline" onClick={() => setEditOpen(true)}>
                    <Pencil />
                    Изменить
                  </Button>
                  <Button variant="destructive" onClick={() => setDeleteOpen(true)}>
                    <Trash2 />
                    Удалить
                  </Button>
                </>
              }
            />

            {!data.enabled ? (
              <Alert variant="warning">
                <TriangleAlert aria-hidden />
                <div className="flex flex-1 flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <AlertTitle>Клиент отключён</AlertTitle>
                    <AlertDescription>
                      Пользователь удалён со всех entry-узлов, существующие сессии прекращены.
                    </AlertDescription>
                  </div>
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() => toggle.mutate(true)}
                    disabled={toggle.isPending}
                  >
                    Включить клиента
                  </Button>
                </div>
              </Alert>
            ) : null}

            {limitReached ? (
              <Alert variant="destructive">
                <TriangleAlert aria-hidden />
                <div>
                  <AlertTitle>Лимит трафика исчерпан</AlertTitle>
                  <AlertDescription>
                    Клиент автоматически отключён на всех узлах. Поднимите лимит или сбросьте счётчик.
                  </AlertDescription>
                </div>
              </Alert>
            ) : null}

            <div className="grid gap-4 sm:grid-cols-3">
              <StatCard
                label="Трафик за 24 часа"
                value={formatBytes(rangeTotal(statsData?.traffic_24h))}
                icon={Users}
                tone="primary"
              />
              <StatCard
                label="Трафик за 7 дней"
                value={formatBytes(rangeTotal(statsData?.traffic_7d))}
                icon={Users}
              />
              <StatCard label="Трафик за 30 дней" value={formatBytes(total30)} icon={Users} />
            </div>

            <div className="grid gap-4 lg:grid-cols-3">
              <Card className="lg:col-span-2">
                <CardHeader>
                  <CardTitle>Реквизиты клиента</CardTitle>
                  <CardDescription>
                    UUID и email-тег используются в конфигурациях Xray. QR-коды и VLESS-ссылку формирует backend.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-4">
                  <div className="space-y-1">
                    <p className="text-xs text-muted-foreground">UUID</p>
                    <div className="flex items-center gap-2">
                      <code className="min-w-0 flex-1 break-all rounded-[14px] border border-border bg-card-alt p-2.5 text-xs">
                        {data.uuid}
                      </code>
                      <CopyButton value={data.uuid} label="Копировать" />
                    </div>
                  </div>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <p className="text-xs text-muted-foreground">Email-тег (учёт трафика)</p>
                      <p className="mt-1 font-mono text-sm">{data.email_tag}</p>
                    </div>
                    <div>
                      <p className="text-xs text-muted-foreground">Создан</p>
                      <p className="mt-1 text-sm">{formatDateTime(data.created_at)}</p>
                    </div>
                    {data.sub_token ? (
                      <div className="sm:col-span-2">
                        <p className="text-xs text-muted-foreground">Токен подписки</p>
                        <div className="mt-1 flex items-center gap-2">
                          <code className="min-w-0 flex-1 break-all rounded-[14px] border border-border bg-card-alt p-2.5 text-xs">
                            /sub/{data.sub_token}
                          </code>
                          <CopyButton value={data.sub_token} label="Копировать" />
                        </div>
                      </div>
                    ) : null}
                  </div>
                </CardContent>
              </Card>

              <div className="space-y-4">
                <Card>
                  <CardHeader>
                    <CardTitle className="text-base">Доступ</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <p className="text-sm font-medium">Клиент включён</p>
                        <p className="text-xs text-muted-foreground">Отключение мгновенно отзывает доступ</p>
                      </div>
                      <Switch
                        checked={data.enabled}
                        onCheckedChange={(checked) => toggle.mutate(checked)}
                        disabled={toggle.isPending}
                        aria-label="Клиент включён"
                      />
                    </div>
                    {limit ? (
                      <div className="space-y-1.5">
                        <div className="flex items-center justify-between text-xs text-muted-foreground">
                          <span>Лимит</span>
                          <span>
                            {formatBytes(usedTotal)} / {formatBytes(limit)}
                          </span>
                        </div>
                        <Progress value={limitPercent} />
                        <p className="text-xs text-muted-foreground">
                          Сброс счётчика — через повторное применение конфигурации.
                        </p>
                      </div>
                    ) : (
                      <p className="text-xs text-muted-foreground">Лимит не задан — трафик не ограничен.</p>
                    )}
                  </CardContent>
                </Card>

                <Card>
                  <CardHeader>
                    <CardTitle className="flex items-center gap-2 text-base">
                      <Folder className="size-4" style={{ color: data.group_color ?? undefined }} />
                      Группа настроек
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-3">
                    {data.group_name ? (
                      <>
                        <Link
                          to="/groups"
                          className="text-sm font-medium hover:underline"
                          style={{ color: data.group_color ?? undefined }}
                        >
                          {data.group_name}
                        </Link>
                        {(data.group_tags ?? []).length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {(data.group_tags ?? []).map((tag) => (
                              <Badge key={tag} variant="muted" className="font-normal">
                                {tag}
                              </Badge>
                            ))}
                          </div>
                        ) : (
                          <p className="text-xs text-muted-foreground">Без тегов</p>
                        )}
                        <p className="text-xs text-muted-foreground">
                          Маршрут клиента задаётся выходами этой папки; при отсутствии доступных
                          выходов трафик блокируется.
                        </p>
                      </>
                    ) : (
                      <>
                        <p className="text-sm text-muted-foreground">Клиент без группы.</p>
                        <p className="text-xs text-muted-foreground">
                          Использует глобальный выход по умолчанию. Назначьте группу в карточке
                          редактирования или на странице «Группы».
                        </p>
                      </>
                    )}
                  </CardContent>
                </Card>

                {entryNodes.length > 0 ? (
                  <Card>
                    <CardHeader>
                      <CardTitle>Entry-узлы</CardTitle>
                      <CardDescription>
                        {data.group_entry_server_id
                          ? "Клиент зарегистрирован только на entry-узле своей группы настроек"
                          : "Клиент включён на всех entry-узлах с применённой ревизией"}
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-2.5">
                      {entryNodes.map((node) => (
                        <ListRow
                          key={node.id}
                          icon={Server}
                          title={node.name}
                          status={<ServerStatusBadge status={node.status} />}
                        />
                      ))}
                    </CardContent>
                  </Card>
                ) : null}
              </div>
            </div>

            <ClientFormDialog
              open={editOpen}
              onOpenChange={setEditOpen}
              client={data}
              onSaved={() => {
                invalidate();
              }}
            />

            <ConnectDialog client={connectOpen ? data : null} onOpenChange={setConnectOpen} />

            <Dialog open={deleteOpen} onOpenChange={setDeleteOpen}>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>Удалить клиента «{data.name}»?</DialogTitle>
                  <DialogDescription>
                    Пользователь будет удалён со всех entry-узлов, подписка и QR перестанут работать.
                    Действие необратимо.
                  </DialogDescription>
                </DialogHeader>
                <DialogFooter>
                  <Button variant="outline" onClick={() => setDeleteOpen(false)}>
                    Отмена
                  </Button>
                  <Button variant="destructive" onClick={() => remove.mutate()} disabled={remove.isPending}>
                    {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
                    Удалить клиента
                  </Button>
                </DialogFooter>
              </DialogContent>
            </Dialog>
          </>
        ) : null}
      </QueryState>
    </div>
  );
}
