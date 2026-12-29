import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useRouterState } from "@tanstack/react-router";
import {
  Activity,
  Bell,
  ChevronDown,
  Globe2,
  Loader2,
  LogOut,
  Menu,
  Moon,
  RefreshCw,
  Search,
  Server,
  Settings,
  ShieldAlert,
  ShieldCheck,
  Sun,
  Users,
  X,
} from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import {
  clientsQuery,
  computeRoutingStatus,
  exitsQuery,
  incidentsQuery,
  meQuery,
  overviewQuery,
  queryKeys,
  routingProfileQuery,
  routingRevisionsQuery,
  serversQuery,
  sitesQuery,
} from "@/lib/queries";
import { useTheme } from "@/lib/theme";
import { useToast } from "@/lib/toast";
import { cn, formatBytes, normalizeTraffic } from "@/lib/utils";

interface HeaderProps {
  onMenuClick: () => void;
}

export function GlobalSearch({ fullWidth = false }: { fullWidth?: boolean }) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const servers = useQuery(serversQuery);
  const clients = useQuery(clientsQuery);
  const sites = useQuery(sitesQuery);
  const term = query.trim().toLowerCase();

  useEffect(() => {
    setOpen(false);
    setQuery("");
  }, [pathname]);

  const matches = useMemo(() => {
    if (!term) {
      return { servers: [], clients: [], sites: [] };
    }
    const serverMatches = (servers.data ?? [])
      .filter((server) =>
        `${server.name} ${server.host} ${server.region} ${server.roles}`.toLowerCase().includes(term),
      )
      .slice(0, 3);
    const clientMatches = (clients.data ?? [])
      .filter((client) =>
        `${client.name} ${client.email_tag} ${client.group_name ?? ""}`.toLowerCase().includes(term),
      )
      .slice(0, 3);
    const siteMatches = (sites.data ?? [])
      .filter((site) => `${site.name} ${site.values.join(" ")}`.toLowerCase().includes(term))
      .slice(0, 3);
    return { servers: serverMatches, clients: clientMatches, sites: siteMatches };
  }, [term, servers.data, clients.data, sites.data]);

  const total = matches.servers.length + matches.clients.length + matches.sites.length;
  const showPanel = open && term.length > 0;
  const close = () => {
    setOpen(false);
    setQuery("");
  };

  return (
    <div
      className={cn("relative", fullWidth && "w-full")}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setOpen(false);
        }
      }}
    >
      <Search
        className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
        aria-hidden
      />
      <input
        type="search"
        value={query}
        onChange={(event) => {
          setQuery(event.target.value);
          setOpen(true);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={(event) => {
          if (event.key === "Escape") {
            setOpen(false);
            event.currentTarget.blur();
          }
        }}
        placeholder="Поиск по панели"
        aria-label="Глобальный поиск"
        aria-expanded={showPanel}
        className={cn(
          "h-10 rounded-full border border-border bg-card-alt pl-9 text-sm text-foreground placeholder:text-muted-foreground focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40",
          query ? "pr-8" : "pr-2",
          fullWidth ? "w-full" : "w-44 sm:w-56 lg:w-44 xl:w-64",
        )}
      />
      {query ? (
        <button
          type="button"
          onClick={() => {
            setQuery("");
            setOpen(false);
          }}
          className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
          aria-label="Очистить поиск"
        >
          <X className="size-3.5" />
        </button>
      ) : null}
      {showPanel ? (
        <div
          className={cn(
            "absolute left-0 top-full z-50 mt-2 rounded-2xl border border-border bg-popover p-2",
            fullWidth ? "w-full" : "w-[min(28rem,calc(100vw-2rem))]",
          )}
          aria-label="Результаты поиска"
        >
          {total === 0 ? (
            <p className="px-2.5 py-3 text-sm text-muted-foreground">Ничего не найдено</p>
          ) : (
            <div className="space-y-1">
              {matches.servers.length > 0 ? (
                <div>
                  <p className="px-2.5 py-1.5 text-[12.5px] font-semibold uppercase tracking-wide text-muted-foreground">
                    Серверы
                  </p>
                  {matches.servers.map((server) => (
                    <Link
                      key={`server-${server.id}`}
                      to="/servers/$serverId"
                      params={{ serverId: String(server.id) }}
                      onClick={close}
                      className="flex items-center gap-2.5 rounded-[14px] px-2.5 py-2 hover:bg-accent"
                    >
                      <Server className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-foreground">{server.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">{server.host}</span>
                      </span>
                    </Link>
                  ))}
                </div>
              ) : null}
              {matches.clients.length > 0 ? (
                <div>
                  <p className="px-2.5 py-1.5 text-[12.5px] font-semibold uppercase tracking-wide text-muted-foreground">
                    Клиенты
                  </p>
                  {matches.clients.map((client) => (
                    <Link
                      key={`client-${client.id}`}
                      to="/clients/$clientId"
                      params={{ clientId: String(client.id) }}
                      onClick={close}
                      className="flex items-center gap-2.5 rounded-[14px] px-2.5 py-2 hover:bg-accent"
                    >
                      <Users className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-foreground">{client.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">{client.email_tag}</span>
                      </span>
                    </Link>
                  ))}
                </div>
              ) : null}
              {matches.sites.length > 0 ? (
                <div>
                  <p className="px-2.5 py-1.5 text-[12.5px] font-semibold uppercase tracking-wide text-muted-foreground">
                    Сайты
                  </p>
                  {matches.sites.map((site) => (
                    <Link
                      key={`site-${site.id}`}
                      to="/sites"
                      onClick={close}
                      className="flex items-center gap-2.5 rounded-[14px] px-2.5 py-2 hover:bg-accent"
                    >
                      <Globe2 className="size-4 shrink-0 text-muted-foreground" aria-hidden />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-sm font-medium text-foreground">{site.name}</span>
                        <span className="block truncate text-xs text-muted-foreground">
                          {site.values.slice(0, 2).join(", ")}
                        </span>
                      </span>
                    </Link>
                  ))}
                </div>
              ) : null}
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
}

function StateCard() {
  const revisions = useQuery(routingRevisionsQuery);
  const overview = useQuery(overviewQuery);
  const applied = (revisions.data ?? []).filter((revision) => revision.status === "applied").length;
  const traffic = normalizeTraffic(
    overview.data?.traffic_today_bytes ?? overview.data?.traffic_24h_bytes ?? overview.data?.traffic_24h,
  ).total;

  return (
    <div className="hidden items-center gap-2 whitespace-nowrap rounded-card border border-border bg-card-alt px-2 py-1.5 lg:flex xl:gap-3 xl:px-3">
      <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
        <Activity className="hidden size-3.5 xl:block" aria-hidden />
        Состояние
      </span>
      <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
        Ревизии
        <span className="text-sm font-semibold tabular-nums text-foreground">
          {revisions.isLoading ? "—" : applied}
        </span>
      </span>
      <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
        Трафик
        <span className="text-sm font-semibold tabular-nums text-foreground">
          {overview.isLoading ? "—" : formatBytes(traffic)}
        </span>
      </span>
    </div>
  );
}

function RoutingAction() {
  const queryClient = useQueryClient();
  const { success, error } = useToast();
  const profile = useQuery(routingProfileQuery);
  const exits = useQuery(exitsQuery);
  const routing = computeRoutingStatus(profile.data, exits.data);

  const apply = useMutation({
    mutationFn: () => api.routing.apply(),
    onSuccess: (result) => {
      success(
        "Ревизия маршрутизации опубликована",
        `Ревизия #${result.revision_id}: узлы применят её при следующем опросе`,
      );
      void queryClient.invalidateQueries({ queryKey: queryKeys.routingRevisions });
      void queryClient.invalidateQueries({ queryKey: queryKeys.routingProfile });
      void queryClient.invalidateQueries({ queryKey: queryKeys.servers });
    },
    onError: (mutationError) => error("Не удалось применить маршрутизацию", errorMessage(mutationError)),
  });

  if (profile.isLoading || exits.isLoading) {
    return (
      <Button size="sm" disabled aria-label="Проверка маршрутизации">
        <Loader2 className="animate-spin" />
        <span className="hidden lg:inline">Проверка</span>
      </Button>
    );
  }

  if (!routing.ready) {
    return (
      <Tooltip>
        <TooltipTrigger asChild>
          <Link
            to="/sites"
            search={{ focus: "default" }}
            aria-label="Настроить маршрутизацию"
            className={cn(buttonVariants({ size: "sm" }), "gap-2")}
          >
            <ShieldAlert />
            <span className="hidden lg:inline">Настроить маршрутизацию</span>
          </Link>
        </TooltipTrigger>
        <TooltipContent>Проксирование не настроено: выберите выход по умолчанию</TooltipContent>
      </Tooltip>
    );
  }

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          size="sm"
          onClick={() => apply.mutate()}
          disabled={apply.isPending}
          aria-label="Применить маршрутизацию"
          className="gap-2"
        >
          {apply.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          <span className="hidden lg:inline">{apply.isPending ? "Применяется" : "Применить"}</span>
        </Button>
      </TooltipTrigger>
      <TooltipContent>Опубликовать ревизию маршрутизации для узлов</TooltipContent>
    </Tooltip>
  );
}

function IncidentsBell() {
  const incidents = useQuery(incidentsQuery);
  const openIncidents = (incidents.data ?? []).filter((incident) => incident.status !== "resolved");
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="relative"
          aria-label={`Инциденты: ${openIncidents.length} открытых`}
        >
          <Bell className="size-4.5" />
          {openIncidents.length > 0 ? (
            <span className="absolute right-2 top-2 size-2.5 rounded-full bg-notification ring-2 ring-window" />
          ) : null}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-80">
        <DropdownMenuLabel>
          Открытые инциденты{openIncidents.length > 0 ? ` · ${openIncidents.length}` : ""}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {openIncidents.length === 0 ? (
          <p className="px-2.5 py-3 text-sm text-muted-foreground">Нет открытых инцидентов</p>
        ) : (
          openIncidents.slice(0, 5).map((incident) => (
            <DropdownMenuItem key={incident.id} asChild>
              <Link to="/dashboard" className="flex flex-col items-start gap-0.5">
                <span className="text-sm font-medium">
                  {incident.severity === "critical"
                    ? "Критично"
                    : incident.severity === "warning"
                      ? "Внимание"
                      : "Инфо"}
                  {incident.subject ? ` · ${incident.subject}` : ""}
                </span>
                <span className="text-xs text-muted-foreground">{incident.kind}</span>
              </Link>
            </DropdownMenuItem>
          ))
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link to="/dashboard">Все инциденты на дашборде</Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function ThemeToggle() {
  const { resolved, toggleTheme } = useTheme();
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          onClick={toggleTheme}
          aria-label={resolved === "dark" ? "Включить светлую тему" : "Включить тёмную тему"}
        >
          {resolved === "dark" ? <Sun className="size-4.5" /> : <Moon className="size-4.5" />}
        </Button>
      </TooltipTrigger>
      <TooltipContent>Сменить тему</TooltipContent>
    </Tooltip>
  );
}

function AvatarMenu() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error } = useToast();
  const me = useQuery(meQuery);
  const label = me.data?.email ?? "Администратор";
  const initial = label.slice(0, 1).toUpperCase();

  const logout = useMutation({
    mutationFn: () => api.auth.logout(),
    onSuccess: () => {
      queryClient.clear();
      success("Вы вышли из панели");
      void navigate({ to: "/login" });
    },
    onError: (mutationError) => error("Не удалось выйти", errorMessage(mutationError)),
  });

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="gap-2 px-1.5 sm:px-2" aria-label="Меню администратора">
          <span className="flex size-8 items-center justify-center rounded-full border border-border bg-card-alt text-xs font-semibold text-foreground">
            {initial}
          </span>
          <span className="hidden max-w-36 truncate text-sm font-medium xl:inline">{label}</span>
          <ChevronDown className="hidden size-3.5 text-muted-foreground xl:block" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        <DropdownMenuLabel className="truncate">{label}</DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link to="/settings" className="gap-2">
            <Settings className="size-4" />
            Настройки
          </Link>
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuItem
          destructive
          disabled={logout.isPending}
          onSelect={(event) => {
            event.preventDefault();
            logout.mutate();
          }}
        >
          <LogOut className="size-4" />
          {logout.isPending ? "Выход…" : "Выйти"}
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function Header({ onMenuClick }: HeaderProps) {
  return (
    <header className="relative z-20 flex h-16 shrink-0 items-center gap-2 border-b border-border bg-window px-3 sm:gap-3 sm:px-4 lg:gap-2 xl:gap-3">
      <Button
        variant="ghost"
        size="icon"
        className="shrink-0 lg:hidden"
        onClick={onMenuClick}
        aria-label="Открыть меню"
      >
        <Menu className="size-5" />
      </Button>
      <Link to="/dashboard" className="flex shrink-0 items-center gap-2.5" aria-label="VPN Panel — дашборд">
        <span className="flex size-9 items-center justify-center rounded-[14px] bg-primary text-primary-foreground">
          <ShieldCheck className="size-5" aria-hidden />
        </span>
        <span className="hidden text-sm font-semibold text-foreground xl:block">VPN Panel</span>
      </Link>
      <div className="hidden sm:block">
        <GlobalSearch />
      </div>
      <div className="ml-auto flex items-center gap-1 sm:gap-1.5">
        <StateCard />
        <RoutingAction />
        <IncidentsBell />
        <ThemeToggle />
        <AvatarMenu />
      </div>
    </header>
  );
}
