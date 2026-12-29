import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  ArrowRight,
  CircleAlert,
  Ellipsis,
  Folder,
  FolderOpen,
  FolderPlus,
  Loader2,
  Pencil,
  Plus,
  Search,
  Server as ServerIcon,
  Settings2,
  Tags,
  Trash2,
  Users,
  Waypoints,
} from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { QueryState } from "@/components/common/query-state";
import { ListPage } from "@/components/domain/list-page";
import { ReminderCard, type ReminderItem } from "@/components/domain/reminder-card";
import { GroupSettingsDialog } from "@/components/groups/group-settings-dialog";
import { AllowlistPicker } from "@/components/sites/allowlist-picker";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { EmptyState } from "@/components/ui/empty-state";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { PageHeader } from "@/components/ui/page-header";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { ExitHealthBadge, StatusBadge } from "@/components/ui/status-badge";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { Client, Exit, Server, SettingsGroup } from "@/lib/api-types";
import {
  clientsQuery,
  exitsQuery,
  groupsQuery,
  queryKeys,
  serversQuery,
} from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { cn, regionLabel } from "@/lib/utils";

const GROUP_COLORS = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#a855f7", "#64748b"];

type GroupFilter = "all" | "enabled" | "disabled" | "no-exits" | "no-clients";

const GROUP_FILTERS: { value: GroupFilter; label: string }[] = [
  { value: "all", label: "Все группы" },
  { value: "enabled", label: "Включённые" },
  { value: "disabled", label: "Выключенные" },
  { value: "no-exits", label: "Без выходов" },
  { value: "no-clients", label: "Без клиентов" },
];

function splitTags(value: string): string[] {
  return value
    .split(/[,;]+/)
    .map((tag) => tag.trim())
    .filter(Boolean)
    .slice(0, 12);
}

function entryLabel(group: SettingsGroup): string {
  if (group.entry_server_name) {
    return group.entry_server_region
      ? `${group.entry_server_region} · ${group.entry_server_name}`
      : group.entry_server_name;
  }
  return "любой entry";
}

function exitLabel(exit: SettingsGroup["exits"][number]): string {
  return exit.region ? regionLabel(exit.region) : exit.label;
}

/* ---------- Диалог группы ---------- */

interface GroupDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  group: SettingsGroup | null;
  exits: Exit[];
  servers: Server[];
  clients: Client[];
  onSaved: () => void;
}

interface GroupFormState {
  name: string;
  description: string;
  color: string;
  tagsText: string;
  entryServerId: string;
  exitIds: number[];
  clientIds: number[];
  enabled: boolean;
}

const EMPTY_FORM: GroupFormState = {
  name: "",
  description: "",
  color: GROUP_COLORS[0],
  tagsText: "",
  entryServerId: "any",
  exitIds: [],
  clientIds: [],
  enabled: true,
};

function GroupDialog({ open, onOpenChange, group, exits, servers, clients, onSaved }: GroupDialogProps) {
  const { success } = useToast();
  const [form, setForm] = useState<GroupFormState>(EMPTY_FORM);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    if (group) {
      setForm({
        name: group.name,
        description: group.description ?? "",
        color: group.color || GROUP_COLORS[0],
        tagsText: group.tags.join(", "),
        entryServerId: group.entry_server_id ? String(group.entry_server_id) : "any",
        exitIds: group.exit_ids,
        clientIds: group.clients.map((client) => client.id),
        enabled: group.enabled,
      });
    } else {
      setForm(EMPTY_FORM);
    }
  }, [open, group]);

  const entryServers = useMemo(
    () => servers.filter((server) => server.roles === "entry" || server.roles === "both"),
    [servers],
  );

  function update(patch: Partial<GroupFormState>) {
    setForm((current) => ({ ...current, ...patch }));
  }

  const save = useMutation({
    mutationFn: () => {
      const payload = {
        name: form.name.trim(),
        description: form.description.trim() || null,
        color: form.color,
        tags: splitTags(form.tagsText),
        entry_server_id: form.entryServerId === "any" ? null : Number(form.entryServerId),
        exit_ids: form.exitIds,
        client_ids: form.clientIds,
        enabled: form.enabled,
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

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!form.name.trim()) {
      setError("Укажите название группы — например «Клиент Дмитрий»");
      return;
    }
    if (form.exitIds.length === 0 && form.clientIds.length > 0) {
      setError("Выберите хотя бы один выход: иначе трафик клиентов группы будет блокироваться");
      return;
    }
    save.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
              <FolderPlus className="size-4.5" aria-hidden />
            </span>
            {group ? `Группа «${group.name}»` : "Новая группа настроек"}
          </DialogTitle>
          <DialogDescription>
            Папка клиента: entry-узел, цепочка выходов и состав клиентов. Клиенты группы
            маршрутизируются через её выходы вместо выхода по умолчанию.
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <div className="grid gap-4 sm:grid-cols-[1fr_auto]">
            <FormField label="Название" htmlFor="group-name" required hint="Например: Клиент Дмитрий">
              <Input
                id="group-name"
                value={form.name}
                onChange={(event) => update({ name: event.target.value })}
                placeholder="Клиент Дмитрий"
                autoComplete="off"
              />
            </FormField>
            <FormField label="Цвет">
              <div className="flex items-center gap-2">
                <input
                  type="color"
                  aria-label="Цвет группы"
                  value={form.color}
                  onChange={(event) => update({ color: event.target.value })}
                  className="size-10 cursor-pointer rounded-md border bg-transparent p-1"
                />
                <div className="flex flex-wrap gap-1">
                  {GROUP_COLORS.map((color) => (
                    <button
                      key={color}
                      type="button"
                      aria-label={`Выбрать цвет ${color}`}
                      onClick={() => update({ color })}
                      className={cn(
                        "size-5 rounded-full border-2 transition-transform hover:scale-110",
                        form.color === color ? "border-foreground" : "border-transparent",
                      )}
                      style={{ backgroundColor: color }}
                    />
                  ))}
                </div>
              </div>
            </FormField>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="Теги" htmlFor="group-tags" hint="Через запятую: vip, США, поддержка">
              <Input
                id="group-tags"
                value={form.tagsText}
                onChange={(event) => update({ tagsText: event.target.value })}
                placeholder="vip, США"
              />
            </FormField>
            <FormField label="Entry-узел">
              <Select
                value={form.entryServerId}
                onValueChange={(value) => update({ entryServerId: value })}
              >
                <SelectTrigger aria-label="Entry-узел группы">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="any">Любой entry (первый доступный)</SelectItem>
                  {entryServers.map((server) => (
                    <SelectItem key={server.id} value={String(server.id)}>
                      {server.name} · {regionLabel(server.region)} · {server.host}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </FormField>
          </div>

          <FormField label="Описание" htmlFor="group-description" hint="Необязательно">
            <Textarea
              id="group-description"
              rows={2}
              value={form.description}
              onChange={(event) => update({ description: event.target.value })}
              placeholder="Например: клиент из США, доступ к Anthropic и OpenAI"
            />
          </FormField>

          <div className="space-y-2">
            <p className="text-sm font-medium">Цепочка выходов</p>
            <AllowlistPicker
              exits={exits}
              value={form.exitIds}
              onChange={(ids) => update({ exitIds: ids })}
              warningTitle="Трафик клиентов группы пойдёт только через эти выходы"
              warningText="Если ни один выход не доступен, трафик клиентов группы блокируется (fail-closed); глобальный выход по умолчанию не используется. Порядок задаёт приоритет."
            />
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <p className="text-sm font-medium">Клиенты в группе</p>
              <Badge variant="muted">{form.clientIds.length} выбрано</Badge>
            </div>
            <div className="max-h-56 overflow-y-auto rounded-[14px] border border-border bg-card-alt/60">
              {clients.length === 0 ? (
                <p className="px-3 py-4 text-sm text-muted-foreground">
                  Клиентов пока нет. Создайте их на странице «Клиенты».
                </p>
              ) : (
                clients.map((client) => {
                  const checked = form.clientIds.includes(client.id);
                  return (
                    <label
                      key={client.id}
                      className="flex cursor-pointer items-center gap-3 border-b border-border px-3 py-2 text-sm last:border-b-0 hover:bg-accent"
                    >
                      <Checkbox
                        checked={checked}
                        onCheckedChange={() =>
                          update({
                            clientIds: checked
                              ? form.clientIds.filter((id) => id !== client.id)
                              : [...form.clientIds, client.id],
                          })
                        }
                        aria-label={`Добавить клиента ${client.name}`}
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-medium">{client.name}</span>
                        <span className="block truncate font-mono text-xs text-muted-foreground">
                          {client.email_tag}
                        </span>
                      </span>
                      {!client.enabled ? <Badge variant="muted">отключён</Badge> : null}
                      {client.group_id && client.group_id !== group?.id ? (
                        <Badge variant="warning">в другой группе</Badge>
                      ) : null}
                    </label>
                  );
                })
              )}
            </div>
            <p className="text-xs text-muted-foreground">
              Клиент может находиться только в одной группе. При сохранении он будет перенесён сюда.
            </p>
          </div>

          <div className="flex items-center justify-between gap-3 rounded-[14px] border border-border bg-card-alt p-4">
            <div>
              <p className="text-sm font-medium">Группа включена</p>
              <p className="text-xs text-muted-foreground">
                Отключённая группа не участвует в маршрутизации — её клиенты идут через глобальный default
              </p>
            </div>
            <Switch
              checked={form.enabled}
              onCheckedChange={(checked) => update({ enabled: checked })}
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

/* ---------- Карточка группы ---------- */

interface GroupCardProps {
  group: SettingsGroup;
  onEdit: () => void;
  onSettings: () => void;
  onDelete: () => void;
  onToggle: (enabled: boolean) => void;
  toggling: boolean;
}

function GroupCard({ group, onEdit, onSettings, onDelete, onToggle, toggling }: GroupCardProps) {
  return (
    <article className="card-motion flex flex-col gap-5 rounded-card border border-border bg-card p-5 sm:p-6">
      <header className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <span
            className="flex size-10 shrink-0 items-center justify-center rounded-[14px] border border-border bg-card-alt"
            style={{ color: group.color }}
          >
            <FolderOpen className="size-5" aria-hidden />
          </span>
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="truncate text-lg font-semibold text-foreground">{group.name}</h3>
              <StatusBadge tone={group.enabled ? "success" : "muted"}>
                {group.enabled ? "Включена" : "Выключена"}
              </StatusBadge>
            </div>
            {group.tags.length > 0 ? (
              <div className="flex flex-wrap gap-1">
                {group.tags.map((tag) => (
                  <Badge key={tag} variant="secondary" className="font-normal">
                    {tag}
                  </Badge>
                ))}
              </div>
            ) : (
              <p className="text-[13px] text-muted-foreground">без тегов</p>
            )}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <Button
            variant="ghost"
            size="icon"
            onClick={onSettings}
            aria-label={`Настройки группы ${group.name}`}
          >
            <Settings2 className="size-4" />
          </Button>
          <Switch
            checked={group.enabled}
            onCheckedChange={onToggle}
            disabled={toggling}
            aria-label={`Включить группу ${group.name}`}
          />
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="ghost" size="icon" aria-label={`Действия для ${group.name}`}>
                <Ellipsis className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={onEdit}>
                <Pencil className="size-4" />
                Изменить
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem destructive onClick={onDelete}>
                <Trash2 className="size-4" />
                Удалить
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>

      <div className="space-y-4">
        <div className="space-y-2">
          <p className="text-[12.5px] font-medium uppercase tracking-wide text-muted-foreground">Маршрут</p>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Badge variant="outline" className="gap-1 font-normal">
              <ServerIcon className="size-3.5" />
              {entryLabel(group)}
            </Badge>
            <ArrowRight className="size-4 text-muted-foreground" aria-hidden />
            {group.exits.length === 0 ? (
              <Badge variant="destructive" className="gap-1">
                <CircleAlert className="size-3.5" />
                выходы не выбраны
              </Badge>
            ) : null}
          </div>
          <div className="rounded-[14px] border border-border bg-card-alt/60 p-3">
            {group.exits.length === 0 ? (
              <p className="text-xs text-destructive">
                Пока выходы не выбраны, трафик клиентов этой группы блокируется (fail-closed).
              </p>
            ) : (
              <ol className="space-y-1.5">
                {group.exits.map((exit, index) => (
                  <li key={exit.id} className="flex items-center gap-2 text-sm">
                    <span className="flex size-6 shrink-0 items-center justify-center rounded-full border border-border bg-card text-[12px] font-semibold tabular-nums text-muted-foreground">
                      {index + 1}
                    </span>
                    <span className="min-w-0 flex-1 truncate">
                      {group.servers.find((server) => server.id === exit.server_id)?.name ??
                        exitLabel(exit)}
                      <span className="ml-1.5 text-[13px] text-muted-foreground">{exit.label}</span>
                    </span>
                    {index > 0 ? (
                      <span className="shrink-0 text-[12.5px] text-muted-foreground">резерв</span>
                    ) : null}
                    <ExitHealthBadge health={exit.health} />
                  </li>
                ))}
              </ol>
            )}
          </div>
        </div>

        {group.description ? (
          <p className="text-sm text-muted-foreground">{group.description}</p>
        ) : null}

        <div className="space-y-2">
          <p className="flex items-center gap-1.5 text-[12.5px] font-medium uppercase tracking-wide text-muted-foreground">
            <Users className="size-3.5" /> Клиенты ({group.clients.length})
          </p>
          {group.clients.length === 0 ? (
            <p className="text-sm text-muted-foreground">Клиенты не назначены.</p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {group.clients.map((client) => (
                <Badge key={client.id} variant={client.enabled ? "success" : "muted"}>
                  {client.name}
                </Badge>
              ))}
            </div>
          )}
        </div>

        <div className="space-y-2">
          <p className="flex items-center gap-1.5 text-[12.5px] font-medium uppercase tracking-wide text-muted-foreground">
            <Waypoints className="size-3.5" /> Серверы ({group.servers.length})
          </p>
          {group.servers.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              Серверы не привязаны — добавьте их на странице «Серверы».
            </p>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {group.servers.map((server) => (
                <Badge key={server.id} variant="outline" className="font-normal">
                  {server.name}
                  <span className="text-[12px] text-muted-foreground">{server.roles}</span>
                </Badge>
              ))}
            </div>
          )}
        </div>
      </div>
    </article>
  );
}

/* ---------- Страница ---------- */

export function GroupsPage() {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const groups = useQuery(groupsQuery);
  const exits = useQuery(exitsQuery);
  const servers = useQuery(serversQuery);
  const clients = useQuery(clientsQuery);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<GroupFilter>("all");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<SettingsGroup | null>(null);
  const [settingsGroup, setSettingsGroup] = useState<SettingsGroup | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<SettingsGroup | null>(null);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.groups });
    void queryClient.invalidateQueries({ queryKey: queryKeys.clients });
    void queryClient.invalidateQueries({ queryKey: queryKeys.routingProfile });
    void queryClient.invalidateQueries({ queryKey: queryKeys.exits });
  };

  const remove = useMutation({
    mutationFn: (id: number) => api.groups.remove(id),
    onSuccess: () => {
      success("Группа удалена, клиенты переведены в «Без группы»");
      setDeleteTarget(null);
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось удалить группу", errorMessage(mutationError)),
  });

  const toggle = useMutation({
    mutationFn: ({ group, enabled }: { group: SettingsGroup; enabled: boolean }) =>
      api.groups.update(group.id, { enabled }),
    onSuccess: (_data, variables) => {
      success(variables.enabled ? "Группа включена" : "Группа выключена");
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось изменить группу", errorMessage(mutationError)),
  });

  const allGroups = groups.data ?? [];
  const ungrouped = (clients.data ?? []).filter((client) => !client.group_id);

  const filteredGroups = useMemo(() => {
    const term = query.trim().toLowerCase();
    return allGroups.filter((group) => {
      if (filter === "enabled" && !group.enabled) return false;
      if (filter === "disabled" && group.enabled) return false;
      if (filter === "no-exits" && group.exits.length > 0) return false;
      if (filter === "no-clients" && group.clients.length > 0) return false;
      if (!term) return true;
      const haystack = [
        group.name,
        group.description ?? "",
        ...group.tags,
        ...group.clients.map((client) => client.name),
        ...group.exits.map((exit) => exit.label),
        ...group.servers.map((server) => server.name),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(term);
    });
  }, [allGroups, query, filter]);

  const filtersActive = query.trim() !== "" || filter !== "all";

  const resetFilters = () => {
    setQuery("");
    setFilter("all");
  };

  const showByFilter = (value: GroupFilter) => {
    setQuery("");
    setFilter(value);
  };

  const withoutExits = allGroups.filter((group) => group.exits.length === 0);
  const disabledGroups = allGroups.filter((group) => !group.enabled);

  const withoutExitsItems: ReminderItem[] = withoutExits.map((group) => ({
    id: group.id,
    title: group.name,
    meta: `${group.clients.length} клиентов · трафик блокируется`,
    tone: "destructive",
  }));
  const disabledItems: ReminderItem[] = disabledGroups.map((group) => ({
    id: group.id,
    title: group.name,
    meta: `${group.clients.length} клиентов`,
    tone: "muted",
  }));
  const ungroupedItems: ReminderItem[] = ungrouped.map((client) => ({
    id: client.id,
    title: client.name,
    meta: client.email_tag,
    tone: "warning",
  }));

  const header = (
    <PageHeader
      title="Группы настроек"
      description="Папки клиентов: entry → цепочка выходов, теги и состав. Клиенты группы ходят через её выходы, а не через global default."
      count={filteredGroups.length}
      actions={
        <Button
          onClick={() => {
            setEditing(null);
            setDialogOpen(true);
          }}
        >
          <Plus />
          Новая группа
        </Button>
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
            placeholder="Поиск по названию, тегам или клиентам"
            aria-label="Поиск групп"
            className="pl-9"
          />
        </div>
      }
      filter={
        <Select value={filter} onValueChange={(value) => setFilter(value as GroupFilter)}>
          <SelectTrigger className="w-full sm:w-48" aria-label="Фильтр групп">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {GROUP_FILTERS.map((option) => (
              <SelectItem key={option.value} value={option.value}>
                {option.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      }
    />
  );

  const aside = (
    <>
      <ReminderCard
        title="Группы без выходов"
        count={withoutExits.length}
        icon={CircleAlert}
        tone="destructive"
        items={withoutExitsItems}
        loading={groups.isLoading}
        emptyText="У всех групп выбраны выходы"
        action={
          <button
            type="button"
            className="text-[13px] font-medium text-primary hover:underline"
            onClick={() => showByFilter("no-exits")}
          >
            Показать в списке
          </button>
        }
      />
      <ReminderCard
        title="Выключенные группы"
        count={disabledGroups.length}
        icon={Folder}
        tone="muted"
        items={disabledItems}
        loading={groups.isLoading}
        emptyText="Все группы включены"
        action={
          <button
            type="button"
            className="text-[13px] font-medium text-primary hover:underline"
            onClick={() => showByFilter("disabled")}
          >
            Показать в списке
          </button>
        }
      />
      <ReminderCard
        title="Клиенты без группы"
        count={ungrouped.length}
        icon={Users}
        tone="warning"
        items={ungroupedItems}
        loading={clients.isLoading}
        emptyText="Все клиенты распределены по группам"
        action={
          <Link
            to="/clients"
            className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
          >
            Открыть клиентов
            <ArrowRight className="size-4" />
          </Link>
        }
      />
    </>
  );

  return (
    <ListPage header={header} aside={aside}>
      <Alert variant="info">
        <Tags aria-hidden />
        <AlertTitle>Как это работает</AlertTitle>
        <AlertDescription>
          Группа задаёт маршрут по умолчанию для своих клиентов: сначала правило сайта (если домен
          совпал), затем RU-direct, затем выходы группы. Глобальный выход по умолчанию для этих
          клиентов не используется; если все выходы группы недоступны — block (fail-closed).
        </AlertDescription>
      </Alert>

      <QueryState
        isLoading={groups.isLoading}
        isError={groups.isError}
        error={groups.error}
        onRetry={() => void groups.refetch()}
        rows={4}
      >
        {allGroups.length === 0 ? (
          <EmptyState
            icon={Folder}
            title="Групп пока нет"
            description="Создайте папку клиента — например «Клиент Дмитрий» — и выберите цепочку NL → US. Клиенты из папки будут ходить через её выходы."
            action={
              <Button onClick={() => setDialogOpen(true)}>
                <FolderPlus />
                Создать первую группу
              </Button>
            }
          />
        ) : filteredGroups.length === 0 && filtersActive ? (
          <EmptyState
            icon={Search}
            title="Ничего не найдено"
            description="Измените запрос или сбросьте фильтр — группы остались на месте."
            action={
              <Button variant="outline" onClick={resetFilters}>
                Сбросить фильтр
              </Button>
            }
          />
        ) : (
          <div className="grid gap-5 md:grid-cols-2">
            {filteredGroups.map((group) => (
              <GroupCard
                key={group.id}
                group={group}
                onEdit={() => {
                  setEditing(group);
                  setDialogOpen(true);
                }}
                onSettings={() => setSettingsGroup(group)}
                onDelete={() => setDeleteTarget(group)}
                onToggle={(enabled) => toggle.mutate({ group, enabled })}
                toggling={toggle.isPending}
              />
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

      <GroupDialog
        open={dialogOpen}
        onOpenChange={(open) => {
          setDialogOpen(open);
          if (!open) setEditing(null);
        }}
        group={editing}
        exits={exits.data ?? []}
        servers={servers.data ?? []}
        clients={clients.data ?? []}
        onSaved={invalidate}
      />

      <AlertDialog open={deleteTarget !== null} onOpenChange={(open) => !open && setDeleteTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Удалить группу «{deleteTarget?.name}»?</AlertDialogTitle>
            <AlertDialogDescription>
              Папка исчезнет, клиенты останутся и перейдут в «Без группы» — они начнут использовать
              глобальный выход по умолчанию. Действие необратимо.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Отмена</AlertDialogCancel>
            <AlertDialogAction
              destructive
              disabled={remove.isPending}
              onClick={() => {
                if (deleteTarget) remove.mutate(deleteTarget.id);
              }}
            >
              Удалить группу
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </ListPage>
  );
}
