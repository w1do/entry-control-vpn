import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearch } from "@tanstack/react-router";
import {
  Activity,
  ArrowRight,
  CircleAlert,
  Ellipsis,
  FolderOpen,
  FolderPlus,
  Loader2,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  SearchX,
  Server,
  Settings2,
  Stethoscope,
  Trash2,
  TriangleAlert,
} from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { JobDialog } from "@/components/common/job-dialog";
import { QueryState } from "@/components/common/query-state";
import { EmptyState } from "@/components/domain/empty-state";
import { ListPage } from "@/components/domain/list-page";
import { ListRow } from "@/components/domain/list-row";
import { PageHeader } from "@/components/domain/page-header";
import { ReminderCard, type ReminderItem } from "@/components/domain/reminder-card";
import { CardSkeleton, ListSkeleton } from "@/components/domain/skeleton";
import { GroupSettingsDialog } from "@/components/groups/group-settings-dialog";
import { ServerDeleteDialog } from "@/components/servers/server-delete-dialog";
import {
  ServerRevisionBadge,
  isServerRevisionBehind,
} from "@/components/servers/server-revision-badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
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
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ServerStatusBadge } from "@/components/ui/status-badge";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { ServerAction, Server as ServerModel, ServerRole, SettingsGroup } from "@/lib/api-types";
import { usePanelSignals } from "@/lib/panel-signals";
import { clientsQuery, exitsQuery, groupsQuery, queryKeys, serversQuery } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import {
  formatBytes,
  formatPercent,
  formatRelative,
  normalizeTraffic,
  regionLabel,
  roleLabel,
  serverStatusLabel,
} from "@/lib/utils";

const ACTION_TITLES: Record<ServerAction, string> = {
  reapply: "Переприменение конфигурации",
  restart: "Перезапуск сервисов",
  reinstall: "Переустановка узла",
  diagnose: "Диагностика узла",
};

const GROUP_COLOR_TOKENS = [
  "--chart-2",
  "--chart-5",
  "--chart-6",
  "--chart-3",
  "--chart-4",
  "--chart-1",
  "--muted-foreground",
];

type RoleFilter = "all" | ServerRole;
type StatusFilter =
  | "all"
  | "online"
  | "degraded"
  | "offline"
  | "failed"
  | "provisioning"
  | "new"
  | "delete_pending"
  | "failing"
  | "lag";

function resolveColorToken(token: string): string {
  if (typeof window === "undefined") return token;
  const value = getComputedStyle(document.documentElement).getPropertyValue(token).trim();
  return value || token;
}

function splitTags(value: string): string[] {
  return value
    .split(/[,;]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)
    .slice(0, 12);
}

function matchesStatus(server: ServerModel, filter: StatusFilter, latestRevisionId?: number): boolean {
  switch (filter) {
    case "all":
      return true;
    case "failing":
      return (
        server.status === "offline" || server.status === "degraded" || server.status === "failed"
      );
    case "lag":
      return isServerRevisionBehind(server, latestRevisionId);
    default:
      return server.status === filter;
  }
}

function SummaryRow({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-semibold tabular-nums text-foreground">{value}</span>
    </div>
  );
}

interface ServerGroupDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  group: SettingsGroup | null;
  servers: ServerModel[];
  onSaved: () => void;
}

function ServerGroupDialog({
  open,
  onOpenChange,
  group,
  servers,
  onSaved,
}: ServerGroupDialogProps) {
  const { success } = useToast();
  const colorPresets = useMemo(
    () => GROUP_COLOR_TOKENS.map((token) => resolveColorToken(token)),
    [],
  );
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [color, setColor] = useState(() => resolveColorToken(GROUP_COLOR_TOKENS[0]));
  const [tagsText, setTagsText] = useState("");
  const [serverIds, setServerIds] = useState<number[]>([]);
  const [enabled, setEnabled] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    if (group) {
      setName(group.name);
      setDescription(group.description ?? "");
      setColor(group.color || colorPresets[0]);
      setTagsText(group.tags.join(", "));
      setServerIds(group.server_ids);
      setEnabled(group.enabled);
    } else {
      setName("");
      setDescription("");
      setColor(colorPresets[0]);
      setTagsText("");
      setServerIds([]);
      setEnabled(true);
    }
  }, [open, group, colorPresets]);

  const save = useMutation({
    mutationFn: () => {
      const payload = {
        name: name.trim(),
        description: description.trim() || null,
        color,
        tags: splitTags(tagsText),
        server_ids: serverIds,
        enabled,
      };
      return group ? api.groups.update(group.id, payload) : api.groups.create(payload);
    },
    onSuccess: () => {
      success(group ? "Группа обновлена" : "Группа создана");
      onSaved();
      onOpenChange(false);
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  function toggleServer(serverId: number) {
    setServerIds((current) =>
      current.includes(serverId)
        ? current.filter((id) => id !== serverId)
        : [...current, serverId],
    );
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError("Укажите название группы — например «den» или «VLAD»");
      return;
    }
    if (serverIds.length === 0) {
      setError("Выберите хотя бы один сервер");
      return;
    }
    save.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <FolderPlus className="size-5 text-muted-foreground" />
            {group ? `Группа «${group.name}»` : "Новая группа серверов"}
          </DialogTitle>
          <DialogDescription>
            Папка на странице серверов. Entry-узел и выходы определяются автоматически по
            выбранным серверам: entry берётся из роли, exit — из exit-серверов.
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <div className="grid gap-4 sm:grid-cols-[1fr_auto]">
            <FormField label="Название" htmlFor="server-group-name" required hint="Например: den или VLAD">
              <Input
                id="server-group-name"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="den"
                autoComplete="off"
              />
            </FormField>
            <FormField label="Цвет">
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  aria-label="Цвет группы"
                  value={color}
                  onChange={(event) => setColor(event.target.value)}
                  className="size-10 cursor-pointer rounded-[14px] border border-border bg-card-alt p-1"
                />
                <div className="flex flex-wrap gap-1.5">
                  {colorPresets.map((preset) => (
                    <button
                      key={preset}
                      type="button"
                      aria-label={`Выбрать цвет ${preset}`}
                      onClick={() => setColor(preset)}
                      className="size-5 rounded-full border-2 border-transparent transition-colors hover:border-border"
                      style={{ backgroundColor: preset }}
                    />
                  ))}
                </div>
              </div>
            </FormField>
          </div>

          <FormField label="Теги" htmlFor="server-group-tags" hint="Через запятую: клиент, den, США">
            <Input
              id="server-group-tags"
              value={tagsText}
              onChange={(event) => setTagsText(event.target.value)}
              placeholder="den, клиент"
            />
          </FormField>

          <FormField label="Описание" htmlFor="server-group-description" hint="Необязательно">
            <Textarea
              id="server-group-description"
              rows={2}
              value={description}
              onChange={(event) => setDescription(event.target.value)}
              placeholder="Например: den NL → US"
            />
          </FormField>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <p className="text-sm font-medium">Серверы группы</p>
              <Badge variant="muted">{serverIds.length} выбрано</Badge>
            </div>
            <div className="max-h-72 overflow-y-auto rounded-[14px] border border-border">
              {servers.length === 0 ? (
                <p className="px-4 py-4 text-sm text-muted-foreground">Серверов пока нет.</p>
              ) : (
                servers.map((server) => {
                  const checked = serverIds.includes(server.id);
                  return (
                    <label
                      key={server.id}
                      className="flex cursor-pointer items-center gap-3 border-b border-border px-4 py-2.5 text-sm last:border-b-0 hover:bg-accent"
                    >
                      <Checkbox
                        checked={checked}
                        onCheckedChange={() => toggleServer(server.id)}
                        aria-label={`Добавить сервер ${server.name}`}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{server.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {server.host} · {roleLabel(server.roles)} · {regionLabel(server.region)}
                        </span>
                      </span>
                      <ServerStatusBadge status={server.status} />
                    </label>
                  );
                })
              )}
            </div>
            <p className="text-xs text-muted-foreground">
              Entry и выходы группы будут выбраны автоматически: первый entry/both-сервер станет
              входом, exit-серверы — выходами.
            </p>
          </div>

          <div className="flex items-center justify-between gap-3 rounded-[14px] border border-border p-4">
            <div>
              <p className="text-sm font-medium">Группа включена</p>
              <p className="text-xs text-muted-foreground">
                Выключенная группа не участвует в маршрутизации клиентов
              </p>
            </div>
            <Switch
              checked={enabled}
              onCheckedChange={setEnabled}
              aria-label="Включить группу"
            />
          </div>

          {error ? (
            <Alert variant="destructive">
              <CircleAlert aria-hidden />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}

          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Отмена
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? <Loader2 className="animate-spin" /> : null}
              {group ? "Сохранить" : "Создать группу"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function ServersPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const servers = useQuery(serversQuery);
  const groups = useQuery(groupsQuery);
  const exits = useQuery(exitsQuery);
  const clients = useQuery(clientsQuery);
  const signals = usePanelSignals();
  const search = useSearch({ from: "/_app/servers/" });
  const [query, setQuery] = useState("");
  const [roleFilter, setRoleFilter] = useState<RoleFilter>("all");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>(search.status ?? "all");
  const [job, setJob] = useState<{ id: number; title: string } | null>(null);
  const [groupDialogOpen, setGroupDialogOpen] = useState(false);
  const [editingGroup] = useState<SettingsGroup | null>(null);
  const [settingsGroup, setSettingsGroup] = useState<SettingsGroup | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<ServerModel | null>(null);

  const action = useMutation({
    mutationFn: ({ id, actionName }: { id: number; actionName: ServerAction }) =>
      api.servers.action(id, actionName),
    onSuccess: (response, variables) => {
      setJob({ id: response.job_id, title: ACTION_TITLES[variables.actionName] });
    },
    onError: (mutationError) => toastError("Не удалось запустить задачу", errorMessage(mutationError)),
  });

  const latestRevisionId = signals.latestRevision?.id;
  const allServers = servers.data ?? [];
  const loading = servers.isLoading || groups.isLoading;

  const filteredServers = useMemo(() => {
    const term = query.trim().toLowerCase();
    return allServers.filter((server) => {
      if (roleFilter !== "all" && server.roles !== roleFilter) return false;
      if (!matchesStatus(server, statusFilter, latestRevisionId)) return false;
      if (!term) return true;
      const haystack = [
        server.name,
        server.host,
        server.region,
        roleLabel(server.roles),
        regionLabel(server.region),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(term);
    });
  }, [allServers, query, roleFilter, statusFilter, latestRevisionId]);

  const sections = useMemo(() => {
    const grouped = new Set<number>();
    const result: Array<{ key: string; group: SettingsGroup | null; items: ServerModel[] }> = [];
    const filteredById = new Map(filteredServers.map((server) => [server.id, server]));
    for (const group of groups.data ?? []) {
      const items = group.server_ids
        .map((serverId) => filteredById.get(serverId))
        .filter((server): server is ServerModel => Boolean(server));
      for (const server of items) grouped.add(server.id);
      if (items.length > 0) result.push({ key: `group-${group.id}`, group, items });
    }
    const ungrouped = filteredServers.filter((server) => !grouped.has(server.id));
    if (ungrouped.length > 0) result.push({ key: "ungrouped", group: null, items: ungrouped });
    return result;
  }, [groups.data, filteredServers]);

  const hasFilters = query.trim() !== "" || roleFilter !== "all" || statusFilter !== "all";
  const onlineCount = allServers.filter((server) => server.status === "online").length;
  const totalTraffic = allServers.reduce(
    (sum, server) => sum + normalizeTraffic(server.traffic_24h).total,
    0,
  );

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

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.servers });
    void queryClient.invalidateQueries({ queryKey: queryKeys.groups });
  };

  function resetFilters() {
    setQuery("");
    setRoleFilter("all");
    setStatusFilter("all");
  }

  function applyStatusFilter(filter: StatusFilter) {
    setRoleFilter("all");
    setQuery("");
    setStatusFilter(filter);
  }

  function renderServerRow(server: ServerModel) {
    return (
      <div
        key={server.id}
        className="cursor-pointer"
        onClick={(event) => {
          if ((event.target as HTMLElement).closest("a,button")) return;
          void navigate({
            to: "/servers/$serverId",
            params: { serverId: String(server.id) },
          });
        }}
      >
        <ListRow
          icon={Server}
          title={
            <Link
              to="/servers/$serverId"
              params={{ serverId: String(server.id) }}
              className="rounded-sm text-foreground outline-none hover:text-primary focus-visible:ring-2 focus-visible:ring-ring"
              onClick={(event) => event.stopPropagation()}
            >
              {server.name}
            </Link>
          }
          subtitle={`${server.host} · heartbeat ${formatRelative(server.last_seen_at)}`}
          type={`${roleLabel(server.roles)} · ${regionLabel(server.region)}`}
          period={`${formatPercent(server.uptime_24h_pct)} · ${formatBytes(normalizeTraffic(server.traffic_24h).total)}`}
          status={
            <span className="flex flex-wrap items-center justify-end gap-1.5">
              <ServerStatusBadge status={server.status} />
              <ServerRevisionBadge server={server} latestRevisionId={latestRevisionId} />
            </span>
          }
          menu={
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button
                  variant="ghost"
                  size="icon"
                  className="size-9"
                  aria-label={`Действия для ${server.name}`}
                >
                  <Ellipsis className="size-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem
                  onClick={() =>
                    void navigate({
                      to: "/servers/$serverId",
                      params: { serverId: String(server.id) },
                    })
                  }
                >
                  <Activity className="size-4" />
                  Открыть карточку
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  onClick={() => action.mutate({ id: server.id, actionName: "reapply" })}
                >
                  <RefreshCw className="size-4" />
                  Переприменить конфиг
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => action.mutate({ id: server.id, actionName: "restart" })}
                >
                  <RotateCcw className="size-4" />
                  Перезапустить сервисы
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => action.mutate({ id: server.id, actionName: "diagnose" })}
                >
                  <Stethoscope className="size-4" />
                  Диагностика
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem destructive onClick={() => setDeleteTarget(server)}>
                  <Trash2 className="size-4" />
                  Удалить сервер
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          }
        />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title="Серверы"
        count={servers.data ? filteredServers.length : undefined}
        description="Узлы Xray: entry принимает клиентов, exit выпускает трафик сайтов. Серверы можно объединять в группы-папки."
        actions={
          <>
            <Button
              variant="outline"
              size="sm"
              onClick={() => setGroupDialogOpen(true)}
            >
              <FolderPlus />
              Новая группа
            </Button>
            <Button asChild size="sm">
              <Link to="/servers/new">
                <Plus />
                Добавить сервер
              </Link>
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
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="Поиск по имени, host или региону"
              aria-label="Поиск серверов"
              className="rounded-full pl-9"
            />
          </div>
        }
        filter={
          <>
            <Select
              value={roleFilter}
              onValueChange={(value) => setRoleFilter(value as RoleFilter)}
            >
              <SelectTrigger className="w-40 rounded-full" aria-label="Фильтр по роли">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">Все роли</SelectItem>
                <SelectItem value="entry">Entry</SelectItem>
                <SelectItem value="exit">Exit</SelectItem>
                <SelectItem value="both">Entry + Exit</SelectItem>
              </SelectContent>
            </Select>
            <Select
              value={statusFilter}
              onValueChange={(value) => setStatusFilter(value as StatusFilter)}
            >
              <SelectTrigger className="w-48 rounded-full" aria-label="Фильтр по статусу">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">Все статусы</SelectItem>
                <SelectItem value="online">Онлайн</SelectItem>
                <SelectItem value="degraded">Деградация</SelectItem>
                <SelectItem value="offline">Офлайн</SelectItem>
                <SelectItem value="failed">Ошибка</SelectItem>
                <SelectItem value="provisioning">Провижининг</SelectItem>
                <SelectItem value="new">Новый</SelectItem>
                <SelectItem value="delete_pending">Удаляется</SelectItem>
                <SelectItem value="failing">С ошибками</SelectItem>
                <SelectItem value="lag">Отстают от ревизии</SelectItem>
              </SelectContent>
            </Select>
          </>
        }
      />

      {loading ? (
        <div className="grid gap-5 xl:grid-cols-[minmax(0,1fr)_310px] xl:gap-5 2xl:grid-cols-[minmax(0,1fr)_340px]">
          <ListSkeleton rows={4} />
          <aside className="space-y-5 xl:space-y-6">
            <CardSkeleton />
            <CardSkeleton />
            <CardSkeleton />
          </aside>
        </div>
      ) : servers.isError ? (
        <QueryState
          isLoading={false}
          isError
          error={servers.error}
          onRetry={() => void servers.refetch()}
        >
          {null}
        </QueryState>
      ) : (
        <ListPage
          header={null}
          aside={
            <>
              <Card>
                <CardHeader>
                  <CardTitle>Парк узлов</CardTitle>
                  <CardDescription>Сводка по всем серверам.</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                  <SummaryRow label="Онлайн" value={`${onlineCount} / ${allServers.length}`} />
                  <SummaryRow label="Трафик 24 ч" value={formatBytes(totalTraffic)} />
                  <SummaryRow
                    label="Последняя ревизия"
                    value={signals.latestRevision ? `#${signals.latestRevision.id}` : "—"}
                  />
                </CardContent>
              </Card>
              <ReminderCard
                title="Неприменённые ревизии"
                count={signals.unappliedServers.length}
                icon={RefreshCw}
                items={unappliedItems}
                loading={signals.loading}
                emptyText="Все узлы на последней ревизии"
                action={
                  signals.unappliedServers.length > 0 ? (
                    <button
                      type="button"
                      className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
                      onClick={() => applyStatusFilter("lag")}
                    >
                      Показать отстающие
                      <ArrowRight className="size-4" />
                    </button>
                  ) : undefined
                }
              />
              <ReminderCard
                title="Ошибки узлов"
                count={signals.failingServers.length}
                icon={TriangleAlert}
                items={failingItems}
                loading={signals.loading}
                emptyText="Узлы работают штатно"
                tone="destructive"
                action={
                  signals.failingServers.length > 0 ? (
                    <button
                      type="button"
                      className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
                      onClick={() => applyStatusFilter("failing")}
                    >
                      Показать ошибки
                      <ArrowRight className="size-4" />
                    </button>
                  ) : undefined
                }
              />
            </>
          }
        >
          {allServers.length === 0 ? (
            <EmptyState
              icon={Server}
              title="Серверов пока нет"
              description="Добавьте первый VPS по SSH — панель сама установит Xray, агента, юниты systemd и настроит firewall."
              action={
                <Button asChild size="sm">
                  <Link to="/servers/new">
                    <Plus />
                    Добавить сервер
                  </Link>
                </Button>
              }
            />
          ) : filteredServers.length === 0 ? (
            <EmptyState
              icon={SearchX}
              title="Ничего не найдено"
              description="Серверы не соответствуют запросу или фильтру. Измените условия поиска."
              action={
                <Button variant="outline" size="sm" onClick={resetFilters}>
                  Сбросить фильтр
                </Button>
              }
            />
          ) : (
            <div className="space-y-4">
              {sections.map((section) => (
                <section key={section.key} className="space-y-3.5">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2.5 rounded-card border border-border bg-card-alt px-5 py-4 sm:px-6">
                    <div className="flex items-center gap-2">
                      <FolderOpen
                        className="size-5"
                        style={section.group?.color ? { color: section.group.color } : undefined}
                        aria-hidden
                      />
                      <h2 className="text-base font-semibold text-foreground">
                        {section.group?.name ?? "Без группы"}
                      </h2>
                      <Badge variant="muted">{section.items.length}</Badge>
                    </div>
                    {section.group ? (
                      <>
                        {section.group.tags.map((tag) => (
                          <Badge key={tag} variant="secondary" className="font-normal">
                            {tag}
                          </Badge>
                        ))}
                        <span className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                          <Badge variant="outline" className="font-normal">
                            вход:{" "}
                            {section.group.servers
                              .filter(
                                (server) => server.roles === "entry" || server.roles === "both",
                              )
                              .map((server) => server.name)
                              .join(", ") || "любой"}
                          </Badge>
                          <Badge variant="outline" className="font-normal">
                            выход:{" "}
                            {section.group.servers
                              .filter(
                                (server) => server.roles === "exit" || server.roles === "both",
                              )
                              .map((server) => server.name)
                              .join(", ") || "не выбран"}
                          </Badge>
                        </span>
                        <Button
                          type="button"
                          variant="ghost"
                          className="ml-auto"
                          onClick={() => setSettingsGroup(section.group)}
                        >
                          <Settings2 />
                          Настройки
                        </Button>
                      </>
                    ) : (
                      <span className="text-xs text-muted-foreground">серверы вне групп</span>
                    )}
                  </div>
                  <div className="space-y-2.5">{section.items.map(renderServerRow)}</div>
                </section>
              ))}
              {hasFilters ? (
                <div className="flex justify-center">
                  <Button variant="ghost" size="sm" onClick={resetFilters}>
                    Сбросить фильтр
                  </Button>
                </div>
              ) : null}
            </div>
          )}
        </ListPage>
      )}

      <GroupSettingsDialog
        group={settingsGroup}
        open={settingsGroup !== null}
        onOpenChange={(open) => {
          if (!open) setSettingsGroup(null);
        }}
        servers={servers.data ?? []}
        exits={exits.data ?? []}
        clients={clients.data ?? []}
        onSaved={invalidate}
      />

      <ServerGroupDialog
        open={groupDialogOpen}
        onOpenChange={setGroupDialogOpen}
        group={editingGroup}
        servers={servers.data ?? []}
        onSaved={invalidate}
      />

      <ServerDeleteDialog
        server={deleteTarget}
        open={deleteTarget !== null}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        onDeleted={invalidate}
      />

      <JobDialog
        open={job !== null}
        onOpenChange={(open) => {
          if (!open) setJob(null);
        }}
        jobId={job?.id ?? null}
        title={job?.title ?? "Задача"}
        onDone={() => {
          invalidate();
          success("Задача выполнена");
        }}
      />
    </div>
  );
}
