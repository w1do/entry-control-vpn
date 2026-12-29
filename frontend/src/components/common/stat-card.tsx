import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";
import { Card } from "@/components/ui/card";
import { cn } from "@/lib/utils";

interface StatCardProps {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon: LucideIcon;
  tone?: "default" | "success" | "warning" | "destructive" | "primary";
  className?: string;
}

const TONES: Record<NonNullable<StatCardProps["tone"]>, string> = {
  default: "bg-card-alt text-muted-foreground",
  success: "bg-success/10 text-success",
  warning: "bg-warning/10 text-warning",
  destructive: "bg-destructive/10 text-destructive",
  primary: "bg-primary/10 text-primary",
};

export function StatCard({ label, value, hint, icon: Icon, tone = "default", className }: StatCardProps) {
  return (
    <Card className={cn("p-5 sm:p-6", className)}>
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 space-y-2">
          <p className="text-[13px] font-medium leading-snug text-muted-foreground">{label}</p>
          <p className="text-[28px] font-semibold leading-none tabular-nums tracking-tight text-foreground">
            {value}
          </p>
          {hint ? <div className="text-[13px] leading-snug text-muted-foreground">{hint}</div> : null}
        </div>
        <div
          className={cn(
            "flex size-11 shrink-0 items-center justify-center rounded-[14px] border border-border",
            TONES[tone],
          )}
        >
          <Icon className="size-5" aria-hidden />
        </div>
      </div>
    </Card>
  );
}
