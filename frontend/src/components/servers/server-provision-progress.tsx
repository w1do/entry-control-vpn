import { CheckCircle2, CircleAlert, CircleDot, Loader2, Terminal, XCircle } from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Progress } from "@/components/ui/progress";
import { useJobStream, type JobLogEntry } from "@/lib/use-job-stream";
import { cn } from "@/lib/utils";

const STEP_LABELS: Record<string, string> = {
  ssh_connect: "Подключение по SSH",
  dirs: "Подготовка каталогов",
  upload_xray: "Загрузка Xray",
  upload_geodata: "Загрузка geosite/geoip",
  upload_agent: "Загрузка vpn-agent",
  config: "Запись конфигурации Xray",
  units: "Установка systemd-юнитов",
  validate: "Проверка конфигурации Xray",
  firewall: "Настройка firewall",
  start: "Запуск сервисов",
  waiting_agent: "Ожидание первого heartbeat",
  routing_configured: "Настройка маршрутизации",
  created: "Задача создана",
  started: "Задача запущена",
  finished: "Завершение",
};

function stepLabel(step?: string): string | null {
  if (!step) return null;
  return STEP_LABELS[step] ?? step;
}

interface ServerProvisionProgressProps {
  jobId: number | null;
  sanitize?: (message: string) => string;
  onDone?: () => void;
  onError?: (message: string) => void;
  className?: string;
}

export function ServerProvisionProgress({
  jobId,
  sanitize = (message) => message,
  onDone,
  onError,
  className,
}: ServerProvisionProgressProps) {
  const stream = useJobStream(jobId, {
    onDone: () => onDone?.(),
    onError: (message) => onError?.(sanitize(message)),
  });

  if (!jobId) return null;

  const running = stream.status === "running" || stream.status === "connecting";
  const success = stream.status === "succeeded";
  const failed = stream.status === "failed" || stream.status === "cancelled";
  const lastStepEvent = [...stream.events]
    .reverse()
    .find(
      (entry) =>
        entry.step &&
        entry.step !== "finished" &&
        entry.step !== "started" &&
        entry.step !== "created",
    );
  const failedStep = lastStepEvent?.step ? stepLabel(lastStepEvent.step) : null;
  const errorText = sanitize(stream.error ?? "Провижининг завершился ошибкой");

  return (
    <div className={cn("space-y-4", className)}>
      <div className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <span className="flex items-center gap-2 font-medium">
            {running ? <Loader2 className="size-4 animate-spin text-primary" aria-hidden /> : null}
            {success ? <CheckCircle2 className="size-4 text-success" aria-hidden /> : null}
            {failed ? <XCircle className="size-4 text-destructive" aria-hidden /> : null}
            {success ? "Провижининг завершён" : failed ? "Ошибка провижининга" : "Провижининг узла"}
          </span>
          <span className="tabular-nums text-muted-foreground">{stream.progress}%</span>
        </div>
        <Progress value={stream.progress} />
      </div>

      {stream.events.length > 0 ? (
        <div className="rounded-[14px] border border-border bg-card-alt p-4">
          <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
            <Terminal className="size-3.5" aria-hidden />
            Шаги ({stream.events.length})
          </div>
          <ol className="max-h-56 space-y-1 overflow-y-auto scrollbar-thin" aria-live="polite">
            {stream.events.map((entry) => (
              <LogLine key={entry.key} entry={entry} sanitize={sanitize} />
            ))}
          </ol>
        </div>
      ) : null}

      {stream.connectionLost ? (
        <p className="text-xs text-muted-foreground">
          Соединение SSE прервано, статус обновляется опросом.
        </p>
      ) : null}

      {failed ? (
        <Alert variant="destructive">
          <CircleAlert aria-hidden />
          <div className="min-w-0 space-y-2">
            <AlertTitle>
              {failedStep ? `Ошибка на шаге «${failedStep}»` : "Провижининг завершился ошибкой"}
            </AlertTitle>
            <AlertDescription className="space-y-2">
              <p>Провижининг остановлен. Проверьте доступность узла и текст ошибки.</p>
              <pre className="max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-[14px] border border-border bg-card-alt p-3 font-mono text-xs text-foreground">
                {errorText}
              </pre>
            </AlertDescription>
          </div>
        </Alert>
      ) : null}

      {success ? (
        <Alert variant="success">
          <CheckCircle2 aria-hidden />
          <div>
            <AlertTitle>Провижининг завершён</AlertTitle>
            <AlertDescription>Xray и агент установлены, сервисы запущены.</AlertDescription>
          </div>
        </Alert>
      ) : null}
    </div>
  );
}

function LogLine({
  entry,
  sanitize,
}: {
  entry: JobLogEntry;
  sanitize: (message: string) => string;
}) {
  const Icon = entry.level === "error" ? XCircle : entry.level === "warning" ? CircleDot : CheckCircle2;
  return (
    <li className="flex items-start gap-2 py-1 text-sm">
      <Icon
        className={cn(
          "mt-0.5 size-4 shrink-0",
          entry.level === "error"
            ? "text-destructive"
            : entry.level === "warning"
              ? "text-warning"
              : "text-success",
        )}
        aria-hidden
      />
      <div className="min-w-0">
        {entry.step ? (
          <span className="mr-2 font-medium text-foreground">{stepLabel(entry.step)}</span>
        ) : null}
        <span className="text-muted-foreground">{sanitize(entry.message)}</span>
      </div>
    </li>
  );
}
