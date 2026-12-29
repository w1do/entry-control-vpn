import { useQuery } from "@tanstack/react-query";
import { ScrollText } from "lucide-react";
import { QueryState } from "@/components/common/query-state";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { EmptyState } from "@/components/ui/empty-state";
import { JobStatusBadge } from "@/components/ui/status-badge";
import type { CloudflareTunnel } from "@/lib/api-types";
import { cloudflareOperationsQuery } from "@/lib/queries";
import { cn, formatDateTimeSeconds, formatDuration, formatTime } from "@/lib/utils";

const ACTION_LABELS: Record<string, string> = {
  create: "Создание",
  delete: "Удаление",
  cleanup: "Повторная очистка",
};

interface TunnelOperationsDialogProps {
  tunnel: CloudflareTunnel | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

/** Журнал операций туннеля: задачи провижининга со шагами и ошибками. */
export function TunnelOperationsDialog({
  tunnel,
  open,
  onOpenChange,
}: TunnelOperationsDialogProps) {
  const operations = useQuery(cloudflareOperationsQuery(tunnel?.id ?? null));

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
              <ScrollText className="size-4.5" aria-hidden />
            </span>
            Журнал операций
          </DialogTitle>
          <DialogDescription>
            Задачи панели по туннелю «{tunnel?.name ?? ""}»: шаги провижининга, длительность и
            ошибки.
          </DialogDescription>
        </DialogHeader>

        <QueryState
          isLoading={operations.isLoading}
          isError={operations.isError}
          error={operations.error}
          onRetry={() => void operations.refetch()}
          rows={2}
        >
          {(operations.data ?? []).length === 0 ? (
            <EmptyState
              icon={ScrollText}
              title="Операций пока нет"
              description="Журнал заполнится после создания, изменения или удаления туннеля."
            />
          ) : (
            <div className="space-y-3">
              {(operations.data ?? []).map((operation) => (
                <div key={operation.id} className="overflow-hidden rounded-[14px] border border-border bg-card-alt/40">
                  <div className="flex flex-wrap items-center gap-2 border-b border-border bg-card-alt px-4 py-3 text-sm">
                    <JobStatusBadge status={operation.status} />
                    <span className="font-medium">
                      {ACTION_LABELS[operation.action ?? ""] ?? operation.type}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {formatDateTimeSeconds(operation.created_at)}
                    </span>
                    {operation.duration_ms !== null ? (
                      <span className="text-xs text-muted-foreground">
                        {formatDuration(operation.duration_ms / 1000)}
                      </span>
                    ) : null}
                    <span className="ml-auto text-xs text-muted-foreground">#{operation.id}</span>
                  </div>

                  {operation.error ? (
                    <p className="border-b border-border px-4 py-2.5 text-sm text-destructive">
                      {operation.error}
                    </p>
                  ) : null}

                  {operation.steps.length === 0 ? (
                    <p className="px-4 py-3 text-sm text-muted-foreground">Шагов пока нет.</p>
                  ) : (
                    <ul className="space-y-1 px-4 py-3 text-sm">
                      {operation.steps.map((step) => (
                        <li key={step.seq} className="flex items-start gap-2">
                          <span
                            aria-hidden
                            className={cn(
                              "mt-1.5 size-1.5 shrink-0 rounded-full",
                              step.level === "error"
                                ? "bg-destructive"
                                : step.level === "warning"
                                  ? "bg-warning"
                                  : "bg-muted-foreground/60",
                            )}
                          />
                          <span className="min-w-0">
                            {step.step ? <span className="mr-2 font-medium">{step.step}</span> : null}
                            <span
                              className={cn(
                                step.level === "error" ? "text-destructive" : "text-muted-foreground",
                              )}
                            >
                              {step.message}
                            </span>
                            {step.ts ? (
                              <span className="ml-2 text-xs text-muted-foreground/70">
                                {formatTime(step.ts)}
                              </span>
                            ) : null}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              ))}
            </div>
          )}
        </QueryState>
      </DialogContent>
    </Dialog>
  );
}
