import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cloud,
  KeyRound,
  Download,
  Loader2,
  MonitorSmartphone,
  RefreshCw,
  Save,
  Upload,
  ScrollText,
  ServerCog,
  ShieldCheck,
} from "lucide-react";
import { useMemo, useState, type ChangeEvent, type FormEvent } from "react";
import { QueryState } from "@/components/common/query-state";
import { ListRow } from "@/components/domain/list-row";
import { PageHeader } from "@/components/domain/page-header";
import { RevisionStatusBadge, StatusBadge } from "@/components/domain/status-badge";
import { CloudflareSettingsDialog } from "@/components/tunnels/cloudflare-settings-dialog";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api, setCsrfToken } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { AuditEvent, RoutingRevision } from "@/lib/api-types";
import {
  cloudflareSettingsQuery,
  eventsQuery,
  healthQuery,
  mcpKeysQuery,
  meQuery,
  queryKeys,
  routingRevisionsQuery,
  sessionsQuery,
} from "@/lib/queries";
import { useToast } from "@/lib/toast";
import {
  cn,
  diffLines,
  downloadFile,
  formatDateTime,
  formatDateTimeSeconds,
  formatRelative,
  jsonPretty,
} from "@/lib/utils";

const AUDIT_KIND_LABELS: Record<string, string> = {
  admin_bootstrapped: "Создание администратора",
  login_succeeded: "Вход",
  login_failed: "Неудачная попытка входа",
  logout: "Выход",
  password_changed: "Смена пароля",
  routing_applied: "Применение маршрутизации",
  routing_changed: "Изменение маршрутизации",
  server_created: "Создание сервера",
  server_action: "Действие с сервером",
  server_delete_requested: "Запрошено удаление сервера",
  server_force_deleted: "Принудительное удаление сервера",
  server_deleted: "Удаление сервера",
  client_created: "Создание клиента",
  client_deleted: "Удаление клиента",
  exit_created: "Создание выхода",
  exit_deleted: "Удаление выхода",
  site_created: "Создание правила",
  site_deleted: "Удаление правила",
  agent_diagnose: "Диагностика узла",
  // mock-режим
  "auth.login": "Вход",
  "auth.logout": "Выход",
  "password.change": "Смена пароля",
  "routing.apply": "Применение маршрутизации",
  "server.delete": "Удаление сервера",
};

function PasswordCard() {
  const queryClient = useQueryClient();
  const { success } = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);

  const change = useMutation({
    mutationFn: () => api.auth.changePassword(current, next),
    onSuccess: (me) => {
      // backend возвращает новый CSRF-токен для текущей сессии
      setCsrfToken(me.csrf_token);
      queryClient.setQueryData(queryKeys.me, me);
      success("Пароль изменён", "Остальные сессии инвалидированы");
      setCurrent("");
      setNext("");
      setConfirm("");
      setError(null);
      void queryClient.invalidateQueries({ queryKey: queryKeys.me });
      void queryClient.invalidateQueries({ queryKey: queryKeys.sessions });
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!current) {
      setError("Введите текущий пароль");
      return;
    }
    if (next.length < 12) {
      setError("Новый пароль должен быть не короче 12 символов");
      return;
    }
    if (next !== confirm) {
      setError("Пароли не совпадают");
      return;
    }
    change.mutate();
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="size-4 text-muted-foreground" />
          Смена пароля
        </CardTitle>
        <CardDescription>
          Пароль хранится как argon2id-хеш. <code>.env</code> не меняется — при следующем деплое
          останется новый пароль.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <FormField label="Текущий пароль" htmlFor="password-current" required>
            <Input
              id="password-current"
              type="password"
              autoComplete="current-password"
              value={current}
              onChange={(event) => setCurrent(event.target.value)}
            />
          </FormField>
          <FormField
            label="Новый пароль"
            htmlFor="password-new"
            required
            hint="Минимум 12 символов. После смены все другие сессии будут инвалидированы."
          >
            <Input
              id="password-new"
              type="password"
              autoComplete="new-password"
              value={next}
              onChange={(event) => setNext(event.target.value)}
            />
          </FormField>
          <FormField label="Повторите новый пароль" htmlFor="password-confirm" required>
            <Input
              id="password-confirm"
              type="password"
              autoComplete="new-password"
              value={confirm}
              onChange={(event) => setConfirm(event.target.value)}
            />
          </FormField>
          {error ? (
            <Alert variant="destructive">
              <AlertTriangle aria-hidden />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}
          <Button type="submit" disabled={change.isPending}>
            {change.isPending ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
            Сменить пароль
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

function ServiceCard() {
  const health = useQuery(healthQuery);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ServerCog className="size-4 text-muted-foreground" />
          Сервис и версии
        </CardTitle>
        <CardDescription>Состояние backend и зафиксированные версии компонентов.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">API панели</span>
          {health.isLoading ? (
            <Badge variant="muted">проверка…</Badge>
          ) : health.isError ? (
            <Badge variant="destructive">недоступен</Badge>
          ) : (
            <Badge variant="success">
              <CheckCircle2 className="size-3" />
              {health.data?.status ?? "ok"}
            </Badge>
          )}
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">База данных</span>
          <Badge variant={health.data?.db === "ok" ? "success" : "muted"}>
            {health.data?.db ?? "—"}
          </Badge>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">Версия панели</span>
          <span className="font-mono text-xs">{health.data?.version ?? "—"}</span>
        </div>
        <Separator />
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">Xray-core</span>
          <span className="font-mono text-xs">26.11.9</span>
        </div>
        <div className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">vpn-agent</span>
          <span className="font-mono text-xs">0.1.0</span>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void health.refetch()}
          disabled={health.isFetching}
        >
          <RefreshCw className={cn(health.isFetching && "animate-spin")} />
          Обновить состояние
        </Button>
      </CardContent>
    </Card>
  );
}

function SessionsCard() {
  const sessions = useQuery(sessionsQuery);
  const items = sessions.data ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <MonitorSmartphone className="size-4 text-muted-foreground" aria-hidden />
          Сессии
        </CardTitle>
        <CardDescription>
          Активные входы в панель. Смена пароля завершает все сессии, кроме текущей.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <QueryState
          isLoading={sessions.isLoading}
          isError={sessions.isError}
          error={sessions.error}
          onRetry={() => void sessions.refetch()}
          rows={2}
        >
          {items.length === 0 ? (
            <p className="rounded-card border border-dashed border-border bg-card-alt/60 p-5 text-sm text-muted-foreground">
              Активных сессий нет.
            </p>
          ) : (
            <div className="space-y-2.5">
              {items.map((session) => (
                <ListRow
                  key={session.id}
                  icon={MonitorSmartphone}
                  title={session.ip ?? "IP не определён"}
                  subtitle={session.user_agent ?? "Клиент не указан"}
                  type={`создана ${formatDateTime(session.created_at)}`}
                  period={`активна ${formatRelative(session.last_seen_at)}`}
                  status={
                    <StatusBadge tone={session.current ? "success" : "muted"}>
                      {session.current ? "Текущая" : "Активна"}
                    </StatusBadge>
                  }
                />
              ))}
            </div>
          )}
        </QueryState>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void sessions.refetch()}
          disabled={sessions.isFetching}
        >
          <RefreshCw className={cn(sessions.isFetching && "animate-spin")} />
          Обновить список
        </Button>
      </CardContent>
    </Card>
  );
}

function CloudflareTokenCard() {
  const settings = useQuery(cloudflareSettingsQuery);
  const [open, setOpen] = useState(false);
  const data = settings.data;
  const configured = Boolean(data?.configured);
  const tokenLabel = !configured
    ? "Токен не настроен"
    : data?.token_valid === false
      ? "Токен отклонён"
      : "Подключён";
  const tokenTone = !configured
    ? "warning"
    : data?.token_valid === false
      ? "destructive"
      : "success";
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Cloud className="size-4 text-muted-foreground" aria-hidden />
          API-токен Cloudflare
        </CardTitle>
        <CardDescription>
          Токен хранится зашифрованным и проверяется через Cloudflare API. Нужен для Cloudflare Tunnel и DNS-записей.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <QueryState
          isLoading={settings.isLoading}
          isError={settings.isError}
          error={settings.error}
          onRetry={() => void settings.refetch()}
          rows={1}
        >
          <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge tone={tokenTone}>{tokenLabel}</StatusBadge>
              {data?.api_token_masked ? (
                <code className="rounded-[14px] border border-border bg-card-alt px-2.5 py-1 font-mono text-xs">
                  {data.api_token_masked}
                </code>
              ) : null}
              {data?.zone_name ? (
                <Badge variant="muted" className="font-normal">
                  {data.zone_name}
                </Badge>
              ) : null}
            </div>
            {data?.configured && data.last_error ? (
              <p className="text-xs text-destructive">{data.last_error}</p>
            ) : (
              <p className="text-xs text-muted-foreground">
                {data?.last_checked_at
                  ? `Проверен ${formatRelative(data.last_checked_at)}`
                  : "Используется для публикации портов через Cloudflare Tunnel."}
              </p>
            )}
          </div>
        </QueryState>
        <div className="flex flex-wrap gap-2">
          <Button variant={configured ? "outline" : "default"} onClick={() => setOpen(true)}>
            <KeyRound />
            {configured ? "Изменить токен" : "Настроить токен"}
          </Button>
          <Button asChild variant="outline">
            <Link to="/cloudflare-tunnels">
              К туннелям
              <ArrowRight />
            </Link>
          </Button>
        </div>
      </CardContent>
      <CloudflareSettingsDialog open={open} onOpenChange={setOpen} />
    </Card>
  );
}

function McpKeysCard() {
  const keys = useQuery(mcpKeysQuery);
  const items = keys.data ?? [];
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="size-4 text-muted-foreground" aria-hidden />
          MCP-ключи
        </CardTitle>
        <CardDescription>
          Ключи для MCP-доступа к панели. Секреты и хэши не возвращаются API. Выдача и отзыв — только через CLI.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <QueryState
          isLoading={keys.isLoading}
          isError={keys.isError}
          error={keys.error}
          onRetry={() => void keys.refetch()}
          rows={2}
        >
          {items.length === 0 ? (
            <p className="rounded-card border border-dashed border-border bg-card-alt/60 p-5 text-sm text-muted-foreground">
              Ключей MCP пока нет.
            </p>
          ) : (
            <div className="space-y-2.5">
              {items.map((key) => {
                const revoked = Boolean(key.revoked_at);
                const usage = key.revoked_at
                  ? `отозван ${formatDateTime(key.revoked_at)}`
                  : key.last_used_at
                    ? `использован ${formatRelative(key.last_used_at)}`
                    : "не использовался";
                return (
                  <ListRow
                    key={key.id}
                    icon={KeyRound}
                    title={
                      <>
                        {key.name}
                        <span className="ml-2 text-xs font-normal text-muted-foreground">#{key.id}</span>
                      </>
                    }
                    subtitle={
                      key.scopes.length > 0 ? (
                        <span className="flex flex-wrap items-center gap-1.5">
                          {key.scopes.map((scope) => (
                            <Badge key={scope} variant="muted" className="font-mono font-normal">
                              {scope}
                            </Badge>
                          ))}
                        </span>
                      ) : (
                        "Без scopes"
                      )
                    }
                    type={`создан ${formatDateTime(key.created_at)}`}
                    period={usage}
                    status={
                      <StatusBadge tone={revoked ? "muted" : "success"}>
                        {revoked ? "Отозван" : "Активен"}
                      </StatusBadge>
                    }
                  />
                );
              })}
            </div>
          )}
        </QueryState>
        <p className="text-xs text-muted-foreground">
          Выдача и отзыв через CLI:{" "}
          <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 font-mono text-xs">
            python -m app.mcp.keys create --name &lt;имя&gt; --scopes &lt;scopes&gt;
          </code>{" "}
          и{" "}
          <code className="rounded-md border border-border bg-card-alt px-1.5 py-0.5 font-mono text-xs">
            python -m app.mcp.keys revoke --id &lt;id&gt;
          </code>
          . Секрет ключа показывается только в момент создания.
        </p>
      </CardContent>
    </Card>
  );
}

function RevisionDetailDialog({
  revisionId,
  onOpenChange,
}: {
  revisionId: number | null;
  onOpenChange: (open: boolean) => void;
}) {
  const detail = useQuery({
    queryKey: queryKeys.routingRevision(revisionId ?? 0),
    queryFn: () => api.routing.revision(revisionId!),
    enabled: revisionId !== null,
  });

  return (
    <Dialog open={revisionId !== null} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>Ревизия #{revisionId}</DialogTitle>
          <DialogDescription>
            Профиль маршрутизации, хеши конфигов и результат применения.
          </DialogDescription>
        </DialogHeader>
        <QueryState
          isLoading={detail.isLoading}
          isError={detail.isError}
          error={detail.error}
          onRetry={() => void detail.refetch()}
          rows={2}
        >
          {detail.data ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2">
                <RevisionStatusBadge status={detail.data.status} />
                <span className="text-sm text-muted-foreground">
                  создана {formatDateTimeSeconds(detail.data.created_at)}
                </span>
                {detail.data.applied_at ? (
                  <span className="text-sm text-muted-foreground">
                    применена {formatDateTimeSeconds(detail.data.applied_at)}
                  </span>
                ) : null}
              </div>
              {detail.data.error ? (
                <Alert variant="destructive">
                  <AlertTitle>Ошибка применения</AlertTitle>
                  <AlertDescription>{detail.data.error}</AlertDescription>
                </Alert>
              ) : null}
              {detail.data.config_hashes_json ? (
                <div>
                  <p className="mb-1 text-xs font-medium text-muted-foreground">SHA-256 конфигов</p>
                  <pre className="max-h-32 overflow-auto rounded-[14px] border border-border bg-card-alt p-2.5 text-xs">
                    {jsonPretty(detail.data.config_hashes_json)}
                  </pre>
                </div>
              ) : null}
              <div>
                <p className="mb-1 text-xs font-medium text-muted-foreground">profile_json</p>
                <pre className="max-h-80 overflow-auto rounded-[14px] border border-border bg-card-alt p-3 text-xs">
                  {jsonPretty(detail.data.profile_json ?? null)}
                </pre>
              </div>
            </div>
          ) : null}
        </QueryState>
      </DialogContent>
    </Dialog>
  );
}

interface CompareState {
  before: RoutingRevision;
  after: RoutingRevision;
  beforeJson: string;
  afterJson: string;
}

function CompareDialog({ state, onOpenChange }: { state: CompareState | null; onOpenChange: (open: boolean) => void }) {
  const lines = useMemo(
    () => (state ? diffLines(state.beforeJson, state.afterJson) : []),
    [state],
  );
  return (
    <Dialog open={state !== null} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle>
            Сравнение ревизий #{state?.before.id} → #{state?.after.id}
          </DialogTitle>
          <DialogDescription>
            Построчный diff профиля маршрутизации: зелёные строки добавлены, красные — удалены.
          </DialogDescription>
        </DialogHeader>
        <div className="max-h-[60vh] overflow-auto rounded-card border border-border bg-card-alt">
          <table className="w-full border-collapse font-mono text-xs">
            <tbody>
              {lines.map((line, index) => (
                <tr
                  key={index}
                  className={cn(
                    line.type === "add" && "bg-success/10 text-success",
                    line.type === "del" && "bg-destructive/10 text-destructive",
                  )}
                >
                  <td className="w-10 select-none border-r px-2 py-0.5 text-right text-muted-foreground">
                    {index + 1}
                  </td>
                  <td className="w-5 select-none px-1 py-0.5 text-center">
                    {line.type === "add" ? "+" : line.type === "del" ? "−" : " "}
                  </td>
                  <td className="whitespace-pre-wrap break-all px-2 py-0.5">{line.text || " "}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Закрыть
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function RevisionsTab() {
  const revisions = useQuery(routingRevisionsQuery);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [selected, setSelected] = useState<number[]>([]);
  const [compare, setCompare] = useState<CompareState | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);

  const toggleSelected = (id: number) => {
    setSelected((current) => {
      if (current.includes(id)) return current.filter((candidate) => candidate !== id);
      if (current.length >= 2) return [current[1], id];
      return [...current, id];
    });
  };

  async function runCompare() {
    setCompareError(null);
    if (selected.length !== 2) return;
    const list = revisions.data ?? [];
    const before = list.find((revision) => revision.id === selected[0]);
    const after = list.find((revision) => revision.id === selected[1]);
    if (!before || !after) return;
    try {
      const [beforeFull, afterFull] = await Promise.all([
        api.routing.revision(before.id),
        api.routing.revision(after.id),
      ]);
      setCompare({
        before: { ...before, ...beforeFull },
        after: { ...after, ...afterFull },
        beforeJson: jsonPretty(beforeFull.profile_json ?? before.profile_json ?? null),
        afterJson: jsonPretty(afterFull.profile_json ?? after.profile_json ?? null),
      });
    } catch (error) {
      setCompareError(errorMessage(error));
    }
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          История изменения профиля маршрутизации. Выберите две ревизии для сравнения.
        </p>
        <Button
          variant="outline"
          size="sm"
          onClick={() => void runCompare()}
          disabled={selected.length !== 2}
        >
          Сравнить выбранные ({selected.length}/2)
        </Button>
      </div>

      {compareError ? (
        <Alert variant="destructive">
          <AlertDescription>{compareError}</AlertDescription>
        </Alert>
      ) : null}

      <QueryState
        isLoading={revisions.isLoading}
        isError={revisions.isError}
        error={revisions.error}
        onRetry={() => void revisions.refetch()}
        rows={3}
      >
        {(revisions.data ?? []).length === 0 ? (
          <p className="rounded-card border border-dashed border-border bg-card-alt/60 p-6 text-center text-sm text-muted-foreground">
            Ревизий ещё нет — примените профиль на странице «Сайты».
          </p>
        ) : (
          <div className="overflow-hidden rounded-card border border-border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-8" aria-label="Выбор" />
                  <TableHead>Ревизия</TableHead>
                  <TableHead>Создана</TableHead>
                  <TableHead>Статус</TableHead>
                  <TableHead>Применена</TableHead>
                  <TableHead>Ошибка</TableHead>
                  <TableHead className="w-24" aria-label="Действия" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {(revisions.data ?? []).map((revision) => (
                  <TableRow key={revision.id}>
                    <TableCell>
                      <Checkbox
                        checked={selected.includes(revision.id)}
                        onCheckedChange={() => toggleSelected(revision.id)}
                        aria-label={`Выбрать ревизию ${revision.id}`}
                      />
                    </TableCell>
                    <TableCell className="font-medium">#{revision.id}</TableCell>
                    <TableCell className="text-sm text-muted-foreground">
                      {formatDateTime(revision.created_at)}
                    </TableCell>
                    <TableCell>
                      <RevisionStatusBadge status={revision.status} />
                    </TableCell>
                    <TableCell className="text-sm text-muted-foreground">
                      {revision.applied_at ? formatDateTime(revision.applied_at) : "—"}
                    </TableCell>
                    <TableCell className="max-w-64 truncate text-sm text-destructive" title={revision.error ?? undefined}>
                      {revision.error ?? "—"}
                    </TableCell>
                    <TableCell>
                      <Button variant="ghost" size="sm" onClick={() => setDetailId(revision.id)}>
                        Детали
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </QueryState>

      <RevisionDetailDialog
        revisionId={detailId}
        onOpenChange={(open) => {
          if (!open) setDetailId(null);
        }}
      />
      <CompareDialog
        state={compare}
        onOpenChange={(open) => {
          if (!open) setCompare(null);
        }}
      />
    </div>
  );
}

function AuditTab() {
  const events = useQuery(eventsQuery);
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Журнал безопасности: входы, смена пароля, изменения маршрутизации и серверов. Без секретов.
      </p>
      {events.isError ? (
        <Alert variant="warning">
          <AlertTriangle aria-hidden />
          <div>
            <AlertTitle>Журнал аудита недоступен</AlertTitle>
            <AlertDescription>
              Backend не отдал журнал событий: {errorMessage(events.error)}. Проверьте, что endpoint
              аудита реализован.
            </AlertDescription>
          </div>
        </Alert>
      ) : (
        <QueryState
          isLoading={events.isLoading}
          isError={false}
          onRetry={() => void events.refetch()}
          rows={3}
        >
          {(events.data ?? []).length === 0 ? (
            <p className="rounded-card border border-dashed border-border bg-card-alt/60 p-6 text-center text-sm text-muted-foreground">
              Событий пока нет.
            </p>
          ) : (
            <div className="overflow-hidden rounded-card border border-border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Время (UTC)</TableHead>
                    <TableHead>Событие</TableHead>
                    <TableHead>Админ</TableHead>
                    <TableHead>IP</TableHead>
                    <TableHead>Детали</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(events.data ?? []).map((event: AuditEvent) => (
                    <TableRow key={event.id}>
                      <TableCell className="whitespace-nowrap text-xs text-muted-foreground">
                        {formatDateTimeSeconds(event.ts)}
                      </TableCell>
                      <TableCell className="text-sm font-medium">
                        {AUDIT_KIND_LABELS[event.kind] ?? event.kind}
                      </TableCell>
                      <TableCell className="text-sm">{event.actor ?? "—"}</TableCell>
                      <TableCell className="font-mono text-xs text-muted-foreground">
                        {event.ip ?? "—"}
                      </TableCell>
                      <TableCell className="max-w-72 truncate text-xs text-muted-foreground" title={jsonPretty(event.payload_json ?? {})}>
                        {event.payload_json && Object.keys(event.payload_json).length > 0
                          ? JSON.stringify(event.payload_json)
                          : "—"}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
        </QueryState>
      )}
    </div>
  );
}


function BackupCard() {
  const { success, error: toastError } = useToast();
  const info = useQuery({ queryKey: ["backup", "info"], queryFn: api.backup.info });
  const [restorePayload, setRestorePayload] = useState<Record<string, unknown> | null>(null);
  const [restoreName, setRestoreName] = useState("");

  const exportMutation = useMutation({
    mutationFn: () => api.backup.export(),
    onSuccess: (payload) => {
      const stamp = new Date().toISOString().replace(/[:.]/g, "-");
      downloadFile(
        "vpn-panel-backup-" + stamp + ".json",
        JSON.stringify(payload, null, 2),
        "application/json;charset=utf-8",
      );
      success("Backup скачан", "Файл содержит настройки и зашифрованные секреты");
    },
    onError: (mutationError) => toastError("Не удалось создать backup", errorMessage(mutationError)),
  });

  const importMutation = useMutation({
    mutationFn: () => api.backup.import(restorePayload ?? {}),
    onSuccess: (result) => {
      setRestorePayload(null);
      setRestoreName("");
      success(
        "Backup восстановлен",
        "Серверов: " + result.counts.servers + ", клиентов: " + result.counts.clients +
          ", выходов: " + result.counts.exits + ". Войдите заново.",
      );
      window.setTimeout(() => window.location.reload(), 1500);
    },
    onError: (mutationError) => toastError("Не удалось восстановить backup", errorMessage(mutationError)),
  });

  function handleFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result)) as Record<string, unknown>;
        if (parsed.kind !== "vpn-panel-backup") {
          toastError("Это не backup панели", "Ожидается JSON, созданный кнопкой «Скачать backup»");
          return;
        }
        setRestorePayload(parsed);
        setRestoreName(file.name);
      } catch {
        toastError("Не удалось прочитать JSON", "Файл повреждён или выбран не тот файл");
      }
    };
    reader.readAsText(file);
  }

  const configured = info.data?.configured ?? false;

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Save className="size-4 text-muted-foreground" />
          Резервная копия
        </CardTitle>
        <CardDescription>
          Один JSON-файл со всеми настройками: серверы, выходы, сайты, клиенты, REALITY/SSH-секреты.
          Секреты зашифрованы парольной фразой из BACKUP_PASSPHRASE.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {!configured ? (
          <Alert variant="warning">
            <AlertTriangle aria-hidden />
            <div>
              <AlertTitle>BACKUP_PASSPHRASE не задан</AlertTitle>
              <AlertDescription>
                Добавьте BACKUP_PASSPHRASE (минимум 8 символов) в окружение панели и перезапустите её.
              </AlertDescription>
            </div>
          </Alert>
        ) : null}

        <div className="flex flex-wrap gap-2">
          <Button
            onClick={() => exportMutation.mutate()}
            disabled={!configured || exportMutation.isPending}
          >
            {exportMutation.isPending ? <Loader2 className="animate-spin" /> : <Download />}
            Скачать backup
          </Button>
          <Button variant="outline" asChild disabled={!configured || importMutation.isPending}>
            <label className="cursor-pointer">
              {importMutation.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
              Восстановить из backup
              <input type="file" accept="application/json,.json" className="hidden" onChange={handleFile} />
            </label>
          </Button>
        </div>

        <p className="text-xs text-muted-foreground">
          Восстановление заменит текущие серверы, выходы, правила, клиентов и профиль маршрутизации.
          Метрики и журнал аудита не входят в backup.
        </p>

        <Dialog open={restorePayload !== null} onOpenChange={(open) => { if (!open) setRestorePayload(null); }}>
          <DialogContent className="max-w-md">
            <DialogHeader>
              <DialogTitle>Восстановить из backup?</DialogTitle>
              <DialogDescription>
                Файл: {restoreName}. Текущие настройки будут заменены, сессия завершится — потребуется
                повторный вход.
              </DialogDescription>
            </DialogHeader>
            <Alert variant="destructive">
              <AlertTriangle aria-hidden />
              <div>
                <AlertTitle>Действие необратимо</AlertTitle>
                <AlertDescription>
                  Серверные конфиги будут пересобраны и применены на узлы. Секреты расшифруются
                  BACKUP_PASSPHRASE текущей панели.
                </AlertDescription>
              </div>
            </Alert>
            <DialogFooter>
              <Button variant="outline" onClick={() => setRestorePayload(null)}>
                Отмена
              </Button>
              <Button
                variant="destructive"
                onClick={() => importMutation.mutate()}
                disabled={importMutation.isPending}
              >
                {importMutation.isPending ? <Loader2 className="animate-spin" /> : null}
                Восстановить
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      </CardContent>
    </Card>
  );
}

export function SettingsPage() {
  const me = useQuery(meQuery);

  return (
    <div className="space-y-4">
      <PageHeader
        title="Настройки"
        description="Администратор, безопасность сессии, ревизии маршрутизации и журнал аудита."
      />

      {me.data?.weak_password ? (
        <Alert variant="warning">
          <AlertTriangle aria-hidden />
          <div>
            <AlertTitle>Слабый пароль</AlertTitle>
            <AlertDescription>
              Текущий пароль короче 12 символов. Смените его, чтобы убрать предупреждение с
              дашборда.
            </AlertDescription>
          </div>
        </Alert>
      ) : null}

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
        <PasswordCard />
        <SessionsCard />
        <CloudflareTokenCard />
        <ServiceCard />
      </div>

      <McpKeysCard />

      <BackupCard />

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ScrollText className="size-4 text-muted-foreground" />
            История и аудит
          </CardTitle>
          <CardDescription>
            Ревизии профиля маршрутизации и журнал действий администратора.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Tabs defaultValue="revisions">
            <TabsList>
              <TabsTrigger value="revisions">Ревизии маршрутизации</TabsTrigger>
              <TabsTrigger value="audit">Журнал аудита</TabsTrigger>
            </TabsList>
            <TabsContent value="revisions">
              <RevisionsTab />
            </TabsContent>
            <TabsContent value="audit">
              <AuditTab />
            </TabsContent>
          </Tabs>
        </CardContent>
      </Card>
    </div>
  );
}
