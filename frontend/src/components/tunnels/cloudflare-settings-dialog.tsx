import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, KeyRound, Loader2, Save, ShieldCheck } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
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
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import { cloudflareSettingsQuery, queryKeys } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { formatRelative } from "@/lib/utils";

interface CloudflareSettingsDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/** Настройки API-токена Cloudflare: ввод, маскированный вывод и проверка подключения. */
export function CloudflareSettingsDialog({ open, onOpenChange }: CloudflareSettingsDialogProps) {
  const queryClient = useQueryClient();
  const { success } = useToast();
  const settings = useQuery(cloudflareSettingsQuery);
  const [token, setToken] = useState("");
  const [zoneId, setZoneId] = useState("");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setToken("");
    setZoneId("");
    setError(null);
  }, [open]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.cloudflareSettings });
  };

  const save = useMutation({
    mutationFn: () =>
      api.cloudflareTunnels.saveSettings({
        ...(token.trim() ? { api_token: token.trim() } : {}),
        ...(zoneId.trim() ? { zone_id: zoneId.trim() } : {}),
      }),
    onSuccess: () => {
      success("Токен Cloudflare сохранён", "Создание туннелей разблокировано");
      invalidate();
      onOpenChange(false);
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  const check = useMutation({
    mutationFn: () => api.cloudflareTunnels.checkSettings(),
    onSuccess: () => {
      success("Подключение в порядке", "Cloudflare принял сохранённый токен");
      invalidate();
    },
    onError: (mutationError) => {
      setError(errorMessage(mutationError));
      invalidate();
    },
  });

  const current = settings.data;
  const configured = Boolean(current?.configured);
  const busy = save.isPending || check.isPending || settings.isLoading;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!configured && !token.trim()) {
      setError("Укажите API-токен Cloudflare");
      return;
    }
    save.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
              <KeyRound className="size-4.5" aria-hidden />
            </span>
            Cloudflare API-токен
          </DialogTitle>
          <DialogDescription>
            Токен с правами на Tunnel и DNS. Хранится зашифрованным и показывается только маской;
            при сохранении панель проверяет его через Cloudflare API.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          {settings.isError ? (
            <Alert variant="destructive">
              <CircleAlert aria-hidden />
              <AlertDescription>
                Не удалось загрузить настройки: {errorMessage(settings.error)}
              </AlertDescription>
            </Alert>
          ) : null}

          <div className="space-y-2 rounded-card border border-border bg-card-alt p-4 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={configured ? "success" : "muted"}>
                {configured ? "Токен сохранён" : "Токен не задан"}
              </Badge>
              {current?.api_token_masked ? (
                <span className="font-mono text-xs text-muted-foreground">
                  {current.api_token_masked}
                </span>
              ) : null}
              {current?.token_valid === false ? (
                <Badge variant="destructive">Отклонён Cloudflare</Badge>
              ) : null}
            </div>
            <div className="grid gap-1 text-xs text-muted-foreground">
              <span>
                Зона DNS:{" "}
                <span className="text-foreground">{current?.zone_name ?? "не определена"}</span>
              </span>
              <span>
                Последняя проверка:{" "}
                <span className="text-foreground">
                  {current?.last_checked_at ? formatRelative(current.last_checked_at) : "не проводилась"}
                </span>
              </span>
            </div>
          </div>

          {current?.last_error && !error ? (
            <Alert variant="destructive">
              <CircleAlert aria-hidden />
              <AlertDescription>{current.last_error}</AlertDescription>
            </Alert>
          ) : null}
        </div>

        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <FormField
            label="Новый API-токен"
            htmlFor="cloudflare-token"
            hint={
              configured
                ? "Пусто — оставить сохранённый токен"
                : "Права: Account → Cloudflare Tunnel: Edit и Zone → DNS: Edit"
            }
          >
            <Input
              id="cloudflare-token"
              type="password"
              autoComplete="off"
              value={token}
              placeholder={configured ? "••••••••" : "Вставьте токен Cloudflare"}
              onChange={(event) => setToken(event.target.value)}
            />
          </FormField>

          <FormField
            label="ID зоны DNS"
            htmlFor="cloudflare-zone"
            hint="Необязательно: пусто — текущая зона или первая доступная токену"
          >
            <Input
              id="cloudflare-zone"
              autoComplete="off"
              value={zoneId}
              placeholder={current?.zone_id ?? "zone_id"}
              onChange={(event) => setZoneId(event.target.value)}
            />
          </FormField>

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
            <Button
              type="button"
              variant="outline"
              disabled={!configured || busy}
              title={configured ? undefined : "Сначала сохраните токен"}
              onClick={() => {
                setError(null);
                check.mutate();
              }}
            >
              {check.isPending ? <Loader2 className="animate-spin" /> : <ShieldCheck />}
              Проверить подключение
            </Button>
            <Button type="submit" disabled={busy}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              Сохранить
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
