import { useMutation } from "@tanstack/react-query";
import { CircleAlert, ExternalLink, Plug, TriangleAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { Spinner } from "@/components/ui/spinner";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { CloudflareConnectorCommandKind, CloudflareTunnel } from "@/lib/api-types";

const COMMAND_TABS: { value: CloudflareConnectorCommandKind; label: string }[] = [
  { value: "docker", label: "Docker" },
  { value: "docker_compose", label: "Compose" },
  { value: "linux_systemd", label: "Linux" },
  { value: "windows", label: "Windows" },
  { value: "macos", label: "macOS" },
];

interface TunnelConnectorDialogProps {
  tunnel: CloudflareTunnel | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/**
 * Запуск коннектора туннеля на любой машине: готовые команды по платформам.
 * Токен живёт только в состоянии mutation этого диалога и стирается при закрытии.
 */
export function TunnelConnectorDialog({ tunnel, open, onOpenChange }: TunnelConnectorDialogProps) {
  const [tab, setTab] = useState<CloudflareConnectorCommandKind>("docker");

  const command = useMutation({
    mutationFn: (tunnelId: number) => api.cloudflareTunnels.connectorCommand(tunnelId),
  });
  const { mutate: requestCommand, reset: resetCommand } = command;

  const supported = tunnel?.config_src === "cloudflare";

  useEffect(() => {
    if (!open) {
      resetCommand();
      return;
    }
    setTab("docker");
    // Токен запрашивается один раз на открытие и в query-кеш не попадает.
    if (tunnel && tunnel.config_src === "cloudflare") requestCommand(tunnel.id);
  }, [open, tunnel?.id, tunnel?.config_src, requestCommand, resetCommand]);

  const data = command.data;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) resetCommand();
        onOpenChange(next);
      }}
    >
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
              <Plug className="size-4.5" aria-hidden />
            </span>
            Подключить коннектор
          </DialogTitle>
          <DialogDescription>
            Коннектор держит исходящее соединение с Cloudflare и передаёт запросы с адреса
            туннеля в приложение. Запустите его на машине, где приложение работает.
          </DialogDescription>
        </DialogHeader>

        {!supported ? (
          <Alert variant="warning">
            <TriangleAlert aria-hidden />
            <AlertTitle>Туннель создан по старой схеме</AlertTitle>
            <AlertDescription className="space-y-2">
              <p>
                Такой туннель работает только на сервере панели: cloudflared запущен на узле, а
                команды для своего компьютера доступны лишь у туннелей, управляемых из Cloudflare.
              </p>
              <p>Пересоздайте туннель — после этого его можно запускать где угодно.</p>
            </AlertDescription>
          </Alert>
        ) : command.isPending || (!data && !command.isError) ? (
          <div
            className="flex items-center gap-2 py-6 text-sm text-muted-foreground"
            aria-live="polite"
          >
            <Spinner />
            Получаем токен и команды из Cloudflare…
          </div>
        ) : command.isError ? (
          <Alert variant="destructive">
            <CircleAlert aria-hidden />
            <AlertTitle>Не удалось получить команду коннектора</AlertTitle>
            <AlertDescription className="space-y-2">
              <p>{errorMessage(command.error)}</p>
              <p>Пересоздайте туннель, если он остался от старой схемы, или проверьте токен Cloudflare.</p>
            </AlertDescription>
          </Alert>
        ) : data ? (
          <div className="space-y-4">
            <div className="space-y-1 rounded-[14px] border border-border bg-card-alt p-4 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-muted-foreground">Адрес:</span>
                {tunnel?.url ? (
                  <a
                    href={tunnel.url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 text-primary hover:underline"
                  >
                    {data.hostname ?? tunnel.hostname}
                    <ExternalLink className="size-3.5" aria-hidden />
                  </a>
                ) : (
                  <span>{data.hostname ?? "—"}</span>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-muted-foreground">Приложение:</span>
                <code className="break-all text-xs">{data.origin_url}</code>
              </div>
            </div>

            <Alert variant="warning">
              <TriangleAlert aria-hidden />
              <AlertTitle>Токен — секрет</AlertTitle>
              <AlertDescription>
                Показывается только сейчас и даёт доступ к туннелю: не публикуйте его и не храните
                в репозитории. Если токен утёк — пересоздайте туннель.
              </AlertDescription>
            </Alert>

            <div className="space-y-1">
              <p className="text-xs text-muted-foreground">Токен коннектора</p>
              <div className="flex flex-wrap items-center gap-2">
                <code className="min-w-0 flex-1 break-all rounded-[14px] border border-border bg-card-alt p-3 text-xs">
                  {data.token}
                </code>
                <CopyButton value={data.token} size="sm" />
              </div>
            </div>

            <Tabs
              value={tab}
              onValueChange={(value) => setTab(value as CloudflareConnectorCommandKind)}
            >
              <TabsList className="flex w-full">
                {COMMAND_TABS.map((item) => (
                  <TabsTrigger key={item.value} value={item.value}>
                    {item.label}
                  </TabsTrigger>
                ))}
              </TabsList>

              {COMMAND_TABS.map((item) => (
                <TabsContent key={item.value} value={item.value} className="space-y-2">
                  <pre className="max-h-52 overflow-auto rounded-[14px] border border-border bg-card-alt p-3 text-xs whitespace-pre-wrap break-all">
                    {data.commands[item.value]}
                  </pre>
                  <CopyButton value={data.commands[item.value]} label="Копировать команду" />
                </TabsContent>
              ))}
            </Tabs>

            {data.notes.length > 0 ? (
              <ul className="space-y-1 text-xs text-muted-foreground">
                {data.notes.map((note) => (
                  <li key={note} className="flex gap-1.5">
                    <span aria-hidden>•</span>
                    <span>{note}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : null}

        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
            Закрыть
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
