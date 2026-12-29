import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

export type ReminderTone = "success" | "warning" | "destructive" | "muted";

export interface ReminderItem {
  id: string | number;
  title: string;
  meta?: string;
  tone?: ReminderTone;
}

interface ReminderCardProps {
  title: string;
  count: number | string;
  icon?: LucideIcon;
  items: ReminderItem[];
  emptyText?: string;
  action?: ReactNode;
  loading?: boolean;
  tone?: ReminderTone;
  className?: string;
}

const DOT_CLASSES: Record<ReminderTone, string> = {
  success: "bg-success",
  warning: "bg-warning",
  destructive: "bg-destructive",
  muted: "bg-muted-foreground",
};

const ICON_CLASSES: Record<ReminderTone, string> = {
  success: "text-success",
  warning: "text-warning",
  destructive: "text-destructive",
  muted: "text-muted-foreground",
};

function ReminderCard({
  title,
  count,
  icon: Icon,
  items,
  emptyText,
  action,
  loading = false,
  tone = "warning",
  className,
}: ReminderCardProps) {
  return (
    <section
      className={cn(
        "card-motion min-w-0 rounded-card border border-border bg-card p-5 xl:p-6",
        className,
      )}
    >
      <header className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          {Icon ? (
            <span
              className={cn(
                "hidden size-10 shrink-0 items-center justify-center rounded-[14px] border border-border bg-card-alt xl:flex [&_svg]:size-5",
                ICON_CLASSES[tone],
              )}
            >
              <Icon aria-hidden />
            </span>
          ) : null}
          <h2 className="text-base font-semibold leading-snug text-foreground">{title}</h2>
        </div>
        <span className="inline-flex min-w-9 shrink-0 items-center justify-center rounded-full border border-border bg-card-alt px-3 py-1 text-[13px] font-semibold leading-none tabular-nums text-foreground">
          {loading ? "—" : count}
        </span>
      </header>
      <div className="mt-5">
        {loading ? (
          <div className="space-y-3" aria-busy="true" aria-live="polite">
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-3 w-1/2" />
            <Skeleton className="h-4 w-2/3" />
          </div>
        ) : items.length === 0 ? (
          <p className="text-[13.5px] leading-relaxed text-muted-foreground">
            {emptyText ?? "Событий нет"}
          </p>
        ) : (
          <ul className="space-y-3.5">
            {items.slice(0, 4).map((item) => (
              <li key={item.id} className="flex items-start gap-3">
                <span
                  className={cn(
                    "mt-[7px] size-2 shrink-0 rounded-full",
                    DOT_CLASSES[item.tone ?? tone],
                  )}
                  aria-hidden
                />
                <div className="min-w-0 flex-1 space-y-1">
                  <p className="break-words text-[14px] font-medium leading-snug text-foreground">
                    {item.title}
                  </p>
                  {item.meta ? (
                    <p className="break-words text-[12.5px] leading-snug text-muted-foreground">
                      {item.meta}
                    </p>
                  ) : null}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      {action ? <div className="mt-5 border-t border-border pt-4">{action}</div> : null}
    </section>
  );
}

export { ReminderCard };
