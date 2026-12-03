import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import {
  Activity,
  CircleAlert,
  Ellipsis,
  FolderOpen,
  FolderPlus,
  Loader2,
  Plus,
  Settings2,
  RefreshCw,
  RotateCcw,
  Server,
  Stethoscope,
} from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { JobDialog } from "@/components/common/job-dialog";
import { GroupSettingsDialog } from "@/components/groups/group-settings-dialog";
import { QueryState } from "@/components/common/query-state";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { ServerStatusBadge } from "@/components/ui/status-badge";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { ServerAction, Server as ServerModel, SettingsGroup } from "@/lib/api-types";
import { clientsQuery, exitsQuery, groupsQuery, queryKeys, serversQuery } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import {
  formatBytes,
  formatPercent,
  formatRelative,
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

const GROUP_COLORS = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#a855f7", "#64748b"];

function splitTags(value: string): string[] {
  return value
    .split(/[,;]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)
    .slice(0, 12);
}

/* ---------- Диалог группы серверов ---------- */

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
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [color, setColor] = useState(GROUP_COLORS[0]);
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
      setColor(group.color || GROUP_COLORS[0]);
      setTagsText(group.tags.join(", "));
      setServerIds(group.server_ids);
      setEnabled(group.enabled);
    } else {
      setName("");
      setDescription("");
      setColor(GROUP_COLORS[0]);
      setTagsText("");
      setServerIds([]);
      setEnabled(true);
    }
  }, [open, group]);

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
                  className="size-10 cursor-pointer rounded-md border bg-transparent p-1"
                />
                <div className="flex flex-wrap gap-1">
                  {GROUP_COLORS.map((preset) => (
                    <button
                      key={preset}
                      type="button"
                      aria-label={`Выбрать цвет ${preset}`}
                      onClick={() => setColor(preset)}
                      className="size-5 rounded-full border-2 border-transparent transition-transform hover:scale-110"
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
            <div className="max-h-72 overflow-y-auto rounded-lg border">
              {servers.length === 0 ? (
                <p className="px-3 py-4 text-sm text-muted-foreground">Серверов пока нет.</p>
              ) : (
                servers.map((server) => {
                  const checked = serverIds.includes(server.id);
                  return (
                    <label
                      key={server.id}
                      className="flex cursor-pointer items-center gap-3 border-b px-3 py-2 text-sm last:border-b-0 hover:bg-accent"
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

          <div className="flex items-center justify-between rounded-lg border p-3">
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

/* ---------- Страница ---------- */

export function ServersPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const servers = useQuery(serversQuery);
  const groups = useQuery(groupsQuery);
  const exits = useQuery(exitsQuery);
  const clients = useQuery(clientsQuery);
  const [job, setJob] = useState<{ id: number; title: string } | null>(null);
  const [groupDialogOpen, setGroupDialogOpen] = useState(false);
  const [editingGroup, setEditingGroup] = useState<SettingsGroup | null>(null);
  const [settingsGroup, setSettingsGroup] = useState<SettingsGroup | null>(null);

  const action = useMutation({
    mutationFn: ({ id, actionName }: { id: number; actionName: ServerAction }) =>
      api.servers.action(id, actionName),
    onSuccess: (response, variables) => {
      setJob({ id: response.job_id, title: ACTION_TITLES[variables.actionName] });
    },
    onError: (mutationError) => toastError("Не удалось запустить задачу", errorMessage(mutationError)),
  });

  const serverById = useMemo(() => {
    const map = new Map<number, ServerModel>();
    for (const server of servers.data ?? []) map.set(server.id, server);
    return map;
  }, [servers.data]);

  /** Папки групп + «Без группы»: сервер может входить в несколько групп. */
  const sections = useMemo(() => {
    const grouped = new Set<number>();
    const result: Array<{ key: string; group: SettingsGroup | null; items: ServerModel[] }> = [];
    for (const group of groups.data ?? []) {
      const items = group.server_ids
        .map((serverId) => serverById.get(serverId))
        .filter((server): server is ServerModel => Boolean(server));
      for (const server of items) grouped.add(server.id);
      if (items.length > 0) result.push({ key: `group-${group.id}`, group, items });
    }
    const ungrouped = (servers.data ?? []).filter((server) => !grouped.has(server.id));
    if (ungrouped.length > 0 || result.length === 0) {
      result.push({ key: "ungrouped", group: null, items: ungrouped });
    }
    return result;
  }, [groups.data, serverById, servers.data]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.servers });
    void queryClient.invalidateQueries({ queryKey: queryKeys.groups });
  };

  function renderServerRow(server: ServerModel) {
    return (
      <TableRow
        key={server.id}
        className="cursor-pointer"
        onClick={() => void navigate({ to: "/servers/$serverId", params: { serverId: String(server.id) } })}
      >
        <TableCell>
          <div className="font-medium">{server.name}</div>
          <div className="text-xs text-muted-foreground">{server.host}</div>
        </TableCell>
        <TableCell>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="outline">{roleLabel(server.roles)}</Badge>
            <span className="text-sm text-muted-foreground">{regionLabel(server.region)}</span>
          </div>
        </TableCell>
        <TableCell>
          <ServerStatusBadge status={server.status} />
        </TableCell>
        <TableCell className="text-xs text-muted-foreground">
          <div>agent {server.agent_version ?? "—"}</div>
          <div>xray {server.xray_version ?? "—"}</div>
        </TableCell>
        <TableCell className="text-sm">{formatRelative(server.last_seen_at)}</TableCell>
        <TableCell>
          <span
            className={
              (server.uptime_24h_pct ?? 0) >= 99
                ? "text-success"
                : "text-warning"
            }
          >
            {formatPercent(server.uptime_24h_pct)}
          </span>
        </TableCell>
        <TableCell className="text-sm">
          {formatBytes(normalizeTraffic(server.traffic_24h).total)}
        </TableCell>
        <TableCell onClick={(event) => event.stopPropagation()}>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label={`Действия для ${server.name}`}>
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
            </DropdownMenuContent>
          </DropdownMenu>
        </TableCell>
      </TableRow>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Серверы"
        description="Узлы Xray: entry принимает клиентов, exit выпускает трафик сайтов. Серверы можно объединять в группы-папки: den, VLAD и т.д."
        actions={
          <div className="flex flex-wrap gap-2">
            <Button
              variant="outline"
              onClick={() => {
                setEditingGroup(null);
                setGroupDialogOpen(true);
              }}
            >
              <FolderPlus />
              Новая группа
            </Button>
            <Button asChild>
              <Link to="/servers/new">
                <Plus />
                Добавить сервер
              </Link>
            </Button>
          </div>
        }
      />

      <QueryState
        isLoading={servers.isLoading}
        isError={servers.isError}
        error={servers.error}
        onRetry={() => void servers.refetch()}
        rows={4}
      >
        {(servers.data ?? []).length === 0 ? (
          <EmptyState
            icon={Server}
            title="Серверов пока нет"
            description="Добавьте первый VPS по SSH — панель сама установит Xray, агента, юниты systemd и настроит firewall."
            action={
              <Button asChild>
                <Link to="/servers/new">
                  <Plus />
                  Добавить сервер
                </Link>
              </Button>
            }
          />
        ) : (
          <div className="space-y-4">
            {sections.map((section) => (
              <Card key={section.key}>
                <CardContent className="p-0">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b bg-muted/20 px-4 py-3">
                    <div className="flex items-center gap-2">
                      <FolderOpen className="size-4" style={{ color: section.group?.color ?? undefined }} />
                      <span className="text-sm font-semibold">
                        {section.group?.name ?? "Без группы"}
                      </span>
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
                              .filter((server) => server.roles === "entry" || server.roles === "both")
                              .map((server) => server.name)
                              .join(", ") || "любой"}
                          </Badge>
                          <Badge variant="outline" className="font-normal">
                            выход:{" "}
                            {section.group.servers
                              .filter((server) => server.roles === "exit" || server.roles === "both")
                              .map((server) => server.name)
                              .join(", ") || "не выбран"}
                          </Badge>
                        </span>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="ml-auto"
                          onClick={() => setSettingsGroup(section.group)}
                        >
                          <Settings2 className="size-3.5" />
                          Настройки
                        </Button>
                      </>
                    ) : (
                      <span className="text-xs text-muted-foreground">серверы вне групп</span>
                    )}
                    <Badge variant="muted" className={section.group ? "" : "ml-auto"}>
                      {section.items.length}
                    </Badge>
                  </div>
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>Сервер</TableHead>
                        <TableHead>Роль / регион</TableHead>
                        <TableHead>Статус</TableHead>
                        <TableHead>Версии</TableHead>
                        <TableHead>Heartbeat</TableHead>
                        <TableHead title="Отдаётся backend, когда реализован расчёт uptime">Uptime 24 ч</TableHead>
                        <TableHead>Трафик 24 ч</TableHead>
                        <TableHead className="w-10" aria-label="Действия" />
                      </TableRow>
                    </TableHeader>
                    <TableBody>{section.items.map(renderServerRow)}</TableBody>
                  </Table>
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </QueryState>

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
        onOpenChange={(open) => {
          setGroupDialogOpen(open);
          if (!open) setEditingGroup(null);
        }}
        group={editingGroup}
        servers={servers.data ?? []}
        onSaved={invalidate}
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
