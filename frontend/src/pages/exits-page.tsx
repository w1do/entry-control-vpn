import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CircleAlert,
  Ellipsis,
  FolderOpen,
  HeartPulse,
  Loader2,
  Pencil,
  Plus,
  Search,
  Trash2,
  TriangleAlert,
  Waypoints,
} from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { JobDialog } from "@/components/common/job-dialog";
import { QueryState } from "@/components/common/query-state";
import { ListPage } from "@/components/domain/list-page";
import { ListRow } from "@/components/domain/list-row";
import { ReminderCard, type ReminderItem } from "@/components/domain/reminder-card";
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
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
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
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { ExitHealthBadge } from "@/components/ui/status-badge";
import { api } from "@/lib/api";
import { errorCode, errorMessage } from "@/lib/api-error";
import type { Exit, ExitCreateRequest, ExitProtocol, SettingsGroup } from "@/lib/api-types";
import { exitsQuery, groupsQuery, queryKeys, serversQuery, sitesQuery } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import {
  bytesToGbString,
  cn,
  exitProtocolLabel,
  formatBytes,
  formatPercent,
  formatRelative,
  humanFileSizeInputToBytes,
  percent,
  regionLabel,
} from "@/lib/utils";

const REGIONS = ["US", "SG", "NL", "DE", "FI", "TR", "KZ", "JP", "GB", "FR", "AE", "SE", "CH", "CA", "PL", "OTHER"];

type HealthFilter = "all" | "up" | "down" | "unknown" | "disabled";

const HEALTH_FILTERS: { value: HealthFilter; label: string }[] = [
  { value: "all", label: "Все выходы" },
  { value: "up", label: "Доступны" },
  { value: "down", label: "Недоступны" },
  { value: "unknown", label: "Не проверены" },
  { value: "disabled", label: "Отключены" },
];

interface ExitFormState {
  kind: "node" | "external";
  serverId: string;
  label: string;
  region: string;
  endpointHost: string;
  endpointPort: string;
  protocol: ExitProtocol;
  username: string;
  password: string;
  expectedExitIp: string;
  budgetGb: string;
  enabled: boolean;
}

const EMPTY_FORM: ExitFormState = {
  kind: "node",
  serverId: "",
  label: "",
  region: "US",
  endpointHost: "",
  endpointPort: "8080",
  protocol: "http",
  username: "",
  password: "",
  expectedExitIp: "",
  budgetGb: "",
  enabled: true,
};

function slugify(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 24);
}

function exitToForm(exit: Exit): ExitFormState {
  return {
    kind: exit.kind,
    serverId: exit.server_id ? String(exit.server_id) : "",
    label: exit.label,
    region: exit.region,
    endpointHost: exit.endpoint_host,
    endpointPort: String(exit.endpoint_port),
    protocol: exit.protocol,
    username: exit.username ?? "",
    password: "",
    expectedExitIp: exit.expected_exit_ip ?? "",
    budgetGb: exit.bandwidth_budget_bytes ? bytesToGbString(exit.bandwidth_budget_bytes) : "",
    enabled: exit.enabled,
  };
}

interface ExitDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  exit?: Exit | null;
  onSaved: () => void;
}

function ExitDialog({ open, onOpenChange, exit, onSaved }: ExitDialogProps) {
  const { success, error: toastError } = useToast();
  const servers = useQuery({ ...serversQuery, enabled: open });
  const [form, setForm] = useState<ExitFormState>(EMPTY_FORM);
  const [errors, setErrors] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!open) return;
    setErrors({});
    setForm(exit ? exitToForm(exit) : EMPTY_FORM);
  }, [open, exit]);

  const nodeServers = useMemo(
    () =>
      (servers.data ?? []).filter(
        (server) => server.roles === "exit" || server.roles === "both",
      ),
    [servers.data],
  );

  function update(patch: Partial<ExitFormState>) {
    setForm((current) => ({ ...current, ...patch }));
  }

  const save = useMutation({
    mutationFn: () => {
      const budget = form.budgetGb.trim() ? humanFileSizeInputToBytes(form.budgetGb) : null;
      if (exit) {
        return api.exits.update(exit.id, {
          enabled: form.enabled,
          region: form.region,
          expected_exit_ip: form.expectedExitIp.trim() || undefined,
          bandwidth_budget_bytes: budget,
          ...(form.kind === "external"
            ? {
                label: form.label.trim(),
                endpoint_host: form.endpointHost.trim(),
                endpoint_port: Number(form.endpointPort),
                protocol: form.protocol,
                username: form.username.trim() || undefined,
                password: form.password || undefined,
              }
            : {}),
        });
      }
      const payload: ExitCreateRequest = {
        kind: form.kind,
        label: form.label.trim(),
        region: form.region,
        enabled: form.enabled,
        bandwidth_budget_bytes: budget,
        ...(form.kind === "node"
          ? { server_id: Number(form.serverId), protocol: "vless_reality" as ExitProtocol }
          : {
              endpoint_host: form.endpointHost.trim(),
              endpoint_port: Number(form.endpointPort),
              protocol: form.protocol,
              username: form.username.trim() || undefined,
              password: form.password || undefined,
              expected_exit_ip: form.expectedExitIp.trim() || undefined,
            }),
      };
      return api.exits.create(payload);
    },
    onSuccess: () => {
      success(exit ? "Выход обновлён" : "Выход добавлен");
      onSaved();
      onOpenChange(false);
    },
    onError: (mutationError) => toastError("Не удалось сохранить выход", errorMessage(mutationError)),
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const nextErrors: Record<string, string> = {};
    if (!exit || form.kind === "external") {
      if (!form.label.trim()) nextErrors.label = "Укажите метку (используется в тегах Xray)";
      else if (!/^[a-z0-9-]{1,24}$/.test(form.label.trim())) {
        nextErrors.label = "Метка: латиница в нижнем регистре, цифры и дефис, до 24 символов";
      }
      if (form.kind === "node" && !form.serverId) nextErrors.serverId = "Выберите сервер с ролью exit";
      if (form.kind === "external") {
        if (!form.endpointHost.trim()) nextErrors.endpointHost = "Укажите host прокси";
        const port = Number(form.endpointPort);
        if (!Number.isInteger(port) || port < 1 || port > 65535) nextErrors.endpointPort = "Порт 1–65535";
      }
    }
    if (form.region === "RU") nextErrors.region = "Российский регион запрещён для выхода (fail-closed)";
    setErrors(nextErrors);
    if (Object.keys(nextErrors).length > 0) return;
    save.mutate();
  }

  const isNode = form.kind === "node";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
              <Waypoints className="size-4.5" aria-hidden />
            </span>
            {exit ? `Выход «${exit.label}»` : "Новый выход"}
          </DialogTitle>
          <DialogDescription>
            Exit-узел или внешний резидентский прокси. Сайты с allowlist будут ходить только через
            выбранные выходы; при их недоступности — block.
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          {!exit ? (
            <div className="grid grid-cols-2 gap-2">
              {(
                [
                  { value: "node", label: "Exit-узел", hint: "VLESS+REALITY interconnect" },
                  { value: "external", label: "Внешний прокси", hint: "HTTP CONNECT / SOCKS5" },
                ] as const
              ).map((option) => (
                <button
                  key={option.value}
                  type="button"
                  onClick={() => update({ kind: option.value })}
                  className={cn(
                    "rounded-[14px] border p-4 text-left transition-colors",
                    form.kind === option.value
                      ? "border-primary bg-primary/10 ring-1 ring-primary"
                      : "border-border bg-card-alt/60 hover:bg-accent",
                  )}
                >
                  <p className="text-sm font-medium">{option.label}</p>
                  <p className="text-xs text-muted-foreground">{option.hint}</p>
                </button>
              ))}
            </div>
          ) : null}

          {exit ? (
            <Alert variant="info">
              <AlertDescription>
                Регион, ожидаемый exit-IP, бюджет трафика и включённость можно менять всегда. Для
                внешних прокси также доступны метка, endpoint, протокол и логин/пароль; у node-выходов
                эти поля неизменяемы (PATCH их игнорирует).
              </AlertDescription>
            </Alert>
          ) : null}

          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="Метка" htmlFor="exit-label" error={errors.label} required hint="slug: a-z0-9-, до 24 символов">
              <Input
                id="exit-label"
                value={form.label}
                disabled={exit?.kind === "node"}
                onChange={(event) => update({ label: slugify(event.target.value) })}
                placeholder="res-us-1"
              />
            </FormField>
            <FormField label="Регион" error={errors.region} required>
              <Select value={form.region} onValueChange={(value) => update({ region: value })}>
                <SelectTrigger aria-label="Регион выхода">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {REGIONS.map((region) => (
                    <SelectItem key={region} value={region}>
                      {regionLabel(region)}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </FormField>
          </div>

          {isNode ? (
            <FormField label="Сервер с ролью exit" error={errors.serverId} required>
              <Select
                value={form.serverId}
                onValueChange={(value) => {
                  const server = nodeServers.find((candidate) => String(candidate.id) === value);
                  update({
                    serverId: value,
                    label: form.label || slugify(server?.name ?? ""),
                    region: server?.region ?? form.region,
                  });
                }}
              >
                <SelectTrigger aria-label="Сервер выхода">
                  <SelectValue placeholder="Выберите сервер" />
                </SelectTrigger>
                <SelectContent>
                  {nodeServers.length === 0 ? (
                    <div className="px-2 py-3 text-sm text-muted-foreground">
                      Нет серверов с ролью exit — добавьте сервер на вкладке «Серверы».
                    </div>
                  ) : (
                    nodeServers.map((server) => (
                      <SelectItem key={server.id} value={String(server.id)}>
                        {server.name} · {regionLabel(server.region)}
                      </SelectItem>
                    ))
                  )}
                </SelectContent>
              </Select>
            </FormField>
          ) : (
            <>
              <div className="grid gap-4 sm:grid-cols-3">
                <FormField label="Host" htmlFor="exit-host" error={errors.endpointHost} required className="sm:col-span-2">
                  <Input
                    id="exit-host"
                    value={form.endpointHost}
                    disabled={exit?.kind === "node"}
                    placeholder="proxy.provider.net"
                    onChange={(event) => update({ endpointHost: event.target.value, label: form.label || slugify(event.target.value) })}
                  />
                </FormField>
                <FormField label="Порт" htmlFor="exit-port" error={errors.endpointPort} required>
                  <Input
                    id="exit-port"
                    inputMode="numeric"
                    value={form.endpointPort}
                    disabled={exit?.kind === "node"}
                    onChange={(event) => update({ endpointPort: event.target.value })}
                  />
                </FormField>
              </div>
              <div className="grid gap-4 sm:grid-cols-3">
                <FormField label="Протокол">
                  <Select
                    value={form.protocol}
                    disabled={exit?.kind === "node"}
                    onValueChange={(value) => update({ protocol: value as ExitProtocol })}
                  >
                    <SelectTrigger aria-label="Протокол прокси">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="http">HTTP CONNECT</SelectItem>
                      <SelectItem value="socks5">SOCKS5</SelectItem>
                    </SelectContent>
                  </Select>
                </FormField>
                <FormField label="Логин" htmlFor="exit-user">
                  <Input
                    id="exit-user"
                    value={form.username}
                    autoComplete="off"
                    onChange={(event) => update({ username: event.target.value })}
                  />
                </FormField>
                <FormField label="Пароль" htmlFor="exit-password" hint={exit ? "Пусто — не менять" : undefined}>
                  <Input
                    id="exit-password"
                    type="password"
                    autoComplete="new-password"
                    value={form.password}
                    onChange={(event) => update({ password: event.target.value })}
                  />
                </FormField>
              </div>
              <FormField
                label="Ожидаемый exit-IP"
                htmlFor="exit-ip"
                hint="Health-check сравнит фактический IP; при несовпадении выход станет down"
              >
                <Input
                  id="exit-ip"
                  value={form.expectedExitIp}
                  placeholder="198.51.100.7"
                  onChange={(event) => update({ expectedExitIp: event.target.value })}
                />
              </FormField>
            </>
          )}

          <FormField
            label="Бюджет трафика, ГБ"
            htmlFor="exit-budget"
            hint="Опционально: при приближении к лимиту появится инцидент, при исчерпании выход отключится"
          >
            <Input
              id="exit-budget"
              inputMode="decimal"
              value={form.budgetGb}
              placeholder="200"
              onChange={(event) => update({ budgetGb: event.target.value })}
            />
          </FormField>

          <div className="flex items-center justify-between gap-3 rounded-[14px] border border-border bg-card-alt p-4">
            <div>
              <p className="text-sm font-medium">Выход включён</p>
              <p className="text-xs text-muted-foreground">Отключённый выход сразу исключается из конфигурации</p>
            </div>
            <Switch checked={form.enabled} onCheckedChange={(checked) => update({ enabled: checked })} aria-label="Включить выход" />
          </div>

          <Alert variant="warning">
            <TriangleAlert aria-hidden />
            <AlertDescription>
              Российский IP недопустим как выход: health-check помечает такой выход down, а сайты с
              ним блокируются (fail-closed).
            </AlertDescription>
          </Alert>

          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Отмена
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? <Loader2 className="animate-spin" /> : null}
              {exit ? "Сохранить" : "Добавить выход"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

interface DeleteExitState {
  exit: Exit;
}

export function ExitsPage() {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const exits = useQuery(exitsQuery);
  const groups = useQuery(groupsQuery);
  const sites = useQuery(sitesQuery);
  const [query, setQuery] = useState("");
  const [healthFilter, setHealthFilter] = useState<HealthFilter>("all");
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editing, setEditing] = useState<Exit | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<DeleteExitState | null>(null);
  const [toggleTarget, setToggleTarget] = useState<Exit | null>(null);
  const [job, setJob] = useState<{ id: number; title: string } | null>(null);

  const allExits = exits.data ?? [];

  const affectedRules = (exitId: number) =>
    (sites.data ?? []).filter((rule) => rule.allowed_exit_ids.includes(exitId));

  const inUseNames = (exit: Exit): string[] =>
    exit.used_by_sites && exit.used_by_sites.length > 0
      ? exit.used_by_sites
      : affectedRules(exit.id).map((rule) => rule.name);

  const groupNames = (exit: Exit): string[] => {
    if (exit.used_by_groups && exit.used_by_groups.length > 0) return exit.used_by_groups;
    return (groups.data ?? [])
      .filter((group) => group.exit_ids.includes(exit.id))
      .map((group) => group.name);
  };

  const isInUse = (exit: Exit): boolean => inUseNames(exit).length > 0 || groupNames(exit).length > 0;

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.exits });
    void queryClient.invalidateQueries({ queryKey: queryKeys.sites });
    void queryClient.invalidateQueries({ queryKey: queryKeys.groups });
  };

  const remove = useMutation({
    mutationFn: (id: number) => api.exits.remove(id),
    onSuccess: () => {
      success("Выход удалён");
      setDeleteTarget(null);
      invalidate();
    },
    onError: (mutationError) => {
      if (errorCode(mutationError) === "exit_in_use") {
        toastError(
          "Выход используется",
          `${errorMessage(mutationError)}. Сначала уберите его из правил сайтов и групп.`,
        );
      } else {
        toastError("Не удалось удалить выход", errorMessage(mutationError));
      }
    },
  });

  const toggle = useMutation({
    mutationFn: ({ exit, enabled }: { exit: Exit; enabled: boolean }) =>
      api.exits.update(exit.id, { enabled }),
    onSuccess: (_data, variables) => {
      success(variables.enabled ? "Выход включён" : "Выход отключён");
      setToggleTarget(null);
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось изменить выход", errorMessage(mutationError)),
  });

  const check = useMutation({
    mutationFn: (exit: Exit) => api.exits.check(exit.id),
    onSuccess: (result, exit) => {
      if (result.job_id) {
        setJob({ id: result.job_id, title: `Проверка выхода «${exit.label}»` });
      } else if (result.health === "up") {
        success(
          `Выход «${exit.label}» доступен`,
          result.last_delay_ms ? `Задержка ${result.last_delay_ms} мс` : undefined,
        );
      } else {
        toastError(`Выход «${exit.label}» недоступен`, "Сайты с этим выходом блокируются (fail-closed)");
      }
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось проверить выход", errorMessage(mutationError)),
  });

  const filteredExits = useMemo(() => {
    const term = query.trim().toLowerCase();
    return allExits.filter((exit) => {
      if (healthFilter === "disabled") {
        if (exit.enabled) return false;
      } else if (healthFilter !== "all" && exit.health !== healthFilter) {
        return false;
      }
      if (!term) return true;
      const haystack = [
        exit.label,
        exit.server_name ?? "",
        exit.region,
        exit.endpoint_host,
        String(exit.endpoint_port),
        exitProtocolLabel(exit.protocol),
        ...(exit.used_by_sites ?? []),
        ...(exit.used_by_groups ?? []),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(term);
    });
  }, [allExits, query, healthFilter]);

  const filtersActive = query.trim() !== "" || healthFilter !== "all";

  const resetFilters = () => {
    setQuery("");
    setHealthFilter("all");
  };

  const showByHealth = (filter: HealthFilter) => {
    setQuery("");
    setHealthFilter(filter);
  };

  const sections = useMemo(() => {
    const filteredById = new Map<number, Exit>();
    for (const exit of filteredExits) filteredById.set(exit.id, exit);
    const groupedIds = new Set<number>();
    const result: Array<{ key: string; group: SettingsGroup | null; items: Exit[] }> = [];
    for (const group of groups.data ?? []) {
      const items = group.exit_ids
        .map((exitId) => filteredById.get(exitId))
        .filter((exit): exit is Exit => Boolean(exit));
      for (const exitId of group.exit_ids) groupedIds.add(exitId);
      if (items.length > 0) result.push({ key: `group-${group.id}`, group, items });
    }
    const ungrouped = filteredExits.filter((exit) => !groupedIds.has(exit.id));
    if (ungrouped.length > 0 || result.length === 0) {
      result.push({ key: "ungrouped", group: null, items: ungrouped });
    }
    return result;
  }, [filteredExits, groups.data]);

  const downExits = allExits.filter((exit) => exit.health === "down");
  const unknownExits = allExits.filter((exit) => exit.health === "unknown");
  const disabledExits = allExits.filter((exit) => !exit.enabled);

  const reminderItems = (list: Exit[], tone: ReminderItem["tone"]): ReminderItem[] =>
    list.map((exit) => ({
      id: exit.id,
      title: exit.label,
      meta: `${regionLabel(exit.region)} · ${exit.endpoint_host}:${exit.endpoint_port}`,
      tone,
    }));

  const renderExitRow = (exit: Exit) => {
    const rules = affectedRules(exit.id);
    const groupsForExit = groupNames(exit);
    const budget = exit.bandwidth_budget_bytes ?? null;
    const used = exit.used_bytes ?? 0;
    const usageLabel = [...inUseNames(exit), ...groupsForExit].join(", ");

    return (
      <ListRow
        key={exit.id}
        leading={
          <Waypoints
            className={cn(
              "size-4.5",
              exit.health === "down"
                ? "text-destructive"
                : exit.health === "unknown"
                  ? "text-muted-foreground"
                  : undefined,
            )}
            aria-hidden
          />
        }
        className={cn(!exit.enabled && "opacity-80")}
        title={
          <>
            {exit.label}
            {!exit.enabled ? (
              <Badge variant="muted" className="ml-2 align-middle font-normal">
                Отключён
              </Badge>
            ) : null}
          </>
        }
        subtitle={`${exit.server_name ? `${exit.server_name} · ` : ""}${regionLabel(exit.region)} · ${exitProtocolLabel(exit.protocol)} · ${exit.endpoint_host}:${exit.endpoint_port}`}
        type={exit.kind === "node" ? "Exit-узел" : "Внешний прокси"}
        period={
          budget ? (
            <div className="space-y-1">
              <div className="flex items-center justify-between gap-2 text-[12.5px]">
                <span>{formatBytes(used)}</span>
                <span>{formatPercent(percent(used, budget))}</span>
              </div>
              <Progress value={percent(used, budget)} />
              <p className="text-[12.5px] text-muted-foreground">бюджет {formatBytes(budget)}</p>
            </div>
          ) : (
            <span>{formatBytes(used)}</span>
          )
        }
        status={
          <div className="flex flex-col items-end gap-1.5">
            <ExitHealthBadge health={exit.health} />
            <span className="text-[12.5px] leading-snug text-muted-foreground">
              {exit.last_check_at ? formatRelative(exit.last_check_at) : "не проверялся"}
              {exit.last_delay_ms ? ` · ${exit.last_delay_ms} мс` : ""}
            </span>
            {usageLabel ? (
              <span className="max-w-56 text-[12.5px] leading-snug text-muted-foreground">
                используется: {usageLabel}
              </span>
            ) : null}
          </div>
        }
        menu={
          <div className="flex items-center gap-2.5">
            <Switch
              checked={exit.enabled}
              onCheckedChange={(checked) => {
                if (!checked && (rules.length > 0 || groupsForExit.length > 0)) setToggleTarget(exit);
                else toggle.mutate({ exit, enabled: checked });
              }}
              disabled={toggle.isPending}
              aria-label={`Включить выход ${exit.label}`}
            />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="ghost" size="icon" className="size-9" aria-label={`Действия для ${exit.label}`}>
                  <Ellipsis className="size-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onClick={() => check.mutate(exit)}>
                  <HeartPulse className="size-4" />
                  Проверить сейчас
                </DropdownMenuItem>
                <DropdownMenuItem
                  onClick={() => {
                    setEditing(exit);
                    setDialogOpen(true);
                  }}
                >
                  <Pencil className="size-4" />
                  Изменить
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem destructive onClick={() => setDeleteTarget({ exit })}>
                  <Trash2 className="size-4" />
                  Удалить
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        }
      />
    );
  };

  const header = (
    <PageHeader
      title="Выходы"
      description="Реестр exit-узлов и внешних прокси. Сайты с allowlist ходят только через разрешённые выходы."
      count={filteredExits.length}
      actions={
        <Button
          onClick={() => {
            setEditing(null);
            setDialogOpen(true);
          }}
        >
          <Plus />
          Добавить выход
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
            placeholder="Поиск по метке, серверу или адресу"
            aria-label="Поиск выходов"
            className="pl-9"
          />
        </div>
      }
      filter={
        <Select value={healthFilter} onValueChange={(value) => setHealthFilter(value as HealthFilter)}>
          <SelectTrigger className="w-full sm:w-48" aria-label="Фильтр по состоянию выхода">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {HEALTH_FILTERS.map((option) => (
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
        title="Недоступные выходы"
        count={downExits.length}
        icon={CircleAlert}
        tone="destructive"
        items={reminderItems(downExits, "destructive")}
        loading={exits.isLoading}
        emptyText="Все выходы отвечают"
        action={
          <button
            type="button"
            className="text-[13px] font-medium text-primary hover:underline"
            onClick={() => showByHealth("down")}
          >
            Показать в списке
          </button>
        }
      />
      <ReminderCard
        title="Не проверялись"
        count={unknownExits.length}
        icon={TriangleAlert}
        tone="warning"
        items={reminderItems(unknownExits, "warning")}
        loading={exits.isLoading}
        emptyText="Каждый выход проверен"
        action={
          <button
            type="button"
            className="text-[13px] font-medium text-primary hover:underline"
            onClick={() => showByHealth("unknown")}
          >
            Показать в списке
          </button>
        }
      />
      <ReminderCard
        title="Отключённые выходы"
        count={disabledExits.length}
        icon={Waypoints}
        tone="muted"
        items={reminderItems(disabledExits, "muted")}
        loading={exits.isLoading}
        emptyText="Все выходы включены"
        action={
          <button
            type="button"
            className="text-[13px] font-medium text-primary hover:underline"
            onClick={() => showByHealth("disabled")}
          >
            Показать в списке
          </button>
        }
      />
    </>
  );

  return (
    <ListPage header={header} aside={aside}>
      <QueryState
        isLoading={exits.isLoading}
        isError={exits.isError}
        error={exits.error}
        onRetry={() => void exits.refetch()}
        rows={4}
      >
        {allExits.length === 0 ? (
          <EmptyState
            icon={Waypoints}
            title="Выходов пока нет"
            description="Добавьте exit-узел (сервер с ролью exit) или внешний резидентский прокси, чтобы выпускать трафик сайтов."
            action={
              <Button onClick={() => setDialogOpen(true)}>
                <Plus />
                Добавить выход
              </Button>
            }
          />
        ) : filteredExits.length === 0 && filtersActive ? (
          <EmptyState
            icon={Search}
            title="Ничего не найдено"
            description="Измените запрос или сбросьте фильтр — выходы остались на месте."
            action={
              <Button variant="outline" onClick={resetFilters}>
                Сбросить фильтр
              </Button>
            }
          />
        ) : (
          <div className="space-y-6">
            {sections.map((section) => (
              <section key={section.key} className="space-y-3.5">
                <header className="flex flex-wrap items-center gap-2.5 px-1">
                  <span className="flex size-10 shrink-0 items-center justify-center rounded-[14px] border border-border bg-card text-muted-foreground">
                    <FolderOpen
                      className="size-5"
                      style={{ color: section.group?.color ?? undefined }}
                      aria-hidden
                    />
                  </span>
                  <h2 className="text-base font-semibold text-foreground">
                    {section.group?.name ?? "Без группы"}
                  </h2>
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
                        {section.group.exits.length > 0 ? (
                          <span>{section.group.exits.map((exit) => exit.label).join(" / ")}</span>
                        ) : null}
                      </span>
                    </>
                  ) : (
                    <span className="text-xs text-muted-foreground">выходы вне папок клиентов</span>
                  )}
                  <Badge variant="muted" className="ml-auto tabular-nums">
                    {section.items.length}
                  </Badge>
                </header>
                <div className="space-y-2.5">{section.items.map(renderExitRow)}</div>
              </section>
            ))}
          </div>
        )}
      </QueryState>

      <ExitDialog
        open={dialogOpen}
        onOpenChange={(open) => {
          setDialogOpen(open);
          if (!open) setEditing(null);
        }}
        exit={editing}
        onSaved={invalidate}
      />

      <AlertDialog open={deleteTarget !== null} onOpenChange={(open) => !open && setDeleteTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Удалить выход «{deleteTarget?.exit.label}»?</AlertDialogTitle>
            <AlertDialogDescription>
              Выход исчезнет из конфигураций entry-узлов. Сайты, у которых он был единственным
              разрешённым, начнут блокироваться (fail-closed).
            </AlertDialogDescription>
            {deleteTarget && isInUse(deleteTarget.exit) ? (
              <Alert variant="warning">
                <CircleAlert aria-hidden />
                <AlertDescription>
                  {inUseNames(deleteTarget.exit).length > 0
                    ? `Используется в правилах: ${inUseNames(deleteTarget.exit).join(", ")}. `
                    : null}
                  {groupNames(deleteTarget.exit).length > 0
                    ? `Входит в группы: ${groupNames(deleteTarget.exit).join(", ")}. `
                    : null}
                  Backend отклонит удаление (exit_in_use) — сначала уберите выход из правил и групп.
                </AlertDescription>
              </Alert>
            ) : null}
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Отмена</AlertDialogCancel>
            <AlertDialogAction
              destructive
              disabled={Boolean(deleteTarget && isInUse(deleteTarget.exit)) || remove.isPending}
              onClick={() => {
                if (deleteTarget) remove.mutate(deleteTarget.exit.id);
              }}
            >
              Удалить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={toggleTarget !== null} onOpenChange={(open) => !open && setToggleTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Отключить выход «{toggleTarget?.label}»?</AlertDialogTitle>
            <AlertDialogDescription>
              <span className="flex gap-2">
                <CircleAlert className="mt-0.5 size-4 shrink-0" />
                <span>
                  {toggleTarget && affectedRules(toggleTarget.id).length > 0 ? (
                    <>
                      Правила, где он разрешён:{" "}
                      {affectedRules(toggleTarget.id)
                        .map((rule) => `«${rule.name}»`)
                        .join(", ")}
                      .{" "}
                    </>
                  ) : null}
                  {toggleTarget && groupNames(toggleTarget).length > 0
                    ? `Группы, в цепочку которых он входит: ${groupNames(toggleTarget)
                        .map((name) => `«${name}»`)
                        .join(", ")}. `
                    : null}
                  Если других доступных выходов не останется, трафик этих сайтов и клиентов групп
                  будет блокироваться — это ожидаемое поведение fail-closed.
                </span>
              </span>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Отмена</AlertDialogCancel>
            <AlertDialogAction
              destructive
              onClick={() => {
                if (toggleTarget) toggle.mutate({ exit: toggleTarget, enabled: false });
              }}
            >
              Отключить
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <JobDialog
        open={job !== null}
        onOpenChange={(open) => !open && setJob(null)}
        jobId={job?.id ?? null}
        title={job?.title ?? "Проверка выхода"}
        onDone={() => {
          invalidate();
          success("Проверка завершена");
        }}
      />
    </ListPage>
  );
}
