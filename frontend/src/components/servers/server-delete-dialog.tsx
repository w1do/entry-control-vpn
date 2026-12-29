import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, Loader2, RefreshCw, ShieldAlert, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { JobProgress } from "@/components/common/job-progress";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { Server } from "@/lib/api-types";
import { queryKeys } from "@/lib/queries";
import { useToast } from "@/lib/toast";

const CLEANUP_ITEMS = [
  "Юниты vpn-agent и xray остановлены и отключены",
  "Каталог ~/config/vpn удалён с узла",
  "Правила firewall, открытые панелью, сняты",
  "Токен агента отозван",
];

interface ServerDeleteDialogProps {
  server: Server | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDeleted?: () => void;
}

export function ServerDeleteDialog({ server, open, onOpenChange, onDeleted }: ServerDeleteDialogProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const [confirm, setConfirm] = useState("");
  const [jobId, setJobId] = useState<number | null>(null);
  const [jobFailed, setJobFailed] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);

  const resetState = () => {
    setConfirm("");
    setJobId(null);
    setJobFailed(false);
    setRequestError(null);
  };

  useEffect(() => {
    if (!open) return;
    resetState();
  }, [open, server?.id]);

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.servers });
    if (server) void queryClient.invalidateQueries({ queryKey: queryKeys.server(server.id) });
    void queryClient.invalidateQueries({ queryKey: queryKeys.groups });
  };

  const remove = useMutation({
    mutationFn: (force: boolean) => {
      if (!server) throw new Error("Сервер не выбран");
      return api.servers.remove(server.id, confirm, force);
    },
    onMutate: () => setRequestError(null),
    onSuccess: (response) => {
      setRequestError(null);
      if (response?.job_id) {
        setJobId(response.job_id);
        setJobFailed(false);
        return;
      }
      success("Запись сервера удалена");
      invalidate();
      resetState();
      onOpenChange(false);
      onDeleted?.();
    },
    onError: (mutationError) => {
      setRequestError(errorMessage(mutationError));
      toastError("Не удалось запустить удаление", errorMessage(mutationError));
    },
  });

  const close = () => {
    if (remove.isPending) return;
    resetState();
    onOpenChange(false);
  };

  const canConfirm = Boolean(server) && confirm === server?.name;

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (next) onOpenChange(true);
        else close();
      }}
    >
      <DialogContent className="max-w-xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-destructive">
            <Trash2 className="size-5" />
            Удалить сервер «{server?.name ?? ""}»
          </DialogTitle>
          <DialogDescription>
            Очистка выполняется по SSH: панель остановит юниты, удалит каталог и отзовёт токен
            агента. Запись сервера удаляется только после подтверждённой очистки.
          </DialogDescription>
        </DialogHeader>

        {jobId ? (
          <div className="space-y-3">
            <JobProgress
              jobId={jobId}
              title="Удаление сервера"
              successLabel="Сервер удалён"
              onDone={() => {
                invalidate();
                success("Сервер удалён");
                resetState();
                onOpenChange(false);
                onDeleted?.();
              }}
              onError={() => setJobFailed(true)}
            />
            {jobFailed ? (
              <Alert variant="warning">
                <ShieldAlert aria-hidden />
                <div>
                  <AlertTitle>Очистка не подтверждена</AlertTitle>
                  <AlertDescription>
                    SSH недоступен или каталог не удалён. Повторите очистку; если узел потерян
                    безвозвратно, удалите запись принудительно — он может остаться настроенным.
                  </AlertDescription>
                </div>
              </Alert>
            ) : null}
            {requestError ? (
              <Alert variant="destructive">
                <CircleAlert aria-hidden />
                <div>
                  <AlertTitle>Удаление не запущено</AlertTitle>
                  <AlertDescription>{requestError}</AlertDescription>
                </div>
              </Alert>
            ) : null}
          </div>
        ) : (
          <div className="space-y-4">
            <div className="space-y-2 rounded-[14px] border border-border bg-card-alt p-4">
              <p className="text-sm font-medium text-foreground">Что будет удалено</p>
              <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                {CLEANUP_ITEMS.map((item) => (
                  <li key={item}>{item}</li>
                ))}
              </ul>
            </div>
            <div className="space-y-2">
              <Label htmlFor="server-delete-confirm">
                Введите имя сервера <span className="font-mono">{server?.name}</span> для подтверждения
              </Label>
              <Input
                id="server-delete-confirm"
                value={confirm}
                onChange={(event) => setConfirm(event.target.value)}
                placeholder={server?.name}
                autoComplete="off"
                disabled={remove.isPending}
              />
            </div>
            {requestError ? (
              <Alert variant="destructive">
                <CircleAlert aria-hidden />
                <div>
                  <AlertTitle>Удаление не запущено</AlertTitle>
                  <AlertDescription>{requestError}</AlertDescription>
                </div>
              </Alert>
            ) : null}
          </div>
        )}

        <DialogFooter>
          {jobId ? (
            jobFailed ? (
              <>
                <Button
                  variant="outline"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(false)}
                >
                  {remove.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
                  Повторить очистку
                </Button>
                <Button
                  variant="destructive"
                  disabled={remove.isPending}
                  onClick={() => remove.mutate(true)}
                >
                  <Trash2 />
                  Удалить запись принудительно
                </Button>
              </>
            ) : null
          ) : (
            <>
              <Button variant="outline" onClick={close} disabled={remove.isPending}>
                Отмена
              </Button>
              <Button
                variant="destructive"
                disabled={!canConfirm || remove.isPending}
                onClick={() => remove.mutate(false)}
              >
                {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
                Удалить сервер
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
