import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, Loader2, Trash2 } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { JobProgress } from "@/components/common/job-progress";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
import type { CloudflareTunnel } from "@/lib/api-types";
import { queryKeys } from "@/lib/queries";
import { useToast } from "@/lib/toast";

interface TunnelDeleteDialogProps {
  tunnel: CloudflareTunnel | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/** Удаление туннеля: подтверждение вводом имени и прогресс фоновой очистки. */
export function TunnelDeleteDialog({ tunnel, open, onOpenChange }: TunnelDeleteDialogProps) {
  const queryClient = useQueryClient();
  const { success } = useToast();
  const [confirm, setConfirm] = useState("");
  const [jobId, setJobId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setConfirm("");
    setJobId(null);
    setError(null);
  }, [open, tunnel?.id]);

  const refreshList = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.cloudflareTunnels });
  };

  const remove = useMutation({
    mutationFn: () => {
      if (!tunnel) throw new Error("Туннель не выбран");
      return api.cloudflareTunnels.remove(tunnel.id, confirm.trim());
    },
    onSuccess: (response) => {
      setJobId(response.job_id);
      refreshList();
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  const matched = Boolean(tunnel && confirm.trim() === tunnel.name);
  const deleting = jobId !== null;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!matched) {
      setError("Имя не совпадает — введите точное название туннеля");
      return;
    }
    remove.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-destructive">
              <Trash2 className="size-4.5" aria-hidden />
            </span>
            Удалить туннель «{tunnel?.name ?? ""}»?
          </DialogTitle>
          <DialogDescription>
            Панель удалит DNS-запись и туннель в Cloudflare, снимет ingress-правило и остановит
            cloudflared на сервере {tunnel?.server_name ?? ""}. Если это последний туннель сервера,
            сервис cloudflared будет удалён полностью. Адрес {tunnel?.hostname ?? ""} перестанет
            работать, запись исчезнет из панели.
          </DialogDescription>
        </DialogHeader>

        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <FormField
            label="Подтверждение"
            htmlFor="tunnel-delete-confirm"
            required
            hint={tunnel ? `Введите имя туннеля: ${tunnel.name}` : undefined}
          >
            <Input
              id="tunnel-delete-confirm"
              value={confirm}
              autoComplete="off"
              disabled={deleting}
              placeholder={tunnel?.name ?? ""}
              onChange={(event) => setConfirm(event.target.value)}
            />
          </FormField>

          {error ? (
            <Alert variant="destructive">
              <CircleAlert aria-hidden />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}

          {jobId ? (
            <JobProgress
              jobId={jobId}
              title="Удаление туннеля"
              successLabel="Туннель удалён"
              errorTitle="Очистка не завершена"
              onDone={() => {
                refreshList();
                success("Туннель удалён");
                onOpenChange(false);
              }}
              onError={() => refreshList()}
            />
          ) : null}

          <DialogFooter>
            {deleting ? (
              <Button type="button" onClick={() => onOpenChange(false)}>
                Закрыть
              </Button>
            ) : (
              <>
                <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                  Отмена
                </Button>
                <Button type="submit" variant="destructive" disabled={!matched || remove.isPending}>
                  {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
                  Удалить туннель
                </Button>
              </>
            )}
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
