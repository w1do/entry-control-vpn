import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  Activity,
  ArrowRight,
  CircleAlert,
  Cloud,
  Gauge,
  Globe2,
  Hourglass,
  Plus,
  RefreshCw,
  Server,
  TriangleAlert,
  Users,
  Waypoints,
} from "lucide-react";
import { IncidentsList } from "@/components/common/incidents-list";
import { QueryState } from "@/components/common/query-state";
import { StatCard } from "@/components/common/stat-card";
import { TrafficChart } from "@/components/common/traffic-chart";
import { ReminderCard, type ReminderItem } from "@/components/domain/reminder-card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { usePanelSignals } from "@/lib/panel-signals";
import {
  computeRoutingStatus,
  exitsQuery,
  meQuery,
  overviewQuery,
  routingProfileQuery,
  trafficQuery,
} from "@/lib/queries";
import {
  formatBytes,
  formatNumber,
  formatPercent,
  normalizeTraffic,
  serverStatusLabel,
} from "@/lib/utils";

type TrafficRange = "24h" | "7d" | "30d";

const RANGE_LABELS: Record<TrafficRange, string> = {
  "24h": "24 часа",
  "7d": "7 дней",
  "30d": "30 дней",
};

function DetailRow({ label, children }: { label: ReactNode; children: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-medium text-foreground">{children}</span>
    </div>
  );
}

export function DashboardPage() {
  const [range, setRange] = useState<TrafficRange>("24h");
  const overview = useQuery(overviewQuery);
  const traffic = useQuery(trafficQuery(range, "server"));
  const me = useQuery(meQuery);
  const profile = useQuery(routingProfileQuery);
  const exits = useQuery(exitsQuery);
  const signals = usePanelSignals();

  const routing = computeRoutingStatus(profile.data, exits.data);
  const data = overview.data;
  const nodesOnline = data?.nodes?.online ?? data?.nodes_online ?? data?.servers_online ?? 0;
  const nodesTotal = data?.nodes?.total ?? data?.nodes_total ?? data?.servers_total ?? 0;
  const trafficTotal = normalizeTraffic(
    data?.traffic_today_bytes ?? data?.traffic_24h_bytes ?? data?.traffic_24h,
  ).total;
  const connections = data?.active_connections ?? data?.connections ?? data?.online_clients ?? 0;
  const errors = data?.errors_last_hour ?? data?.errors_1h ?? data?.errors ?? 0;
  const uptime = data?.uptime_24h_pct;

  const routingValue = routing.ready
    ? "Активна"
    : routing.enabled
      ? "Не настроена"
      : "Выключена";
  const revisionValue = signals.latestRevision ? `#${signals.latestRevision.id}` : "—";
  const revisionHint =
    signals.unappliedServers.length > 0
      ? `${signals.unappliedServers.length} узлов ждут применения`
      : "Все узлы на последней ревизии";

  const limitItems: ReminderItem[] = signals.limitWatchClients.slice(0, 4).map((entry) => ({
    id: entry.client.id,
    title: entry.client.name,
    meta: entry.exceeded
      ? "Лимит трафика исчерпан"
      : `${Math.round(entry.ratio * 100)}% лимита · осталось ${formatBytes(entry.remaining)}`,
    tone: entry.exceeded ? "destructive" : "warning",
  }));
  const unappliedItems: ReminderItem[] = signals.unappliedServers.slice(0, 4).map((server) => ({
    id: server.id,
    title: server.name,
    meta: `Ревизия #${server.revision_id ?? 0} · последняя #${signals.latestRevision?.id ?? "—"}`,
    tone: "warning",
  }));
  const failingItems: ReminderItem[] = signals.failingServers.slice(0, 4).map((server) => ({
    id: server.id,
    title: server.name,
    meta: `${serverStatusLabel(server.status)}${server.degraded_reason ? ` · ${server.degraded_reason}` : ""}`,
    tone: server.status === "degraded" ? "warning" : "destructive",
  }));
  const cleanupItems: ReminderItem[] = signals.cleanupTunnels.slice(0, 4).map((tunnel) => ({
    id: tunnel.id,
    title: tunnel.name,
    meta: tunnel.server_name ?? tunnel.hostname ?? "Внешний туннель",
    tone: "destructive",
  }));

  return (
    <div className="space-y-4">
      <PageHeader
        title="Дашборд"
        description="Сводка состояния парка, трафик и последние инциденты."
        actions={
          <Button asChild size="sm">
            <Link to="/servers/new">
              <Plus />
              Добавить сервер
            </Link>
          </Button>
        }
      />

      {me.data?.weak_password ? (
        <Alert variant="warning">
          <TriangleAlert aria-hidden />
          <div className="flex flex-1 flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <AlertTitle>Слабый пароль администратора</AlertTitle>
              <AlertDescription>
                Пароль из <code>.env</code> короче 12 символов. Смените его — предупреждение исчезнет.
              </AlertDescription>
            </div>
            <Button asChild size="sm" variant="outline" className="shrink-0">
              <Link to="/settings">
                Сменить пароль
                <ArrowRight />
              </Link>
            </Button>
          </div>
        </Alert>
      ) : null}

      {!routing.loading && !routing.ready ? (
        <Alert variant="warning">
          <CircleAlert aria-hidden />
          <div className="flex flex-1 flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <AlertTitle>Проксирование не настроено</AlertTitle>
              <AlertDescription>
                Пока профиль невалиден, entry-узлы работают в режиме block-all.
              </AlertDescription>
            </div>
            <Button asChild size="sm" className="shrink-0">
              <Link to="/sites" search={{ focus: "default" }}>
                Настроить маршрутизацию
                <ArrowRight />
              </Link>
            </Button>
          </div>
        </Alert>
      ) : null}

      <QueryState
        isLoading={overview.isLoading}
        isError={overview.isError}
        error={overview.error}
        onRetry={() => void overview.refetch()}
        rows={2}
      >
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <StatCard
            label="Узлы онлайн"
            value={`${formatNumber(nodesOnline)} / ${formatNumber(nodesTotal)}`}
            icon={Server}
            tone={nodesTotal > 0 && nodesOnline === nodesTotal ? "success" : "warning"}
            hint="heartbeat за последние 90 секунд"
          />
          <StatCard
            label="Трафик за сегодня"
            value={formatBytes(trafficTotal)}
            icon={Activity}
            tone="primary"
            hint="uplink + downlink по всем узлам"
          />
          <StatCard
            label="Ревизии"
            value={revisionValue}
            icon={RefreshCw}
            tone={signals.unappliedServers.length > 0 ? "warning" : "success"}
            hint={revisionHint}
          />
          <StatCard
            label="Открытые инциденты"
            value={formatNumber(signals.activeIncidents.length)}
            icon={CircleAlert}
            tone={signals.activeIncidents.length > 0 ? "destructive" : "success"}
            hint={
              signals.criticalIncidents > 0
                ? `${signals.criticalIncidents} критичных`
                : "Критичных нет"
            }
          />
        </div>
      </QueryState>

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
        <div className="min-w-0 space-y-4">
          <Card>
            <CardHeader className="flex-row items-start justify-between gap-3">
              <div className="space-y-1">
                <CardTitle>Трафик</CardTitle>
                <CardDescription>
                  Разбивка по узлам · {RANGE_LABELS[range]} · данные обновляются каждую минуту
                </CardDescription>
              </div>
              <Select value={range} onValueChange={(value) => setRange(value as TrafficRange)}>
                <SelectTrigger className="w-32" aria-label="Период графика">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(Object.keys(RANGE_LABELS) as TrafficRange[]).map((value) => (
                    <SelectItem key={value} value={value}>
                      {RANGE_LABELS[value]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </CardHeader>
            <CardContent>
              <QueryState
                isLoading={traffic.isLoading}
                isError={traffic.isError}
                error={traffic.error}
                onRetry={() => void traffic.refetch()}
                rows={2}
              >
                <TrafficChart data={traffic.data} range={range} height={280} />
              </QueryState>
            </CardContent>
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <CardTitle>Последние инциденты</CardTitle>
                <CardDescription>Критичные события и деградации узлов и выходов.</CardDescription>
              </CardHeader>
              <CardContent>
                <IncidentsList limit={5} compact />
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>Состояние профиля</CardTitle>
                <CardDescription>Маршрутизация, выходы и сетевые показатели.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-3 text-sm">
                <DetailRow label="Профиль">
                  <Badge variant={routing.enabled ? "default" : "muted"}>
                    {routing.enabled ? "Включён" : "Выключен"}
                  </Badge>
                </DetailRow>
                <DetailRow label="Маршрутизация">
                  <Badge variant={routing.ready ? "success" : "destructive"}>{routingValue}</Badge>
                </DetailRow>
                <DetailRow label="Выходов по умолчанию">
                  {formatNumber(routing.defaultExits.length)}
                </DetailRow>
                <DetailRow label="Доступно из них">
                  {formatNumber(routing.healthyDefaultExits.length)}
                </DetailRow>
                <DetailRow label="Активные соединения">{formatNumber(connections)}</DetailRow>
                <DetailRow label="Ошибки за час">{formatNumber(errors)}</DetailRow>
                <DetailRow label="Uptime 24 ч">{formatPercent(uptime)}</DetailRow>
                <DetailRow
                  label={
                    <span className="flex items-center gap-2">
                      <Gauge className="size-4" /> Вошёл как
                    </span>
                  }
                >
                  <span className="block max-w-40 truncate">{me.data?.email ?? "—"}</span>
                </DetailRow>
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader>
              <CardTitle>Быстрые действия</CardTitle>
              <CardDescription>Типовые шаги настройки панели.</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-2 sm:grid-cols-2">
              <Button asChild variant="outline" className="justify-start">
                <Link to="/servers/new">
                  <Plus />
                  Добавить сервер
                </Link>
              </Button>
              <Button asChild variant="outline" className="justify-start">
                <Link to="/sites" search={{ focus: "default" }}>
                  <Globe2 />
                  Настроить маршрутизацию
                </Link>
              </Button>
              <Button asChild variant="outline" className="justify-start">
                <Link to="/clients">
                  <Users />
                  Создать клиента
                </Link>
              </Button>
              <Button asChild variant="outline" className="justify-start">
                <Link to="/exits">
                  <Waypoints />
                  Проверить выходы
                </Link>
              </Button>
            </CardContent>
          </Card>
        </div>

        <aside className="space-y-4">
          <ReminderCard
            title="Лимит трафика"
            count={signals.limitWatchClients.length}
            icon={Hourglass}
            items={limitItems}
            loading={signals.loading}
            emptyText="Все клиенты в пределах лимита"
            action={
              <Link
                to="/clients"
                className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
              >
                Все клиенты
                <ArrowRight className="size-4" />
              </Link>
            }
          />
          <ReminderCard
            title="Неприменённые ревизии"
            count={signals.unappliedServers.length}
            icon={RefreshCw}
            items={unappliedItems}
            loading={signals.loading}
            emptyText="Все узлы на последней ревизии"
            action={
              <Link
                to="/servers"
                search={{ status: "lag" }}
                className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
              >
                Все серверы
                <ArrowRight className="size-4" />
              </Link>
            }
          />
          <ReminderCard
            title="Ошибки узлов"
            count={signals.failingServers.length}
            icon={TriangleAlert}
            items={failingItems}
            loading={signals.loading}
            emptyText="Узлы работают штатно"
            action={
              <Link
                to="/servers"
                search={{ status: "failing" }}
                className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
              >
                Все серверы
                <ArrowRight className="size-4" />
              </Link>
            }
          />
          <ReminderCard
            title="Требует очистки"
            count={signals.cleanupTunnels.length}
            icon={Cloud}
            items={cleanupItems}
            loading={signals.loading}
            emptyText="Туннелей, требующих очистки, нет"
            tone="destructive"
            action={
              <Link
                to="/cloudflare-tunnels"
                search={{ status: "cleanup_required" }}
                className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
              >
                Все туннели
                <ArrowRight className="size-4" />
              </Link>
            }
          />
        </aside>
      </div>
    </div>
  );
}
