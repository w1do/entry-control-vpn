import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface ListRowProps {
  icon?: LucideIcon;
  leading?: ReactNode;
  title: ReactNode;
  subtitle?: ReactNode;
  type?: ReactNode;
  period?: ReactNode;
  status?: ReactNode;
  menu?: ReactNode;
  className?: string;
}

function ListRow({
  icon: Icon,
  leading,
  title,
  subtitle,
  type,
  period,
  status,
  menu,
  className,
}: ListRowProps) {
  return (
    <div
      className={cn(
        "row-motion flex min-h-[72px] flex-wrap items-start gap-x-4 gap-y-3.5 rounded-card border border-border bg-card px-4 py-4 transition-colors hover:border-primary/25 hover:bg-card-alt/40 sm:items-center sm:px-5",
        className,
      )}
    >
      <span className="flex size-10 shrink-0 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground [&_svg]:size-5">
        {leading ?? (Icon ? <Icon aria-hidden /> : null)}
      </span>
      <div className="min-w-0 flex-1 basis-[calc(100%-3.5rem)] sm:basis-0">
        <div className="break-words text-[15px] font-semibold leading-snug text-foreground">{title}</div>
        {subtitle || type || period ? (
          <div className="mt-1.5 space-y-1.5">
            {subtitle ? (
              <div className="break-words text-[13px] leading-relaxed text-muted-foreground">
                {subtitle}
              </div>
            ) : null}
            {type || period ? (
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] leading-snug text-muted-foreground min-[1400px]:hidden">
                {type ? <div className="min-w-0 break-words">{type}</div> : null}
                {period ? <div className="min-w-0 break-words">{period}</div> : null}
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
      {type ? (
        <div className="hidden w-[7.5rem] shrink-0 break-words text-[13px] leading-snug text-muted-foreground min-[1400px]:block">
          {type}
        </div>
      ) : null}
      {period ? (
        <div className="hidden w-[8.5rem] shrink-0 break-words text-[13px] leading-snug text-muted-foreground min-[1400px]:block">
          {period}
        </div>
      ) : null}
      {status || menu ? (
        <div className="ml-auto flex shrink-0 items-center gap-2.5 sm:ml-0">
          {status ? <div className="flex min-w-0 items-center">{status}</div> : null}
          {menu ? <div className="flex shrink-0 items-center">{menu}</div> : null}
        </div>
      ) : null}
    </div>
  );
}

export { ListRow };
