import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, CircleAlert, CloudUpload, Loader2, TriangleAlert } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { JobProgress } from "@/components/common/job-progress";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { CloudflareTunnel, CloudflareTunnelKind } from "@/lib/api-types";
import {
  cloudflarePortProbeQuery,
  cloudflarePortsQuery,
  queryKeys,
  serversQuery,
} from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { cn, regionLabel } from "@/lib/utils";

const MIN_PORT = 1024;
const MAX_PORT = 65535;

/** Порт приложения на чужой машине не ограничен системным диапазоном узла. */
const MIN_EXTERNAL_PORT = 1;

function jobResultUrl(result: unknown): string | null {
  if (!result || typeof result !== "object") return null;
  const url = (result as { url?: unknown }).url;
  return typeof url === "string" && url ? url : null;
}

function jobResultWarning(result: unknown): string | null {
  if (!result || typeof result !== "object") return null;
  const record = result as { status?: unknown; warning?: unknown };
  if (record.status !== "degraded") return null;
  return typeof record.warning === "string" && record.warning
    ? record.warning
    : "Адрес создан, но не отвечает — запустите приложение на выбранном порту";
}

interface TunnelCreateDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** External-туннель после создания сразу просит запустить коннектор. */
  onConnectorRequest?: (tunnelId: number) => void;
}

/**
 * Мастер создания туннеля: где работает приложение (сервер панели или любая машина),
 * имя, порт, origin и прогресс задачи.
 */
export function TunnelCreateDialog({
  open,
  onOpenChange,
  onConnectorRequest,
}: TunnelCreateDialogProps) {
  const queryClient = useQueryClient();
  const { success } = useToast();
  const servers = useQuery(serversQuery);
  const [kind, setKind] = useState<CloudflareTunnelKind>("server");
  const [name, setName] = useState("");
  const [serverId, setServerId] = useState("");
  const [port, setPort] = useState("");
  const [origin, setOrigin] = useState("");
  const [originEdited, setOriginEdited] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [nameError, setNameError] = useState<string | null>(null);
  const [portError, setPortError] = useState<string | null>(null);
  const [originError, setOriginError] = useState<string | null>(null);
  const [jobId, setJobId] = useState<number | null>(null);
  const [createdTunnel, setCreatedTunnel] = useState<CloudflareTunnel | null>(null);
  const [createdUrl, setCreatedUrl] = useState<string | null>(null);
  const [createdWarning, setCreatedWarning] = useState<string | null>(null);
  const [probePort, setProbePort] = useState<number | null>(null);

  useEffect(() => {
    if (!open) return;
    setKind("server");
    setName("");
    setServerId("");
    setPort("");
    setOrigin("");
    setOriginEdited(false);
    setError(null);
    setNameError(null);
    setPortError(null);
    setOriginError(null);
    setJobId(null);
    setCreatedTunnel(null);
    setCreatedUrl(null);
    setCreatedWarning(null);
    setProbePort(null);
  }, [open]);

  const panelServerId = kind === "server" && serverId ? Number(serverId) : null;
  const ports = useQuery(cloudflarePortsQuery(panelServerId));
  const numericPort = Number(port);
  const portInRange =
    port.trim() !== "" &&
    Number.isInteger(numericPort) &&
    numericPort >= (kind === "server" ? MIN_PORT : MIN_EXTERNAL_PORT) &&
    numericPort <= MAX_PORT;

  // Адрес приложения: http://localhost:<порт> по умолчанию, пока оператор не отредактировал.
  const originValue = originEdited
    ? origin
    : portInRange
      ? `http://localhost:${numericPort}`
      : "";

  // Проверка порта по SSH с задержкой: не дёргаем узел на каждое нажатие.
  useEffect(() => {
    if (panelServerId === null || !portInRange) {
      setProbePort(null);
      return;
    }
    const timer = window.setTimeout(() => setProbePort(numericPort), 600);
    return () => window.clearTimeout(timer);
  }, [numericPort, panelServerId, portInRange]);

  const portProbe = useQuery(cloudflarePortProbeQuery(panelServerId, probePort));
  const availableServers = (servers.data ?? []).filter(
    (server) => server.status !== "delete_pending",
  );

  const refreshList = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.cloudflareTunnels });
  };

  const create = useMutation({
    mutationFn: () =>
      api.cloudflareTunnels.create({
        name: name.trim(),
        port: Number(port),
        server_id: kind === "server" ? Number(serverId) : null,
        origin_url: kind === "external" ? originValue.trim() || undefined : undefined,
      }),
    onSuccess: (response) => {
      setJobId(response.job_id);
      setCreatedTunnel(response.tunnel);
      refreshList();
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  const creating = jobId !== null;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setNameError(null);
    setPortError(null);
    setOriginError(null);
    let invalid = false;
    if (!name.trim()) {
      setNameError("Укажите имя туннеля");
      invalid = true;
    } else if (name.trim().length > 128) {
      setNameError("Имя туннеля длиннее 128 символов");
      invalid = true;
    }
    if (kind === "server" && !serverId) {
      setError("Выберите сервер для туннеля");
      invalid = true;
    }
    const portNumber = Number(port);
    const minPort = kind === "server" ? MIN_PORT : MIN_EXTERNAL_PORT;
    if (!port.trim() || !Number.isInteger(portNumber)) {
      setPortError("Введите целый номер порта");
      invalid = true;
    } else if (portNumber < minPort || portNumber > MAX_PORT) {
      setPortError(
        kind === "server"
          ? `Порт должен быть в диапазоне ${MIN_PORT}–${MAX_PORT}`
          : `Порт должен быть в диапазоне ${MIN_EXTERNAL_PORT}–${MAX_PORT}`,
      );
      invalid = true;
    }
    const trimmedOrigin = originValue.trim();
    if (kind === "external" && trimmedOrigin) {
      let validOrigin = false;
      try {
        const parsed = new URL(trimmedOrigin);
        validOrigin =
          (parsed.protocol === "http:" || parsed.protocol === "https:") && Boolean(parsed.host);
      } catch {
        validOrigin = false;
      }
      if (!validOrigin) {
        setOriginError("Адрес должен быть http:// или https://, например http://localhost:8080");
        invalid = true;
      }
    }
    if (invalid) return;
    create.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
              <CloudUpload className="size-4.5" aria-hidden />
            </span>
            Новый туннель
          </DialogTitle>
          <DialogDescription>
            Панель создаст туннель и DNS-маршрут в Cloudflare и вернёт постоянный HTTPS-адрес.
            Приложение станет доступно из интернета — не публикуйте админ-панели.
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <div className="space-y-2">
            <p className="text-sm font-medium">Где работает приложение</p>
            <Tabs
              value={kind}
              onValueChange={(value) => {
                setKind(value as CloudflareTunnelKind);
                setError(null);
                setPortError(null);
                setOriginError(null);
              }}
            >
              <TabsList className="grid h-auto w-full grid-cols-2 gap-1">
                <TabsTrigger
                  value="server"
                  disabled={creating}
                  className="h-auto whitespace-normal px-2 py-2 text-center text-xs leading-tight sm:px-3.5 sm:py-1.5 sm:text-sm"
                >
                  На сервере панели
                </TabsTrigger>
                <TabsTrigger
                  value="external"
                  disabled={creating}
                  className="h-auto whitespace-normal px-2 py-2 text-center text-xs leading-tight sm:px-3.5 sm:py-1.5 sm:text-sm"
                >
                  На моём компьютере или другой машине
                </TabsTrigger>
              </TabsList>
            </Tabs>
            <p className="text-xs text-muted-foreground">
              {kind === "server"
                ? "Панель по SSH установит cloudflared на выбранный сервер и запустит его по токену."
                : "Туннель без сервера панели: после создания панель покажет команду запуска коннектора для вашего компьютера или любой машины."}
            </p>
          </div>

          <div className="grid gap-4 sm:grid-cols-2">
            <FormField
              label="Имя туннеля"
              htmlFor="tunnel-name"
              required
              error={nameError}
              hint="Например: Ассистент или Telegram-бот"
            >
              <Input
                id="tunnel-name"
                value={name}
                maxLength={128}
                autoComplete="off"
                disabled={creating}
                placeholder="Ассистент"
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>

            {kind === "server" ? (
              <FormField label="Сервер" required>
                <Select
                  value={serverId}
                  disabled={creating || availableServers.length === 0}
                  onValueChange={(value) => {
                    setServerId(value);
                    setPort("");
                    setPortError(null);
                  }}
                >
                  <SelectTrigger aria-label="Сервер для туннеля">
                    <SelectValue placeholder="Выберите сервер" />
                  </SelectTrigger>
                  <SelectContent>
                    {availableServers.length === 0 ? (
                      <div className="px-2 py-3 text-sm text-muted-foreground">
                        Нет доступных серверов — добавьте сервер на странице «Серверы».
                      </div>
                    ) : (
                      availableServers.map((server) => (
                        <SelectItem key={server.id} value={String(server.id)}>
                          {server.name} · {regionLabel(server.region)}
                        </SelectItem>
                      ))
                    )}
                  </SelectContent>
                </Select>
              </FormField>
            ) : null}
          </div>

          {kind === "server" ? (
            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <p className="text-sm font-medium">Слушающие порты</p>
                {ports.data ? (
                  <Badge variant="muted">
                    {ports.data.ports.length} найдено
                    {ports.data.filtered > 0 ? ` · ${ports.data.filtered} системных скрыто` : ""}
                  </Badge>
                ) : null}
              </div>

              {!serverId ? (
                <p className="text-sm text-muted-foreground">
                  Выберите сервер — панель определит слушающие порты по SSH.
                </p>
              ) : null}

              {serverId && ports.isLoading ? (
                <div
                  className="flex items-center gap-2 text-sm text-muted-foreground"
                  aria-live="polite"
                >
                  <Spinner />
                  Опрашиваем порты сервера…
                </div>
              ) : null}

              {ports.isError ? (
                <Alert variant="warning">
                  <CircleAlert aria-hidden />
                  <AlertDescription className="space-y-1">
                    <p>Не удалось получить список портов: {errorMessage(ports.error)}</p>
                    <p>Введите порт вручную.</p>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => void ports.refetch()}
                    >
                      Повторить
                    </Button>
                  </AlertDescription>
                </Alert>
              ) : null}

              {ports.data && ports.data.ports.length > 0 ? (
                <div className="max-h-56 overflow-y-auto rounded-[14px] border border-border bg-card-alt">
                  {ports.data.ports.map((item) => {
                    const selected = port === String(item.port);
                    return (
                      <button
                        key={item.port}
                        type="button"
                        disabled={creating}
                        onClick={() => {
                          setPort(String(item.port));
                          setPortError(null);
                        }}
                        className={cn(
                          "flex w-full items-center gap-3 border-b px-3 py-2 text-left text-sm last:border-b-0",
                          selected ? "bg-primary/5 ring-1 ring-inset ring-primary" : "hover:bg-accent",
                        )}
                      >
                        <Badge variant={selected ? "default" : "outline"}>{item.port}</Badge>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate font-medium">
                            {item.process || "процесс не определён"}
                          </span>
                          <span className="block truncate text-xs text-muted-foreground">
                            {item.address}
                          </span>
                        </span>
                        {selected ? <Check className="size-4 text-primary" aria-hidden /> : null}
                      </button>
                    );
                  })}
                </div>
              ) : null}

              {ports.data?.warnings.map((warning) => (
                <Alert key={warning} variant="warning">
                  <TriangleAlert aria-hidden />
                  <AlertDescription>{warning}</AlertDescription>
                </Alert>
              ))}
            </div>
          ) : null}

          <div className="space-y-2">
            <FormField
              label="Порт"
              htmlFor="tunnel-port"
              required
              error={portError}
              hint={
                kind === "server"
                  ? `${MIN_PORT}–${MAX_PORT}; можно ввести вручную, если нужного порта нет в списке`
                  : `${MIN_EXTERNAL_PORT}–${MAX_PORT}; порт, на котором приложение слушает на вашей машине`
              }
            >
              <Input
                id="tunnel-port"
                inputMode="numeric"
                value={port}
                disabled={creating}
                placeholder="8080"
                onChange={(event) => setPort(event.target.value)}
              />
            </FormField>

            {kind === "external" ? (
              <FormField
                label="Адрес приложения"
                htmlFor="tunnel-origin"
                error={originError}
                hint="Куда cloudflared передаёт запрос. Приложение в Docker Desktop (Windows/macOS) доступно как http://host.docker.internal:<порт> — --network host там не работает."
              >
                <Input
                  id="tunnel-origin"
                  value={originValue}
                  autoComplete="off"
                  disabled={creating}
                  placeholder="http://localhost:8080"
                  onChange={(event) => {
                    setOriginEdited(true);
                    setOrigin(event.target.value);
                  }}
                />
              </FormField>
            ) : null}

            {portProbe.isFetching ? (
              <p
                className="flex items-center gap-2 text-sm text-muted-foreground"
                aria-live="polite"
              >
                <Spinner />
                Проверяем порт {probePort ?? ""} по HTTP…
              </p>
            ) : null}

            {portProbe.data && !portProbe.data.reachable ? (
              <Alert variant="warning">
                <TriangleAlert aria-hidden />
                <AlertDescription>
                  {portProbe.data.warnings[0] ??
                    `Порт ${portProbe.data.port} не отвечает по HTTP — адрес вернёт 502, пока приложение не запущено`}
                </AlertDescription>
              </Alert>
            ) : null}
          </div>

          {error ? (
            <Alert variant="destructive">
              <CircleAlert aria-hidden />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}

          {jobId ? (
            <JobProgress
              jobId={jobId}
              title="Создание туннеля"
              successLabel="Туннель создан"
              errorTitle="Не удалось создать туннель"
              onDone={(result) => {
                setCreatedUrl(jobResultUrl(result));
                setCreatedWarning(jobResultWarning(result));
                refreshList();
                success("Туннель создан");
                // External-туннель без коннектора не заработает: сразу показываем команды.
                if (createdTunnel?.kind === "external") {
                  const tunnelId = createdTunnel.id;
                  onOpenChange(false);
                  onConnectorRequest?.(tunnelId);
                }
              }}
              onError={() => refreshList()}
            />
          ) : null}

          {createdWarning ? (
            <Alert variant="warning">
              <TriangleAlert aria-hidden />
              <AlertDescription className="space-y-1">
                <p>{createdWarning}</p>
                <p>Статус туннеля — «Не отвечает»; после запуска приложения нажмите «Проверить».</p>
              </AlertDescription>
            </Alert>
          ) : null}

          {createdUrl ? (
            <div className="flex flex-wrap items-center gap-2 rounded-[14px] border border-success/40 bg-success/10 p-4 text-sm">
              <span className="font-medium">Адрес:</span>
              <a
                href={createdUrl}
                target="_blank"
                rel="noreferrer"
                className="break-all text-primary hover:underline"
              >
                {createdUrl}
              </a>
              <CopyButton value={createdUrl} size="sm" className="ml-auto" />
            </div>
          ) : null}

          <DialogFooter>
            {creating ? (
              <Button type="button" onClick={() => onOpenChange(false)}>
                Готово
              </Button>
            ) : (
              <>
                <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                  Отмена
                </Button>
                <Button type="submit" disabled={create.isPending}>
                  {create.isPending ? <Loader2 className="animate-spin" /> : <CloudUpload />}
                  Создать туннель
                </Button>
              </>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
