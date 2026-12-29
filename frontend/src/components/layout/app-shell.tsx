import { useEffect, useState } from "react";
import { Outlet, useRouterState } from "@tanstack/react-router";
import { Header } from "@/components/layout/header";
import { MobileRail, Rail } from "@/components/layout/rail";
import { RoutingGateBanner } from "@/components/common/routing-gate-banner";

export function AppShell() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const pathname = useRouterState({ select: (state) => state.location.pathname });

  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  const isSites = pathname.startsWith("/sites");

  return (
    <div className="flex min-h-[100dvh] items-center justify-center p-2 sm:p-3">
      <div className="window-motion flex h-[calc(100dvh-1rem)] w-full overflow-hidden rounded-window border border-border bg-window sm:h-[calc(100dvh-1.5rem)]">
        <Rail className="hidden lg:flex" />
        <div className="flex min-w-0 flex-1 flex-col">
          <Header onMenuClick={() => setMobileOpen(true)} />
          <main className="flex-1 overflow-y-auto px-4 py-4 sm:px-6 sm:py-5 lg:px-4 lg:py-4 xl:px-6 xl:py-5">
            <div className="mx-auto flex w-full max-w-[1440px] flex-col gap-4">
              <RoutingGateBanner hideOnSites={isSites} />
              <Outlet />
            </div>
          </main>
          <footer className="border-t border-border px-4 py-3 text-xs text-muted-foreground sm:px-6">
            <div className="mx-auto flex max-w-[1440px] flex-wrap items-center justify-between gap-2">
              <span>VPN Control Panel · self-hosted</span>
              <span>Xray 26.11.9 · VLESS + REALITY</span>
            </div>
          </footer>
        </div>
      </div>
      <MobileRail open={mobileOpen} onClose={() => setMobileOpen(false)} />
    </div>
  );
}
