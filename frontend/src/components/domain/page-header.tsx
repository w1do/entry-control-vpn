import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface PageHeaderProps {
  title: string;
  description?: ReactNode;
  actions?: ReactNode;
  count?: number;
  search?: ReactNode;
  filter?: ReactNode;
  className?: string;
}

function PageHeader({
  title,
  description,
  actions,
  count,
  search,
  filter,
  className,
}: PageHeaderProps) {
  return (
    <div className={cn("flex flex-col gap-4 sm:gap-5", className)}>
      <div className="flex flex-col gap-4 xl:flex-row xl:items-start xl:justify-between">
        <div className="min-w-0 space-y-2 xl:flex-1">
          <div className="flex flex-wrap items-center gap-2 sm:gap-3">
            <h1 className="text-[26px] font-semibold leading-tight tracking-tight text-foreground sm:text-[28px]">
              {title}
            </h1>
            {count !== undefined ? (
              <span className="inline-flex min-w-8 items-center justify-center rounded-full border border-border bg-card-alt px-2 py-1 text-[12.5px] font-semibold leading-none tabular-nums text-muted-foreground sm:min-w-9 sm:px-3 sm:text-[13px]">
                {count}
              </span>
            ) : null}
          </div>
          {description ? (
            <div className="max-w-3xl text-sm leading-relaxed text-muted-foreground">{description}</div>
          ) : null}
        </div>
        {actions ? (
          <div className="flex shrink-0 flex-wrap items-center gap-2.5">{actions}</div>
        ) : null}
      </div>
      {search || filter ? (
        <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center">
          {search ? <div className="min-w-0 flex-1">{search}</div> : null}
          {filter ? <div className="flex shrink-0 flex-wrap items-center gap-2">{filter}</div> : null}
        </div>
      ) : null}
    </div>
  );
}

export { PageHeader };
