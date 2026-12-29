import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "@tanstack/react-router";
import {
  ArrowRight,
  Ellipsis,
  Link2,
  Loader2,
  Pencil,
  Plus,
  Search,
  Trash2,
  Users,
} from "lucide-react";
import { useMemo, useState } from "react";
import { ClientFormDialog } from "@/components/clients/client-form-dialog";
import { ConnectDialog } from "@/components/clients/connect-dialog";
import { QueryState } from "@/components/common/query-state";
import { EmptyState } from "@/components/domain/empty-state";
import { ListPage } from "@/components/domain/list-page";
import { ListRow } from "@/components/domain/list-row";
import { PageHeader } from "@/components/domain/page-header";
import { ReminderCard, type ReminderItem } from "@/components/domain/reminder-card";
import { StatusBadge, type StatusTone } from "@/components/domain/status-badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type { Client } from "@/lib/api-types";
import { selectLimitWatchClients } from "@/lib/panel-signals";
import { clientsQuery, queryKeys } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { formatBytes, normalizeTraffic } from "@/lib/utils";

type ClientFilter = "all" | "active" | "warning" | "limit" | "disabled";

const FILTER_LABELS: Record<ClientFilter, string> = {
  all: "Все статусы",
  active: "Активны",
  warning: "Лимит на исходе",
  limit: "Лимит исчерпан",
  disabled: "Отключены",
};

interface ClientStatusInfo {
  label: string;
  tone: StatusTone;
  filter: Exclude<ClientFilter, "all">;
}

function trafficUsage(client: Client): { used: number; limit: number | null; ratio: number } {
  const used = normalizeTraffic(client.traffic_bytes ?? client.traffic_24h).total;
  const limit = client.traffic_limit_bytes ?? null;
  return {
    used,
    limit,
    ratio: limit && limit > 0 ? Math.min(used / limit, 1) : 0,
  };
}

function clientStatus(client: Client): ClientStatusInfo {
  const { used, limit } = trafficUsage(client);
  const exceeded = client.status === "limit" || Boolean(limit && used >= limit);
  if (exceeded) return { label: "Лимит исчерпан", tone: "destructive", filter: "limit" };
  if (!client.enabled || client.status === "disabled") {
    return { label: "Отключён", tone: "muted", filter: "disabled" };
  }
  if (limit && used / limit >= 0.8) {
    return { label: "Лимит на исходе", tone: "warning", filter: "warning" };
  }
  return { label: "Активен", tone: "success", filter: "active" };
}

export function ClientsPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const clients = useQuery(clientsQuery);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Client | null>(null);
  const [connectClient, setConnectClient] = useState<Client | null>(null);
  const [deleteClient, setDeleteClient] = useState<Client | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<ClientFilter>("all");

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: queryKeys.clients });
  };

  const toggle = useMutation({
    mutationFn: ({ client, enabled }: { client: Client; enabled: boolean }) =>
      api.clients.update(client.id, { enabled }),
    onSuccess: (_data, variables) => {
      success(variables.enabled ? "Клиент включён" : "Клиент отключён");
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось изменить клиента", errorMessage(mutationError)),
  });

  const remove = useMutation({
    mutationFn: (client: Client) => api.clients.remove(client.id),
    onSuccess: () => {
      success("Клиент удалён");
      setDeleteClient(null);
      invalidate();
    },
    onError: (mutationError) => toastError("Не удалось удалить клиента", errorMessage(mutationError)),
  });

  const list = clients.data ?? [];

  const filtered = useMemo(() => {
    const term = searchQuery.trim().toLowerCase();
    return list.filter((client) => {
      const status = clientStatus(client);
      if (statusFilter !== "all" && status.filter !== statusFilter) return false;
      if (!term) return true;
      const haystack = [
        client.name,
        client.email_tag,
        client.group_name ?? "",
        ...(client.group_tags ?? []),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(term);
    });
  }, [list, searchQuery, statusFilter]);

  const limitWatch = useMemo(() => selectLimitWatchClients(list), [list]);
  const nearLimit = limitWatch.filter((entry) => !entry.exceeded);
  const exceededLimit = limitWatch.filter((entry) => entry.exceeded);

  const nearItems: ReminderItem[] = nearLimit.slice(0, 4).map((entry) => ({
    id: entry.client.id,
    title: entry.client.name,
    meta: `${Math.round(entry.ratio * 100)}% лимита · осталось ${formatBytes(entry.remaining)}`,
    tone: "warning",
  }));
  const exceededItems: ReminderItem[] = exceededLimit.slice(0, 4).map((entry) => ({
    id: entry.client.id,
    title: entry.client.name,
    meta: `Лимит ${formatBytes(entry.client.traffic_limit_bytes)} · израсходовано ${formatBytes(entry.client.traffic_bytes ?? 0)}`,
    tone: "destructive",
  }));

  const resetFilters = () => {
    setSearchQuery("");
    setStatusFilter("all");
  };

  const openCreate = () => {
    setEditing(null);
    setFormOpen(true);
  };

  return (
    <div className="space-y-4">
      <ListPage
        header={
          <PageHeader
            title="Клиенты"
            description="Учётные записи VLESS+REALITY. UUID и email-тег создаются автоматически, трафик считается по email."
            count={filtered.length}
            actions={
              <Button onClick={openCreate}>
                <Plus />
                Новый клиент
              </Button>
            }
            search={
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
                  aria-hidden
                />
                <Input
                  type="search"
                  value={searchQuery}
                  onChange={(event) => setSearchQuery(event.target.value)}
                  placeholder="Поиск по имени, email или группе"
                  aria-label="Поиск клиентов"
                  className="rounded-full bg-card-alt pl-9"
                />
              </div>
            }
            filter={
              <Select value={statusFilter} onValueChange={(value) => setStatusFilter(value as ClientFilter)}>
                <SelectTrigger className="w-full sm:w-48" aria-label="Фильтр по статусу клиента">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {(Object.keys(FILTER_LABELS) as ClientFilter[]).map((value) => (
                    <SelectItem key={value} value={value}>
                      {FILTER_LABELS[value]}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            }
          />
        }
        aside={
          <>
            <ReminderCard
              title="Лимит на исходе"
              count={nearLimit.length}
              icon={Users}
              items={nearItems}
              loading={clients.isLoading}
              emptyText="Нет клиентов с близким лимитом"
              tone="warning"
              action={
                <button
                  type="button"
                  className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
                  onClick={() => setStatusFilter("warning")}
                >
                  Показать в списке
                  <ArrowRight className="size-4" />
                </button>
              }
            />
            <ReminderCard
              title="Лимит исчерпан"
              count={exceededLimit.length}
              icon={Users}
              items={exceededItems}
              loading={clients.isLoading}
              emptyText="Исчерпанных лимитов нет"
              tone="destructive"
              action={
                <button
                  type="button"
                  className="inline-flex items-center gap-1.5 text-[13px] font-medium text-primary hover:underline"
                  onClick={() => setStatusFilter("limit")}
                >
                  Показать в списке
                  <ArrowRight className="size-4" />
                </button>
              }
            />
          </>
        }
      >
        <QueryState
          isLoading={clients.isLoading}
          isError={clients.isError}
          error={clients.error}
          onRetry={() => void clients.refetch()}
          rows={4}
        >
          {list.length === 0 ? (
            <EmptyState
              icon={Users}
              title="Клиентов пока нет"
              description="Создайте клиента — панель выдаст UUID, QR-код и VLESS-ссылку для штатного клиента."
              action={
                <Button onClick={openCreate}>
                  <Plus />
                  Новый клиент
                </Button>
              }
            />
          ) : filtered.length === 0 ? (
            <EmptyState
              icon={Search}
              title="Клиенты не найдены"
              description="Измените поисковый запрос или сбросьте фильтр статуса."
              action={
                <Button variant="outline" onClick={resetFilters}>
                  Сбросить фильтр
                </Button>
              }
            />
          ) : (
            <div className="space-y-2.5">
              {filtered.map((client) => {
                const status = clientStatus(client);
                const { used, limit } = trafficUsage(client);
                const trafficText = limit
                  ? `${formatBytes(used)} / ${formatBytes(limit)}`
                  : `${formatBytes(used)} · без лимита`;
                return (
                  <ListRow
                    key={client.id}
                    icon={Users}
                    title={
                      <Link
                        to="/clients/$clientId"
                        params={{ clientId: String(client.id) }}
                        className="hover:underline"
                      >
                        {client.name}
                      </Link>
                    }
                    subtitle={<span className="font-mono">{client.email_tag}</span>}
                    type={client.group_name ?? "Без группы"}
                    period={trafficText}
                    status={<StatusBadge tone={status.tone}>{status.label}</StatusBadge>}
                    menu={
                      <div className="flex items-center gap-2.5">
                        <Switch
                          checked={client.enabled}
                          onCheckedChange={(enabled) => toggle.mutate({ client, enabled })}
                          disabled={toggle.isPending}
                          aria-label={`Включить клиента ${client.name}`}
                        />
                        <DropdownMenu>
                          <DropdownMenuTrigger asChild>
                            <Button
                              variant="ghost"
                              size="icon"
                              className="size-9"
                              aria-label={`Действия для ${client.name}`}
                            >
                              <Ellipsis className="size-4" />
                            </Button>
                          </DropdownMenuTrigger>
                          <DropdownMenuContent align="end">
                            <DropdownMenuItem onClick={() => setConnectClient(client)}>
                              <Link2 className="size-4" />
                              Подключиться
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              onClick={() =>
                                void navigate({
                                  to: "/clients/$clientId",
                                  params: { clientId: String(client.id) },
                                })
                              }
                            >
                              Открыть карточку
                            </DropdownMenuItem>
                            <DropdownMenuItem
                              onClick={() => {
                                setEditing(client);
                                setFormOpen(true);
                              }}
                            >
                              <Pencil className="size-4" />
                              Изменить
                            </DropdownMenuItem>
                            <DropdownMenuSeparator />
                            <DropdownMenuItem destructive onClick={() => setDeleteClient(client)}>
                              <Trash2 className="size-4" />
                              Удалить
                            </DropdownMenuItem>
                          </DropdownMenuContent>
                        </DropdownMenu>
                      </div>
                    }
                  />
                );
              })}
            </div>
          )}
        </QueryState>
      </ListPage>

      <ClientFormDialog
        open={formOpen}
        onOpenChange={(open) => {
          setFormOpen(open);
          if (!open) setEditing(null);
        }}
        client={editing}
        onSaved={invalidate}
      />

      <ConnectDialog
        client={connectClient}
        onOpenChange={(open) => {
          if (!open) setConnectClient(null);
        }}
      />

      <Dialog open={deleteClient !== null} onOpenChange={(open) => !open && setDeleteClient(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Удалить клиента «{deleteClient?.name}»?</DialogTitle>
            <DialogDescription>
              Пользователь будет удалён со всех entry-узлов без перезапуска Xray, подписка и QR
              перестанут работать. Действие необратимо.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeleteClient(null)}>
              Отмена
            </Button>
            <Button
              variant="destructive"
              onClick={() => deleteClient && remove.mutate(deleteClient)}
              disabled={remove.isPending}
            >
              {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
              Удалить клиента
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
