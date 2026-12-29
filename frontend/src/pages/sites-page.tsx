import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearch } from "@tanstack/react-router";
import {
  ArrowDown,
  ArrowRight,
  ArrowUp,
  Check,
  ChevronRight,
  CircleAlert,
  Clock,
  Cog,
  Ellipsis,
  Globe2,
  Loader2,
  Lock,
  Plus,
  PowerOff,
  RefreshCw,
  Search,
  Server,
  ShieldAlert,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { JobDialog } from "@/components/common/job-dialog";
import { QueryState } from "@/components/common/query-state";
import { EmptyState } from "@/components/domain/empty-state";
import { ListPage } from "@/components/domain/list-page";
import { PageHeader } from "@/components/domain/page-header";
import { ReminderCard, type ReminderItem, type ReminderTone } from "@/components/domain/reminder-card";
import { StatusBadge, type StatusTone } from "@/components/domain/status-badge";
import { AllowlistPicker } from "@/components/sites/allowlist-picker";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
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
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { RouteCheckResult, SiteMatchType, SitePreset, SiteRule } from "@/lib/api-types";
import {
  clientsQuery,
  computeRoutingStatus,
  exitsQuery,
  presetsQuery,
  queryKeys,
  routingProfileQuery,
  routingRevisionsQuery,
  serversQuery,
  sitesQuery,
} from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { cn, formatDateTime, matchTypeLabel, regionLabel } from "@/lib/utils";

const ROUTE_KIND_LABELS: Record<string, { label: string; tone: StatusTone }> = {
  ru_direct: { label: "RU → direct", tone: "success" },
  site_rule: { label: "Правило сайта", tone: "primary" },
  group: { label: "Группа клиента", tone: "primary" },
  default: { label: "Выход по умолчанию", tone: "warning" },
  block: { label: "Блокировка", tone: "destructive" },
};

type RuleFilter = "all" | "enabled" | "disabled" | "issues";

const RULE_FILTER_LABELS: Record<RuleFilter, string> = {
  all: "Все правила",
  enabled: "Включённые",
  disabled: "Выключенные",
  issues: "Без доступных выходов",
};

interface AddSiteDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  presets: SitePreset[];
  exits: Parameters<typeof AllowlistPicker>[0]["exits"];
  onSaved: () => void;
}

type AddMode = { type: "preset"; preset: SitePreset } | { type: "custom" } | null;

function presetDomains(preset: SitePreset): string[] {
  return preset.domains ?? preset.values ?? [];
}

function AddSiteDialog({ open, onOpenChange, presets, exits, onSaved }: AddSiteDialogProps) {
  const { success } = useToast();
  const [mode, setMode] = useState<AddMode>(null);
  const [name, setName] = useState("");
  const [matchType, setMatchType] = useState<SiteMatchType>("domain");
  const [valuesText, setValuesText] = useState("");
  const [allowed, setAllowed] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      setMode(null);
      setName("");
      setMatchType("domain");
      setValuesText("");
      setAllowed([]);
      setError(null);
    }
  }, [open]);

  const values = useMemo(
    () =>
      valuesText
        .split(/[\n,;]+/)
        .map((value) => value.trim())
        .filter(Boolean),
    [valuesText],
  );

  const save = useMutation({
    mutationFn: () => {
      const preset = mode?.type === "preset" ? mode.preset : null;
      return api.sites.create({
        name: name.trim(),
        match_type: matchType,
        values: preset ? presetDomains(preset) : values,
        allowed_exit_ids: allowed,
        preset_key: preset?.key ?? null,
        enabled: true,
      });
    },
    onSuccess: () => {
      success("Правило добавлено");
      onSaved();
      onOpenChange(false);
    },
    onError: (mutationError) => {
      setError(errorMessage(mutationError));
    },
  });

  function pickPreset(preset: SitePreset) {
    setMode({ type: "preset", preset });
    setName(preset.label ?? preset.name ?? preset.key);
    setMatchType(preset.match_type ?? "domain");
    setValuesText(presetDomains(preset).join("\n"));
    setAllowed([]);
    setError(null);
  }

  function pickCustom() {
    setMode({ type: "custom" });
    setName("");
    setMatchType("domain");
    setValuesText("");
    setAllowed([]);
    setError(null);
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!mode) return;
    if (!name.trim()) {
      setError("Укажите название правила");
      return;
    }
    if (values.length === 0) {
      setError("Добавьте хотя бы один домен");
      return;
    }
    if (allowed.length === 0) {
      setError("Выберите хотя бы один разрешённый выход — иначе правило заблокирует трафик");
      return;
    }
    save.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>{mode ? "Настроить правило" : "Добавить сайт"}</DialogTitle>
          <DialogDescription>
            {mode
              ? "Выберите разрешённые выходы в порядке приоритета. Трафик не уйдёт дальше allowlist."
              : "Выберите пресет сервиса или задайте свои домены. Домены будут проксироваться только через выбранные выходы."}
          </DialogDescription>
        </DialogHeader>

        {!mode ? (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2">
              {presets.map((preset) => {
                const domains = presetDomains(preset);
                return (
                  <button
                    key={preset.key}
                    type="button"
                    onClick={() => pickPreset(preset)}
                    className="flex items-center justify-between gap-3 rounded-card border border-border bg-card-alt p-4 text-left transition-colors hover:border-primary/60 hover:bg-accent"
                  >
                    <div className="min-w-0 space-y-1">
                      <p className="text-sm font-semibold text-foreground">
                        {preset.label ?? preset.name ?? preset.key}
                      </p>
                      <p className="truncate text-xs text-muted-foreground">
                        {preset.description ?? domains.slice(0, 3).join(", ")}
                      </p>
                      {preset.description && domains.length > 0 ? (
                        <p className="truncate text-xs text-muted-foreground">
                          {domains.slice(0, 3).join(", ")}
                          {domains.length > 3 ? ` и ещё ${domains.length - 3}` : ""}
                        </p>
                      ) : null}
                    </div>
                    <ChevronRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                  </button>
                );
              })}
              <button
                type="button"
                onClick={pickCustom}
                className="flex items-center justify-between gap-3 rounded-card border border-dashed border-border bg-card-alt p-4 text-left transition-colors hover:border-primary/60 hover:bg-accent"
              >
                <div className="min-w-0 space-y-1">
                  <p className="text-sm font-semibold text-foreground">Свои домены</p>
                  <p className="text-xs text-muted-foreground">domain / wildcard / regexp / geosite</p>
                </div>
                <Plus className="size-4 shrink-0 text-muted-foreground" aria-hidden />
              </button>
            </div>
            <div className="flex justify-end">
              <Button variant="outline" onClick={() => onOpenChange(false)}>
                Отмена
              </Button>
            </div>
          </div>
        ) : (
          <form className="space-y-4" onSubmit={handleSubmit} noValidate>
            <div className="grid gap-4 sm:grid-cols-2">
              <FormField label="Название" htmlFor="site-name" required>
                <Input
                  id="site-name"
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                  placeholder="Anthropic"
                />
              </FormField>
              <FormField label="Тип совпадения">
                <Select value={matchType} onValueChange={(value) => setMatchType(value as SiteMatchType)}>
                  <SelectTrigger aria-label="Тип совпадения">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="domain">domain</SelectItem>
                    <SelectItem value="wildcard">wildcard</SelectItem>
                    <SelectItem value="regexp">regexp</SelectItem>
                    <SelectItem value="geosite">geosite</SelectItem>
                  </SelectContent>
                </Select>
              </FormField>
            </div>

            <FormField
              label="Домены"
              htmlFor="site-values"
              hint="По одному в строке или через запятую. Для wildcard используйте *.example.com"
            >
              <Textarea
                id="site-values"
                rows={4}
                className="font-mono text-xs"
                value={valuesText}
                onChange={(event) => setValuesText(event.target.value)}
              />
            </FormField>

            <AllowlistPicker exits={exits} value={allowed} onChange={setAllowed} />

            {error ? (
              <Alert variant="destructive">
                <CircleAlert aria-hidden />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            ) : null}

            <DialogFooter>
              <Button type="button" variant="outline" onClick={() => setMode(null)}>
                Назад
              </Button>
              <Button type="submit" disabled={save.isPending}>
                {save.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
                Добавить правило
              </Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

interface AllowlistDialogProps {
  rule: SiteRule | null;
  onOpenChange: (open: boolean) => void;
  exits: Parameters<typeof AllowlistPicker>[0]["exits"];
  onSaved: () => void;
}

function AllowlistDialog({ rule, onOpenChange, exits, onSaved }: AllowlistDialogProps) {
  const { success } = useToast();
  const [allowed, setAllowed] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (rule) {
      setAllowed(rule.allowed_exit_ids);
      setError(null);
    }
  }, [rule]);

  const save = useMutation({
    mutationFn: () => {
      if (!rule) throw new Error("Правило не выбрано");
      return api.sites.update(rule.id, { allowed_exit_ids: allowed });
    },
    onSuccess: () => {
      success("Allowlist обновлён");
      onSaved();
      onOpenChange(false);
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  return (
    <Dialog open={rule !== null} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Cog className="size-5 text-muted-foreground" aria-hidden />
            Разрешённые выходы: {rule?.name}
          </DialogTitle>
          <DialogDescription>
            Порядок важен: при недоступности первого выхода используется следующий из списка.
          </DialogDescription>
        </DialogHeader>

        <div className="flex flex-wrap gap-1.5">
          {(rule?.values ?? []).map((value) => (
            <Badge key={value} variant="muted" className="font-mono font-normal">
              {value}
            </Badge>
          ))}
        </div>

        <AllowlistPicker exits={exits} value={allowed} onChange={setAllowed} />

        {error ? (
          <Alert variant="destructive">
            <CircleAlert aria-hidden />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Отмена
          </Button>
          <Button onClick={() => save.mutate()} disabled={save.isPending || allowed.length === 0}>
            {save.isPending ? <Loader2 className="animate-spin" /> : null}
            Сохранить allowlist
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

interface RuleRowProps {
  rule: SiteRule;
  exitLabels: string[];
  hasHealthy: boolean;
  appliedInfo: { label: string; tone: StatusTone };
  onToggle: (enabled: boolean) => void;
  onOpenAllowlist: () => void;
  onDelete: () => void;
}

function RuleRow({
  rule,
  exitLabels,
  hasHealthy,
  appliedInfo,
  onToggle,
  onOpenAllowlist,
  onDelete,
}: RuleRowProps) {
  const AppliedIcon =
    appliedInfo.tone === "success"
      ? Check
      : appliedInfo.tone === "warning"
        ? Clock
        : appliedInfo.tone === "destructive"
          ? CircleAlert
          : PowerOff;
  const HealthIcon = !rule.enabled ? PowerOff : hasHealthy ? Check : CircleAlert;
  const healthLabel = !rule.enabled
    ? "Выключено"
    : hasHealthy
      ? "Выходы доступны"
      : "Блокирует трафик";
  const healthTone: StatusTone = !rule.enabled
    ? "muted"
    : hasHealthy
      ? "success"
      : "destructive";

  return (
    <div className="row-motion grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-3.5 gap-y-3.5 rounded-card border border-border bg-card-alt/60 p-4 transition-colors hover:border-primary/25 hover:bg-card-alt sm:gap-x-4 sm:p-5 xl:flex xl:items-center xl:gap-x-5 xl:gap-y-0">
      <span className="flex size-10 shrink-0 items-center justify-center rounded-[14px] border border-border bg-card text-muted-foreground">
        <Globe2 className="size-5" aria-hidden />
      </span>
      <div className="min-w-0 xl:flex-1">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
          <h3 className="min-w-0 break-words text-[15px] font-semibold leading-snug text-foreground">
            {rule.name}
          </h3>
          <Badge variant={rule.group_name ? "secondary" : "outline"} className="shrink-0">
            {rule.group_name ? `Группа: ${rule.group_name}` : "Глобально"}
          </Badge>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <span className="text-[13px] leading-snug text-muted-foreground">
            {matchTypeLabel(rule.match_type)}
            {rule.preset_key ? ` · пресет ${rule.preset_key}` : ""}
          </span>
          {rule.values.length === 0 ? (
            <span className="text-[13px] leading-snug text-muted-foreground">
              домены не заданы
            </span>
          ) : (
            rule.values.map((value) => (
              <span
                key={value}
                className="inline-flex max-w-full items-center break-all rounded-full border border-border bg-card px-2 py-0.5 font-mono text-[12.5px] leading-tight text-foreground sm:px-2.5 sm:py-1"
              >
                {value}
              </span>
            ))
          )}
        </div>
      </div>
      <div className="col-span-2 grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2.5 border-t border-border/60 pt-3.5 xl:contents">
        <div className="col-start-1 row-start-1 flex min-w-0 items-center gap-1.5 text-[13.5px] font-medium leading-snug text-foreground xl:w-[8.5rem] xl:shrink-0">
          {exitLabels.length === 0 ? (
            <>
              <CircleAlert className="size-4 shrink-0 text-destructive" aria-hidden />
              <span className="text-destructive">Нет выходов</span>
            </>
          ) : (
            <>
              <ArrowRight className="size-4 shrink-0 text-muted-foreground" aria-hidden />
              <span className="min-w-0 break-words">{exitLabels.join(", ")}</span>
              <span
                className={cn(
                  "size-2 shrink-0 rounded-full",
                  hasHealthy ? "bg-success" : "bg-destructive",
                )}
                aria-hidden
              />
            </>
          )}
        </div>
        <div className="col-span-2 row-start-2 flex flex-wrap items-center gap-2 xl:shrink-0 xl:flex-col xl:items-end xl:gap-1.5">
          <StatusBadge tone={appliedInfo.tone} dot={false}>
            <AppliedIcon aria-hidden />
            {appliedInfo.label}
          </StatusBadge>
          <StatusBadge tone={healthTone} dot={false}>
            <HealthIcon aria-hidden />
            {healthLabel}
          </StatusBadge>
        </div>
        <div className="col-start-2 row-start-1 flex shrink-0 items-center justify-self-end gap-2.5 xl:ml-0">
          <Switch
            checked={rule.enabled}
            onCheckedChange={onToggle}
            aria-label={`Включить правило ${rule.name}`}
          />
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="size-9"
                aria-label={`Действия для правила ${rule.name}`}
              >
                <Ellipsis className="size-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={onOpenAllowlist}>
                <Cog className="size-4" />
                Разрешённые выходы
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem destructive onClick={onDelete}>
                <Trash2 className="size-4" />
                Удалить правило
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </div>
  );
}

function RouteCheckCard() {
  const [domain, setDomain] = useState("");
  const [clientId, setClientId] = useState("all");
  const [result, setResult] = useState<RouteCheckResult | null>(null);
  const clients = useQuery(clientsQuery);
  const check = useMutation({
    mutationFn: (value: string) =>
      api.routing.check(value, clientId === "all" ? undefined : Number(clientId)),
    onSuccess: (data) => setResult(data),
    onError: () => setResult(null),
  });

  const info = result ? ROUTE_KIND_LABELS[result.kind] ?? { label: result.kind, tone: "muted" as const } : null;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Search className="size-5 text-muted-foreground" aria-hidden />
          Проверить маршрут
        </CardTitle>
        <CardDescription>
          Показывает, куда уйдёт запрос для домена до применения: правило, выход или block.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <form
          className="flex flex-col gap-3 sm:flex-row"
          onSubmit={(event) => {
            event.preventDefault();
            if (domain.trim()) check.mutate(domain.trim());
          }}
        >
          <Input
            value={domain}
            onChange={(event) => setDomain(event.target.value)}
            placeholder="api.anthropic.com"
            aria-label="Домен для проверки"
            className="sm:flex-1"
          />
          <Select value={clientId} onValueChange={setClientId}>
            <SelectTrigger className="sm:w-56" aria-label="Проверить для клиента">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">Все клиенты (global default)</SelectItem>
              {(clients.data ?? []).map((client) => (
                <SelectItem key={client.id} value={String(client.id)}>
                  {client.name}
                  {client.group_name ? ` · ${client.group_name}` : ""}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button type="submit" variant="outline" disabled={check.isPending || !domain.trim()}>
            {check.isPending ? <Loader2 className="animate-spin" /> : <Search />}
            Проверить
          </Button>
        </form>

        {check.isError ? (
          <Alert variant="destructive">
            <CircleAlert aria-hidden />
            <AlertDescription>{errorMessage(check.error)}</AlertDescription>
          </Alert>
        ) : null}

        {result && info ? (
          <div className="space-y-2.5 rounded-card border border-border bg-card-alt p-4 sm:p-5">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone={info.tone}>{info.label}</StatusBadge>
              {result.rule_id ? <span className="text-sm">правило #{result.rule_id}</span> : null}
              {result.exit_ids.length > 0 ? (
                <span className="text-sm text-muted-foreground">
                  выходы: {result.exit_ids.join(" → ")}
                </span>
              ) : null}
            </div>
            <p className="text-sm text-muted-foreground">{result.explanation}</p>
            {result.compiled_rule ? (
              <pre className="max-h-40 overflow-auto rounded-[14px] border border-border bg-card p-3 text-xs">
                {JSON.stringify(result.compiled_rule, null, 2)}
              </pre>
            ) : null}
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function SitesPage() {
  const search = useSearch({ from: "/_app/sites" });
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const sites = useQuery(sitesQuery);
  const presets = useQuery(presetsQuery);
  const profile = useQuery(routingProfileQuery);
  const exits = useQuery(exitsQuery);
  const revisions = useQuery(routingRevisionsQuery);
  const servers = useQuery(serversQuery);

  const [addOpen, setAddOpen] = useState(false);
  const [allowlistRule, setAllowlistRule] = useState<SiteRule | null>(null);
  const [deleteRule, setDeleteRule] = useState<SiteRule | null>(null);
  const [defaultIds, setDefaultIds] = useState<number[] | null>(null);
  const [enabledDraft, setEnabledDraft] = useState<boolean | null>(null);
  const [applyJob, setApplyJob] = useState<number | null>(null);
  const [ruleQuery, setRuleQuery] = useState("");
  const [ruleFilter, setRuleFilter] = useState<RuleFilter>("all");
  const defaultSectionRef = useRef<HTMLDivElement | null>(null);

  const serverIds = profile.data?.default_exit_ids ?? [];
  const serverEnabled = profile.data?.enabled ?? false;
  const currentIds = defaultIds ?? serverIds;
  const currentEnabled = enabledDraft ?? serverEnabled;
  const dirty = defaultIds !== null || enabledDraft !== null;

  const availableExits = exits.data ?? [];
  const exitById = useMemo(() => {
    const map = new Map<number, (typeof availableExits)[number]>();
    for (const exit of availableExits) map.set(exit.id, exit);
    return map;
  }, [availableExits]);

  const routingStatus = computeRoutingStatus(profile.data, exits.data);
  const readyToApply = routingStatus.ready && !dirty;

  const latestRevision = revisions.data?.[0] ?? null;
  const revisionInfo: { label: string; tone: ReminderTone } = !latestRevision
    ? { label: "Ревизий нет", tone: "muted" }
    : latestRevision.status === "applied"
      ? { label: `Применено · ревизия #${latestRevision.id}`, tone: "success" }
      : latestRevision.status === "pending"
        ? { label: `Применяется · ревизия #${latestRevision.id}`, tone: "warning" }
        : { label: `Ошибка ревизии #${latestRevision.id}`, tone: "destructive" };
  const appliedInfo: { label: string; tone: StatusTone } = !latestRevision
    ? { label: "Не применено", tone: "muted" }
    : latestRevision.status === "applied"
      ? { label: `Применено #${latestRevision.id}`, tone: "success" }
      : latestRevision.status === "pending"
        ? { label: `Ожидает #${latestRevision.id}`, tone: "warning" }
        : { label: `Ошибка #${latestRevision.id}`, tone: "destructive" };
  const canSaveProfile = !currentEnabled || currentIds.length > 0;

  const unappliedServers = useMemo(() => {
    if (!latestRevision) return [];
    return (servers.data ?? []).filter(
      (server) =>
        server.status !== "new" &&
        server.status !== "delete_pending" &&
        (server.revision_id ?? 0) < latestRevision.id,
    );
  }, [servers.data, latestRevision]);

  const ruleExitInfo = (rule: SiteRule) => {
    const allowedExits = rule.allowed_exit_ids
      .map((id) => exitById.get(id))
      .filter((exit): exit is NonNullable<typeof exit> => Boolean(exit));
    const hasHealthy = allowedExits.some((exit) => exit.enabled && exit.health !== "down");
    return { allowedExits, hasHealthy };
  };

  const filteredRules = useMemo(() => {
    const term = ruleQuery.trim().toLowerCase();
    return (sites.data ?? []).filter((rule) => {
      const { hasHealthy } = ruleExitInfo(rule);
      if (ruleFilter === "enabled" && !rule.enabled) return false;
      if (ruleFilter === "disabled" && rule.enabled) return false;
      if (ruleFilter === "issues" && (rule.enabled ? hasHealthy : true)) return false;
      if (!term) return true;
      const haystack = [
        rule.name,
        ...rule.values,
        rule.preset_key ?? "",
        rule.group_name ?? "",
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(term);
    });
  }, [sites.data, ruleQuery, ruleFilter, exitById]);

  useEffect(() => {
    if (search.focus === "default") {
      const timer = setTimeout(() => {
        defaultSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
      }, 150);
      return () => clearTimeout(timer);
    }
  }, [search.focus]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.sites });
    void queryClient.invalidateQueries({ queryKey: queryKeys.routingProfile });
    void queryClient.invalidateQueries({ queryKey: queryKeys.routingRevisions });
  };

  const saveProfile = useMutation({
    mutationFn: () => api.routing.saveProfile({ default_exit_ids: currentIds, enabled: currentEnabled }),
    onSuccess: () => {
      success("Профиль маршрутизации сохранён");
      setDefaultIds(null);
      setEnabledDraft(null);
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось сохранить профиль", errorMessage(mutationError)),
  });

  const applyProfile = useMutation({
    mutationFn: () => api.routing.apply(),
    onSuccess: (response) => {
      setApplyJob(response.job_id);
    },
    onError: (mutationError) => toastError("Не удалось применить профиль", errorMessage(mutationError)),
  });

  const toggleRule = useMutation({
    mutationFn: ({ rule, enabled }: { rule: SiteRule; enabled: boolean }) =>
      api.sites.update(rule.id, { enabled }),
    onSuccess: () => {
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось изменить правило", errorMessage(mutationError)),
  });

  const removeRule = useMutation({
    mutationFn: (rule: SiteRule) => api.sites.remove(rule.id),
    onSuccess: () => {
      success("Правило удалено");
      setDeleteRule(null);
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось удалить правило", errorMessage(mutationError)),
  });

  function moveDefault(id: number, direction: -1 | 1) {
    const index = currentIds.indexOf(id);
    const nextIndex = index + direction;
    if (index < 0 || nextIndex < 0 || nextIndex >= currentIds.length) return;
    const next = [...currentIds];
    [next[index], next[nextIndex]] = [next[nextIndex], next[index]];
    setDefaultIds(next);
  }

  const revisionItems: ReminderItem[] = latestRevision
    ? [
        {
          id: `revision-${latestRevision.id}`,
          title: revisionInfo.label,
          meta: latestRevision.created_at ? formatDateTime(latestRevision.created_at) : undefined,
          tone: revisionInfo.tone,
        },
      ]
    : [];
  const unappliedItems: ReminderItem[] = unappliedServers.slice(0, 4).map((server) => ({
    id: server.id,
    title: server.name,
    meta: `ревизия #${server.revision_id ?? 0} · последняя #${latestRevision?.id ?? "—"}`,
    tone: "warning",
  }));

  const resetRuleFilters = () => {
    setRuleQuery("");
    setRuleFilter("all");
  };

  return (
    <div className="space-y-4">
      <ListPage
        header={
          <>
            <PageHeader
              title="Сайты и маршрутизация"
              description="Профиль обязателен: без выхода по умолчанию клиентский трафик блокируется."
              count={filteredRules.length}
              actions={
                <>
                  <Button
                    variant="outline"
                    onClick={() => saveProfile.mutate()}
                    disabled={!dirty || !canSaveProfile || saveProfile.isPending}
                  >
                    {saveProfile.isPending ? <Loader2 className="animate-spin" /> : null}
                    Сохранить профиль
                  </Button>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span>
                        <Button
                          onClick={() => applyProfile.mutate()}
                          disabled={!readyToApply || applyProfile.isPending}
                        >
                          {applyProfile.isPending ? <Loader2 className="animate-spin" /> : <ArrowRight />}
                          Применить
                        </Button>
                      </span>
                    </TooltipTrigger>
                    <TooltipContent>
                      {dirty
                        ? "Сначала сохраните изменения профиля"
                        : !routingStatus.enabled
                          ? "Маршрутизация выключена"
                          : routingStatus.defaultExits.length === 0
                            ? "Не выбран выход по умолчанию"
                            : routingStatus.healthyDefaultExits.length === 0
                              ? "Ни один выход по умолчанию не доступен"
                              : "Скомпилировать и применить ревизию на entry-узлах"}
                    </TooltipContent>
                  </Tooltip>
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
                    value={ruleQuery}
                    onChange={(event) => setRuleQuery(event.target.value)}
                    placeholder="Поиск по правилу, домену или группе"
                    aria-label="Поиск правил сайтов"
                    className="rounded-full bg-card-alt pl-9"
                  />
                </div>
              }
              filter={
                <Select value={ruleFilter} onValueChange={(value) => setRuleFilter(value as RuleFilter)}>
                  <SelectTrigger className="w-full sm:w-52" aria-label="Фильтр правил сайтов">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {(Object.keys(RULE_FILTER_LABELS) as RuleFilter[]).map((value) => (
                      <SelectItem key={value} value={value}>
                        {RULE_FILTER_LABELS[value]}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              }
            />

            {!routingStatus.loading && !routingStatus.ready ? (
              <Alert variant="warning">
                <ShieldAlert aria-hidden />
                <div>
                  <AlertTitle>Проксирование не настроено</AlertTitle>
                  <AlertDescription>
                    {routingStatus.issues.length > 0
                      ? routingStatus.issues.join("; ")
                      : routingStatus.enabled === false
                        ? "Маршрутизация выключена — entry-узлы работают в режиме block-all."
                        : routingStatus.defaultExits.length === 0
                          ? "Выход по умолчанию не выбран — клиентский трафик блокируется (fail-closed)."
                          : "Все выходы по умолчанию недоступны — трафик блокируется до восстановления выхода."}
                  </AlertDescription>
                </div>
              </Alert>
            ) : null}
          </>
        }
        aside={
          <>
            <ReminderCard
              title="Статус ревизии"
              count={latestRevision ? `#${latestRevision.id}` : "—"}
              icon={RefreshCw}
              items={revisionItems}
              loading={revisions.isLoading}
              emptyText="Ревизий ещё не было"
              tone={revisionInfo.tone}
              action={
                <Link
                  to="/settings"
                  className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
                >
                  История ревизий
                  <ArrowRight className="size-4" />
                </Link>
              }
            />
            <ReminderCard
              title="Не применено на узлах"
              count={unappliedServers.length}
              icon={Server}
              items={unappliedItems}
              loading={revisions.isLoading || servers.isLoading}
              emptyText="Все узлы на последней ревизии"
              tone="warning"
              action={
                <Link
                  to="/servers"
                  className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
                >
                  Все серверы
                  <ArrowRight className="size-4" />
                </Link>
              }
            />
          </>
        }
      >
        <Card>
          <CardContent className="flex flex-col gap-4 p-5 sm:flex-row sm:items-start sm:p-6">
            <div className="flex size-12 shrink-0 items-center justify-center rounded-[16px] border border-border bg-card-alt text-muted-foreground">
              <Lock className="size-6" aria-hidden />
            </div>
            <div className="min-w-0 space-y-2.5">
              <div className="flex flex-wrap items-center gap-2.5">
                <h2 className="text-lg font-semibold leading-snug tracking-tight text-foreground sm:text-[19px]">
                  Российские сайты — как есть (не проксируются)
                </h2>
                <Badge variant="muted" className="gap-1.5">
                  <Lock className="size-3.5" aria-hidden />
                  locked
                </Badge>
              </div>
              <p className="text-sm leading-relaxed text-muted-foreground">
                Правила <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-[12.5px]">geosite:category-ru</code> и{" "}
                <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-[12.5px]">geoip:ru</code> жёстко зашиты в конфиг Xray и
                всегда направлены в <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-[12.5px]">direct</code>. Изменить
                это или добавить RU-домены в site rule нельзя (ошибка{" "}
                <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-[12.5px]">ru_direct_locked</code>).
              </p>
              <p className="text-[13px] leading-relaxed text-muted-foreground">
                В умном профиле RU-сайты открываются напрямую с устройства (российский IP). В режиме
                полного туннеля (<code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 text-[12.5px]">vless://</code>) RU-трафик
                выпускается напрямую с entry-узла — через exit-выходы он не идёт никогда.
              </p>
            </div>
          </CardContent>
        </Card>

        <div
          ref={defaultSectionRef}
          className={cn(
            "scroll-mt-20 rounded-card transition-shadow",
            search.focus === "default" && !routingStatus.ready && "ring-2 ring-warning ring-offset-2 ring-offset-background",
          )}
        >
          <Card>
            <CardHeader>
              <div className="flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
                <div className="min-w-0 space-y-1.5 xl:flex-1">
                  <CardTitle>Выход по умолчанию</CardTitle>
                  <CardDescription>
                    Зарубежные сайты без явного правила идут через этот упорядоченный список выходов.
                  </CardDescription>
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-4">
                  <StatusBadge tone={revisionInfo.tone}>{revisionInfo.label}</StatusBadge>
                  <label className="flex cursor-pointer items-center gap-2.5 text-sm font-medium text-foreground">
                    <Switch
                      checked={currentEnabled}
                      onCheckedChange={(checked) => setEnabledDraft(checked)}
                      aria-label="Маршрутизация включена"
                    />
                    Включена
                  </label>
                </div>
              </div>
            </CardHeader>
            <CardContent className="space-y-5">
              {currentIds.length === 0 ? (
                <Alert variant="warning">
                  <TriangleAlert aria-hidden />
                  <div>
                    <AlertTitle>Выход по умолчанию не выбран</AlertTitle>
                    <AlertDescription>
                      Пока список пуст, маршрутизацию нельзя включить: весь клиентский трафик будет
                      блокироваться. Добавьте хотя бы один доступный выход.
                    </AlertDescription>
                  </div>
                </Alert>
              ) : null}

              {availableExits.length === 0 ? (
                <EmptyState
                  icon={Globe2}
                  title="Нет доступных выходов"
                  description="Сначала добавьте exit-узел или внешний прокси в разделе «Выходы»."
                  action={
                    <Button asChild variant="outline" size="sm">
                      <a href="/exits">Перейти к выходам</a>
                    </Button>
                  }
                />
              ) : (
                <div className="grid gap-3.5 sm:grid-cols-2">
                  {availableExits.map((exit) => {
                    const checked = currentIds.includes(exit.id);
                    const order = currentIds.indexOf(exit.id);
                    return (
                      <label
                        key={exit.id}
                        className={cn(
                          "flex cursor-pointer items-center gap-3 rounded-[14px] border border-border bg-card-alt p-4 text-sm transition-colors hover:border-primary/30 hover:bg-accent",
                          checked && "border-primary/60 bg-primary/5",
                        )}
                      >
                        <input
                          type="checkbox"
                          className="size-5 shrink-0 accent-[var(--primary)]"
                          checked={checked}
                          onChange={() => {
                            setDefaultIds(
                              checked
                                ? currentIds.filter((id) => id !== exit.id)
                                : [...currentIds, exit.id],
                            );
                          }}
                          aria-label={`Выход по умолчанию: ${exit.label}`}
                        />
                        <span className="min-w-0 flex-1">
                          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                            <span className="text-[15px] font-semibold leading-snug">{exit.label}</span>
                            <span className="text-[13px] text-muted-foreground">
                              {regionLabel(exit.region)}
                            </span>
                          </span>
                          <span className="mt-1 block text-[13px] leading-snug text-muted-foreground">
                            {exit.enabled ? (exit.health === "up" ? "доступен" : exit.health === "down" ? "недоступен" : "не проверен") : "отключён"}
                            {exit.last_delay_ms ? ` · ${exit.last_delay_ms} мс` : ""}
                          </span>
                        </span>
                        {checked ? (
                          <span className="flex shrink-0 items-center gap-1">
                            <Badge variant="secondary">#{order + 1}</Badge>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              className="size-9"
                              onClick={(event) => {
                                event.preventDefault();
                                moveDefault(exit.id, -1);
                              }}
                              disabled={order === 0}
                              aria-label={`Выше: ${exit.label}`}
                            >
                              <ArrowUp className="size-4" />
                            </Button>
                            <Button
                              type="button"
                              variant="ghost"
                              size="icon"
                              className="size-9"
                              onClick={(event) => {
                                event.preventDefault();
                                moveDefault(exit.id, 1);
                              }}
                              disabled={order === currentIds.length - 1}
                              aria-label={`Ниже: ${exit.label}`}
                            >
                              <ArrowDown className="size-4" />
                            </Button>
                          </span>
                        ) : null}
                      </label>
                    );
                  })}
                </div>
              )}

              <div className="flex flex-wrap items-center justify-between gap-4">
                <p className="text-[13px] leading-relaxed text-muted-foreground">
                  {dirty
                    ? "Изменения не сохранены — нажмите «Сохранить профиль»."
                    : "Порядок выходов применяется как приоритет балансировщика leastPing."}
                </p>
                <div className="flex flex-wrap gap-2.5">
                  {dirty ? (
                    <Button
                      variant="ghost"
                      onClick={() => {
                        setDefaultIds(null);
                        setEnabledDraft(null);
                      }}
                    >
                      <X />
                      Отменить изменения
                    </Button>
                  ) : null}
                  <Button onClick={() => saveProfile.mutate()} disabled={!dirty || !canSaveProfile || saveProfile.isPending}>
                    {saveProfile.isPending ? <Loader2 className="animate-spin" /> : null}
                    Сохранить
                  </Button>
                </div>
              </div>
            </CardContent>
          </Card>
        </div>

        <Card>
          <CardHeader className="gap-4 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0 space-y-1.5">
              <CardTitle>Правила по сайтам</CardTitle>
              <CardDescription>
                Каждое правило разрешает только выбранные выходы. Если все они недоступны — трафик
                блокируется (fail-closed).
              </CardDescription>
            </div>
            <Button onClick={() => setAddOpen(true)} disabled={presets.isLoading}>
              {presets.isLoading ? <Loader2 className="animate-spin" /> : <Plus />}
              Добавить сайт
            </Button>
          </CardHeader>
          <CardContent>
            <QueryState
              isLoading={sites.isLoading}
              isError={sites.isError}
              error={sites.error}
              onRetry={() => void sites.refetch()}
              rows={3}
            >
              {(sites.data ?? []).length === 0 ? (
                <EmptyState
                  icon={Globe2}
                  title="Правил пока нет"
                  description="Добавьте Anthropic, OpenAI, Google, Telegram, GitHub или свои домены — трафик пойдёт только через выбранные выходы."
                  action={
                    <Button onClick={() => setAddOpen(true)}>
                      <Plus />
                      Добавить сайт
                    </Button>
                  }
                />
              ) : filteredRules.length === 0 ? (
                <EmptyState
                  icon={Search}
                  title="Правила не найдены"
                  description="Измените поисковый запрос или сбросьте фильтр."
                  action={
                    <Button variant="outline" onClick={resetRuleFilters}>
                      Сбросить фильтр
                    </Button>
                  }
                />
              ) : (
                <div className="space-y-2.5">
                  {filteredRules.map((rule) => {
                    const { allowedExits, hasHealthy } = ruleExitInfo(rule);
                    return (
                      <RuleRow
                        key={rule.id}
                        rule={rule}
                        exitLabels={allowedExits.map((exit) => exit.label)}
                        hasHealthy={hasHealthy}
                        appliedInfo={appliedInfo}
                        onToggle={(enabled) => toggleRule.mutate({ rule, enabled })}
                        onOpenAllowlist={() => setAllowlistRule(rule)}
                        onDelete={() => setDeleteRule(rule)}
                      />
                    );
                  })}
                </div>
              )}
            </QueryState>
          </CardContent>
        </Card>

        <RouteCheckCard />
      </ListPage>

      <AddSiteDialog
        open={addOpen}
        onOpenChange={setAddOpen}
        presets={presets.data ?? []}
        exits={availableExits}
        onSaved={invalidate}
      />

      <AllowlistDialog
        rule={allowlistRule}
        onOpenChange={(open) => {
          if (!open) setAllowlistRule(null);
        }}
        exits={availableExits}
        onSaved={invalidate}
      />

      <Dialog open={deleteRule !== null} onOpenChange={(open) => !open && setDeleteRule(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Удалить правило «{deleteRule?.name}»?</DialogTitle>
            <DialogDescription>
              Домены правила перестанут проксироваться через allowlist и пойдут по маршруту по
              умолчанию (или будут заблокированы, если профиль не настроен).
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteRule(null)}>
              Отмена
            </Button>
            <Button
              variant="destructive"
              onClick={() => deleteRule && removeRule.mutate(deleteRule)}
              disabled={removeRule.isPending}
            >
              {removeRule.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
              Удалить
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <JobDialog
        open={applyJob !== null}
        onOpenChange={(open) => !open && setApplyJob(null)}
        jobId={applyJob}
        title="Применение ревизии маршрутизации"
        description="Компиляция, валидация xray -test и атомарная раскатка на entry-узлы."
        onDone={() => {
          success("Ревизия применена");
          invalidate();
        }}
        onError={(message) => toastError("Ревизия не применена", message)}
      />
    </div>
  );
}
