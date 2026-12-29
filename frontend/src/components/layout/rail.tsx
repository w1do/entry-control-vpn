import { useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link, useRouterState } from "@tanstack/react-router";
import {
  Cloud,
  FolderTree,
  Gauge,
  Globe2,
  Server,
  Settings,
  Users,
  Waypoints,
  X,
} from "lucide-react";
import { GlobalSearch } from "@/components/layout/header";
import { Button } from "@/components/ui/button";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { usePanelSignals, type PanelSignals } from "@/lib/panel-signals";
import { overviewQuery } from "@/lib/queries";
import { cn, formatBytes, normalizeTraffic } from "@/lib/utils";

interface NavItem {
  to: string;
  label: string;
  icon: typeof Gauge;
  match: (pathname: string) => boolean;
}

const NAV_ITEMS: NavItem[] = [
  { to: "/dashboard", label: "Дашборд", icon: Gauge, match: (pathname) => pathname === "/dashboard" },
  { to: "/servers", label: "Серверы", icon: Server, match: (pathname) => pathname.startsWith("/servers") },
  {
    to: "/cloudflare-tunnels",
    label: "Туннели",
    icon: Cloud,
    match: (pathname) => pathname.startsWith("/cloudflare-tunnels"),
  },
  { to: "/exits", label: "Выходы", icon: Waypoints, match: (pathname) => pathname.startsWith("/exits") },
  { to: "/groups", label: "Группы", icon: FolderTree, match: (pathname) => pathname.startsWith("/groups") },
  { to: "/sites", label: "Сайты", icon: Globe2, match: (pathname) => pathname.startsWith("/sites") },
  { to: "/clients", label: "Клиенты", icon: Users, match: (pathname) => pathname.startsWith("/clients") },
  { to: "/settings", label: "Настройки", icon: Settings, match: (pathname) => pathname.startsWith("/settings") },
];

function notificationDots(signals: PanelSignals): Record<string, boolean> {
  return {
    "/dashboard": signals.activeIncidents.length > 0,
    "/servers": signals.unappliedServers.length > 0,
    "/cloudflare-tunnels": signals.cleanupTunnels.length > 0,
  };
}

export function Rail({ className }: { className?: string }) {
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const dots = notificationDots(usePanelSignals());

  return (
    <aside
      className={cn(
        "flex w-16 shrink-0 flex-col items-center border-r border-border bg-rail py-4",
        className,
      )}
    >
      <nav className="flex flex-1 flex-col items-center gap-1.5" aria-label="Основная навигация">
        {NAV_ITEMS.map((item) => {
          const active = item.match(pathname);
          const hasDot = Boolean(dots[item.to]);
          const Icon = item.icon;
          return (
            <Tooltip key={item.to}>
              <TooltipTrigger asChild>
                <Link
                  to={item.to}
                  aria-label={item.label}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "rail-link relative flex size-11 items-center justify-center rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-rail",
                    active
                      ? "bg-primary text-primary-foreground"
                      : "text-muted-foreground hover:bg-accent hover:text-foreground",
                  )}
                >
                  <Icon className="size-5" aria-hidden />
                  {hasDot ? (
                    <span className="absolute right-1.5 top-1.5 size-2.5 rounded-full bg-notification ring-2 ring-rail">
                      <span className="sr-only">Есть уведомления</span>
                    </span>
                  ) : null}
                </Link>
              </TooltipTrigger>
              <TooltipContent side="right">{item.label}</TooltipContent>
            </Tooltip>
          );
        })}
      </nav>
    </aside>
  );
}

export function MobileRail({ open, onClose }: { open: boolean; onClose: () => void }) {
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const signals = usePanelSignals();
  const dots = notificationDots(signals);
  const overview = useQuery(overviewQuery);
  const traffic = normalizeTraffic(
    overview.data?.traffic_today_bytes ?? overview.data?.traffic_24h_bytes ?? overview.data?.traffic_24h,
  ).total;

  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Меню">
      <button
        type="button"
        className="absolute inset-0 bg-black/70"
        aria-label="Закрыть меню"
        onClick={onClose}
      />
      <div className="absolute inset-y-0 left-0 flex w-72 max-w-[82vw] flex-col border-r border-border bg-window">
        <div className="flex h-16 items-center justify-between border-b border-border px-4">
          <span className="text-sm font-semibold text-foreground">VPN Panel</span>
          <Button variant="ghost" size="icon" className="size-9" onClick={onClose} aria-label="Закрыть меню" autoFocus>
            <X className="size-4.5" />
          </Button>
        </div>
        <div className="border-b border-border p-3">
          <GlobalSearch fullWidth />
        </div>
        <nav className="flex-1 space-y-1 overflow-y-auto p-3" aria-label="Основная навигация">
          {NAV_ITEMS.map((item) => {
            const active = item.match(pathname);
            const hasDot = Boolean(dots[item.to]);
            const Icon = item.icon;
            return (
              <Link
                key={item.to}
                to={item.to}
                onClick={onClose}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "rail-link flex items-center gap-3 rounded-[14px] px-3 py-2.5 text-sm font-medium transition-colors",
                  active
                    ? "bg-primary text-primary-foreground"
                    : "text-muted-foreground hover:bg-accent hover:text-foreground",
                )}
              >
                <Icon className="size-4.5" aria-hidden />
                <span>{item.label}</span>
                {hasDot ? <span className="ml-auto size-2 rounded-full bg-notification" aria-hidden /> : null}
              </Link>
            );
          })}
        </nav>
        <div className="space-y-2 border-t border-border p-4 text-sm">
          <p className="text-xs font-medium text-muted-foreground">Состояние</p>
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Ревизии</span>
            <span className="font-semibold tabular-nums text-foreground">
              {signals.loading ? "—" : signals.appliedRevisions}
            </span>
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">Трафик</span>
            <span className="font-semibold tabular-nums text-foreground">
              {overview.isLoading ? "—" : formatBytes(traffic)}
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
