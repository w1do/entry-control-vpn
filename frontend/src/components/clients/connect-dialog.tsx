import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertCircle, Download, Loader2, QrCode, ServerOff, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { QRCodeSVG } from "qrcode.react";
import { StatusBadge, type StatusTone } from "@/components/domain/status-badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { CopyButton } from "@/components/ui/copy-button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { Client, ConnectionVariant } from "@/lib/api-types";
import { serversQuery } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { downloadFile, regionLabel } from "@/lib/utils";

interface ConnectDialogProps {
  client: Client | null;
  onOpenChange: (open: boolean) => void;
}

const EXIT_HEALTH_TONES: Record<string, StatusTone> = {
  up: "success",
  down: "destructive",
  unknown: "muted",
};

export function ConnectDialog({ client, onOpenChange }: ConnectDialogProps) {
  const { success, error: toastError } = useToast();
  const [tab, setTab] = useState<"profiles" | "smart">("profiles");
  const [serverId, setServerId] = useState<string>("");
  const servers = useQuery({ ...serversQuery, enabled: Boolean(client) });

  useEffect(() => {
    if (!client) return;
    setServerId(
      client.group_entry_server_id ? String(client.group_entry_server_id) : "",
    );
  }, [client?.id, client?.group_entry_server_id]);

  const allEntryServers = (servers.data ?? []).filter(
    (server) => server.roles === "entry" || server.roles === "both",
  );
  const entryServers = client?.group_entry_server_id
    ? allEntryServers.filter((server) => server.id === client.group_entry_server_id)
    : allEntryServers;
  const activeServerId = serverId || (entryServers[0] ? String(entryServers[0].id) : "");
  const activeServer = entryServers.find((server) => String(server.id) === activeServerId);

  const connection = useQuery({
    queryKey: ["clients", client?.id ?? 0, "connection", activeServerId],
    queryFn: () => api.clients.connection(client!.id, Number(activeServerId)),
    enabled: Boolean(client) && Boolean(activeServerId),
    retry: false,
  });

  const variants = useMemo(() => {
    const list = [...(connection.data?.variants ?? [])];
    return list.sort((a, b) => {
      const byRecommended = Number(Boolean(b.recommended)) - Number(Boolean(a.recommended));
      if (byRecommended !== 0) return byRecommended;
      return Number(b.healthy !== false) - Number(a.healthy !== false);
    });
  }, [connection.data]);
  const subscriptionUrl = connection.data?.smart?.subscription_url ?? "";
  const effectiveVariant = variants.find(
    (item) => item.id === connection.data?.effective_variant,
  );
  const preferredVariant = variants.find(
    (item) => item.id === connection.data?.preferred_variant,
  );
  const portFallback =
    Boolean(connection.data) &&
    connection.data?.preferred_variant !== connection.data?.effective_variant;

  const downloadProfile = useMutation({
    mutationFn: async () => {
      if (!client) throw new Error("Клиент не выбран");
      const profile = await api.clients.profile(client.id, "smart");
      const content = typeof profile === "string" ? profile : JSON.stringify(profile, null, 2);
      downloadFile(
        client.name + "-profile-smart.json",
        content,
        "application/json;charset=utf-8",
      );
    },
    onSuccess: () => success("Умный профиль скачан"),
    onError: (mutationError) => toastError("Не удалось скачать профиль", errorMessage(mutationError)),
  });

  const downloadSmartQr = useMutation({
    mutationFn: async () => {
      if (!client) throw new Error("Клиент не выбран");
      return api.clients.qrSvgText(
        client.id,
        "smart",
        activeServerId ? Number(activeServerId) : undefined,
      );
    },
    onSuccess: (svg) => {
      if (!client) return;
      downloadFile(client.name + "-smart-qr.svg", svg, "image/svg+xml;charset=utf-8");
      success("QR умного профиля скачан");
    },
    onError: (mutationError) => toastError("Не удалось скачать QR", errorMessage(mutationError)),
  });

  return (
    <Dialog open={client !== null} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-3xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <QrCode className="size-5 text-muted-foreground" aria-hidden />
            Подключение клиента «{client?.name}»
          </DialogTitle>
          <DialogDescription>
            Полный туннель VLESS направляет весь трафик через entry-узел. Умный профиль RU-bypass
            открывает российские сайты напрямую с устройства. Выберите режим и отсканируйте QR.
          </DialogDescription>
        </DialogHeader>

        {client && !client.enabled ? (
          <Alert variant="warning">
            <AlertCircle aria-hidden />
            <div>
              <AlertTitle>Клиент отключён</AlertTitle>
              <AlertDescription>
                Пока клиент выключен, подключения отклоняются. Включите его в карточке клиента.
              </AlertDescription>
            </div>
          </Alert>
        ) : null}

        {entryServers.length === 0 ? (
          <Alert variant="destructive">
            <ServerOff aria-hidden />
            <div>
              <AlertTitle>Нет entry-узлов</AlertTitle>
              <AlertDescription>
                Подключение доступно только для серверов с ролью entry или both. Узлы с ролью exit
                не принимают клиентские подключения.
              </AlertDescription>
            </div>
          </Alert>
        ) : (
          <>
            <div className="space-y-1.5">
              <p className="text-sm font-medium">Entry-узел</p>
              {client?.group_name ? (
                <p className="text-xs text-muted-foreground">
                  Папка «{client.group_name}»: entry и выходы заданы группой настроек.
                </p>
              ) : null}
              <Select value={activeServerId} onValueChange={setServerId}>
                <SelectTrigger aria-label="Entry-узел для подключения">
                  <SelectValue placeholder="Выберите entry-узел" />
                </SelectTrigger>
                <SelectContent>
                  {entryServers.map((server) => (
                    <SelectItem key={server.id} value={String(server.id)}>
                      {server.name} · {regionLabel(server.region)} · {server.host}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted-foreground">
                Доступны только entry-узлы: узлы с ролью exit клиентские подключения не принимают.
              </p>
              {activeServer && activeServer.status !== "online" ? (
                <p className="flex items-center gap-1.5 text-xs text-warning">
                  <TriangleAlert className="size-3.5" aria-hidden />
                  Узел «{activeServer.name}» сейчас не в статусе online — подключение может не работать.
                </p>
              ) : null}
            </div>

            {portFallback && effectiveVariant ? (
              <Alert variant="warning">
                <TriangleAlert aria-hidden />
                <div>
                  <AlertTitle>Основной порт не отвечает</AlertTitle>
                  <AlertDescription>
                    {preferredVariant
                      ? preferredVariant.label + " (" + preferredVariant.port + "/tcp)"
                      : "Основной профиль"}{" "}
                    недоступен с панели — клиенту выдаётся{" "}
                    {effectiveVariant.label + " (" + effectiveVariant.port + "/tcp)"}. Состояние портов —
                    на странице узла.
                  </AlertDescription>
                </div>
              </Alert>
            ) : null}

            <div className="flex flex-wrap items-center gap-2 rounded-card border border-border bg-card-alt px-4 py-3 text-sm">
              <span className="text-muted-foreground">Выход трафика:</span>
              {(connection.data?.default_exits ?? []).length > 0 ? (
                (connection.data?.default_exits ?? []).map((exit) => (
                  <StatusBadge key={exit.id} tone={EXIT_HEALTH_TONES[exit.health] ?? "muted"}>
                    {exit.label} · {regionLabel(exit.region)} · {exit.health}
                  </StatusBadge>
                ))
              ) : (
                <span className="text-muted-foreground">не настроен</span>
              )}
            </div>

            <Tabs value={tab} onValueChange={(value) => setTab(value as "profiles" | "smart")}>
              <TabsList className="grid h-auto w-full grid-cols-2 gap-1">
                <TabsTrigger
                  value="profiles"
                  className="h-auto whitespace-normal px-2 py-2 text-center text-xs leading-tight sm:px-3.5 sm:py-1.5 sm:text-sm"
                >
                  Полный туннель VLESS
                </TabsTrigger>
                <TabsTrigger
                  value="smart"
                  className="h-auto whitespace-normal px-2 py-2 text-center text-xs leading-tight sm:px-3.5 sm:py-1.5 sm:text-sm"
                >
                  Умный профиль RU-bypass
                </TabsTrigger>
              </TabsList>

              <TabsContent value="profiles" className="space-y-3">
                <p className="text-xs text-muted-foreground">
                  Выберите транспорт, который поддерживает ваш клиент. Для Incy начните с XHTTP или
                  gRPC; для sing-box и Hiddify — с TCP + Vision.
                </p>
                {connection.isLoading ? (
                  <div className="flex items-center justify-center py-10">
                    <Spinner className="size-6" />
                  </div>
                ) : connection.isError ? (
                  <Alert variant="destructive">
                    <AlertCircle aria-hidden />
                    <div>
                      <AlertTitle>Не удалось получить профили</AlertTitle>
                      <AlertDescription>{errorMessage(connection.error)}</AlertDescription>
                    </div>
                  </Alert>
                ) : variants.length === 0 ? (
                  <p className="text-sm text-muted-foreground">Нет доступных профилей.</p>
                ) : (
                  <div className="grid gap-3 sm:grid-cols-2">
                    {client
                      ? variants.map((variant) => (
                          <VariantCard
                            key={variant.id}
                            variant={variant}
                            clientId={client.id}
                            clientName={client.name}
                            serverId={activeServerId ? Number(activeServerId) : undefined}
                          />
                        ))
                      : null}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="smart" className="space-y-3">
                <Alert variant="info">
                  <div>
                    <AlertTitle>Российские сайты — напрямую</AlertTitle>
                    <AlertDescription>
                      Профиль применяет <code>geosite:category-ru</code> и{" "}
                      <code>geoip:ru → direct</code> на устройстве: российские сайты не заходят в
                      туннель.
                    </AlertDescription>
                  </div>
                </Alert>

                {subscriptionUrl ? (
                  <>
                    <div className="flex justify-center">
                      <div className="rounded-card bg-white p-4">
                        <QRCodeSVG value={subscriptionUrl} size={208} level="M" marginSize={1} />
                      </div>
                    </div>
                    <div className="space-y-1">
                      <p className="text-xs text-muted-foreground">URL подписки</p>
                      <code className="block break-all rounded-[14px] border border-border bg-card-alt p-2.5 text-xs">
                        {subscriptionUrl}
                      </code>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <CopyButton value={subscriptionUrl} label="Копировать URL подписки" />
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => downloadProfile.mutate()}
                        disabled={downloadProfile.isPending}
                      >
                        {downloadProfile.isPending ? <Loader2 className="animate-spin" /> : <Download />}
                        Скачать .json
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => downloadSmartQr.mutate()}
                        disabled={downloadSmartQr.isPending}
                      >
                        {downloadSmartQr.isPending ? <Loader2 className="animate-spin" /> : <Download />}
                        Скачать .svg
                      </Button>
                    </div>
                  </>
                ) : (
                  <p className="text-sm text-muted-foreground">URL подписки недоступен.</p>
                )}
              </TabsContent>
            </Tabs>
          </>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <StatusBadge tone="muted" dot={false}>
            UUID {client?.uuid.slice(0, 8)}…
          </StatusBadge>
          <StatusBadge tone="muted" dot={false}>
            {client?.email_tag}
          </StatusBadge>
        </div>
      </DialogContent>
    </Dialog>
  );
}

interface VariantCardProps {
  variant: ConnectionVariant;
  clientId: number;
  clientName: string;
  serverId?: number;
}

function VariantCard({ variant, clientId, clientName, serverId }: VariantCardProps) {
  const { success, error: toastError } = useToast();

  const downloadSvg = useMutation({
    mutationFn: () => api.clients.qrSvgText(clientId, "vless", serverId, variant.id),
    onSuccess: (svg) => {
      downloadFile(`${clientName}-${variant.id}.svg`, svg, "image/svg+xml;charset=utf-8");
      success("QR скачан");
    },
    onError: (mutationError) => toastError("Не удалось скачать QR", errorMessage(mutationError)),
  });

  return (
    <div className="flex flex-col gap-3 rounded-card border border-border bg-card-alt p-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-sm font-semibold">{variant.label}</p>
          <p className="text-xs text-muted-foreground">{variant.description}</p>
        </div>
        <div className="flex flex-col items-end gap-1">
          <StatusBadge tone="muted" dot={false}>
            {variant.port}/tcp
          </StatusBadge>
          {variant.recommended ? <StatusBadge tone="success">Рекомендуется</StatusBadge> : null}
          {variant.healthy === false ? (
            <StatusBadge tone="destructive">Порт недоступен</StatusBadge>
          ) : null}
        </div>
      </div>

      <div className="flex justify-center py-1">
        <div className="rounded-[14px] bg-white p-2">
          <QRCodeSVG value={variant.url} size={168} level="M" marginSize={1} />
        </div>
      </div>

      <code className="max-h-24 overflow-auto break-all rounded-[14px] border border-border bg-card p-2.5 text-xs">
        {variant.url}
      </code>

      <div className="flex flex-wrap gap-1.5">
        <CopyButton value={variant.url} label="Копировать ссылку" />
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => downloadSvg.mutate()}
          disabled={downloadSvg.isPending}
        >
          {downloadSvg.isPending ? <Loader2 className="animate-spin" /> : <Download />}
          Скачать .svg
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() =>
            downloadFile(
              clientName + "-" + variant.id + ".json",
              JSON.stringify({ url: variant.url }, null, 2),
              "application/json;charset=utf-8",
            )
          }
        >
          <Download />
          Скачать .json
        </Button>
      </div>
    </div>
  );
}
