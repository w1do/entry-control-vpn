import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CircleAlert,
  Globe2,
  Loader2,
  Pencil,
  Plus,
  Settings2,
  Trash2,
} from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";
import { AllowlistPicker } from "@/components/sites/allowlist-picker";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { FormField } from "@/components/ui/form-field";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import { api } from "@/lib/api";
import { errorMessage } from "@/lib/api-error";
import type {
  Client,
  Exit,
  Server,
  SettingsGroup,
  SiteMatchType,
  SiteRule,
} from "@/lib/api-types";
import { groupSitesQuery, queryKeys } from "@/lib/queries";
import { useToast } from "@/lib/toast";
import { matchTypeLabel, regionLabel, roleLabel } from "@/lib/utils";

const GROUP_COLORS = ["#6366f1", "#0ea5e9", "#10b981", "#f59e0b", "#ef4444", "#a855f7", "#64748b"];
const MATCH_TYPES: SiteMatchType[] = ["domain", "wildcard", "regexp", "geosite"];

function splitTags(value: string): string[] {
  return value.split(/[,;]+/).map((tag) => tag.trim()).filter(Boolean).slice(0, 12);
}

interface GroupSiteRuleDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  groupId: number;
  rule: SiteRule | null;
  exits: Exit[];
  onSaved: () => void;
}

function GroupSiteRuleDialog({ open, onOpenChange, groupId, rule, exits, onSaved }: GroupSiteRuleDialogProps) {
  const { success } = useToast();
  const [name, setName] = useState("");
  const [matchType, setMatchType] = useState<SiteMatchType>("domain");
  const [valuesText, setValuesText] = useState("");
  const [allowed, setAllowed] = useState<number[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setName(rule?.name ?? "");
    setMatchType(rule?.match_type ?? "domain");
    setValuesText((rule?.values ?? []).join("\n"));
    setAllowed(rule?.allowed_exit_ids ?? []);
    setError(null);
  }, [open, rule]);

  const values = valuesText.split(/[\n,;]+/).map((value) => value.trim()).filter(Boolean);

  const save = useMutation({
    mutationFn: () => {
      const payload = {
        name: name.trim(),
        match_type: matchType,
        values,
        allowed_exit_ids: allowed,
        group_id: groupId,
        enabled: rule?.enabled ?? true,
      };
      return rule ? api.sites.update(rule.id, payload) : api.sites.create(payload);
    },
    onSuccess: () => {
      success(rule ? "Правило обновлено" : "Правило добавлено");
      onSaved();
      onOpenChange(false);
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!name.trim()) return setError("Укажите название правила");
    if (values.length === 0) return setError("Добавьте хотя бы один домен");
    if (allowed.length === 0) return setError("Выберите хотя бы один выход — иначе правило заблокирует трафик");
    save.mutate();
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92vh] max-w-3xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{rule ? `Правило «${rule.name}»` : "Новое правило сайта группы"}</DialogTitle>
          <DialogDescription>
            Правило действует только для клиентов этой группы. Глобальные правила сработают после групповых.
          </DialogDescription>
        </DialogHeader>
        <form className="space-y-4" onSubmit={handleSubmit} noValidate>
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label="Название" htmlFor="group-site-name" required>
              <Input id="group-site-name" value={name} onChange={(event) => setName(event.target.value)} placeholder="Anthropic" />
            </FormField>
            <FormField label="Тип совпадения">
              <Select value={matchType} onValueChange={(value) => setMatchType(value as SiteMatchType)}>
                <SelectTrigger aria-label="Тип совпадения"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {MATCH_TYPES.map((type) => <SelectItem key={type} value={type}>{type}</SelectItem>)}
                </SelectContent>
              </Select>
            </FormField>
          </div>
          <FormField label="Домены" htmlFor="group-site-values" hint="По одному в строке или через запятую. Для wildcard: *.example.com">
            <Textarea id="group-site-values" rows={4} className="font-mono text-xs" value={valuesText} onChange={(event) => setValuesText(event.target.value)} />
          </FormField>
          <AllowlistPicker exits={exits} value={allowed} onChange={setAllowed} warningTitle="Трафик этих сайтов пойдёт только через выбранные выходы группы" />
          {error ? <Alert variant="destructive"><CircleAlert aria-hidden /><AlertDescription>{error}</AlertDescription></Alert> : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>Отмена</Button>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
              {rule ? "Сохранить" : "Добавить правило"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export interface GroupSettingsDialogProps {
  group: SettingsGroup | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  servers: Server[];
  exits: Exit[];
  clients: Client[];
  onSaved: () => void;
}

export function GroupSettingsDialog({ group, open, onOpenChange, servers, exits, clients, onSaved }: GroupSettingsDialogProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();
  const [tab, setTab] = useState("general");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [color, setColor] = useState(GROUP_COLORS[0]);
  const [tagsText, setTagsText] = useState("");
  const [serverIds, setServerIds] = useState<number[]>([]);
  const [entryServerId, setEntryServerId] = useState("any");
  const [exitIds, setExitIds] = useState<number[]>([]);
  const [clientIds, setClientIds] = useState<number[]>([]);
  const [enabled, setEnabled] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [siteDialogOpen, setSiteDialogOpen] = useState(false);
  const [editingSite, setEditingSite] = useState<SiteRule | null>(null);

  const siteRules = useQuery({ ...groupSitesQuery(group?.id ?? 0), enabled: open && group !== null });

  useEffect(() => {
    if (!open || !group) return;
    setTab("general");
    setName(group.name);
    setDescription(group.description ?? "");
    setColor(group.color || GROUP_COLORS[0]);
    setTagsText(group.tags.join(", "));
    setServerIds(group.server_ids);
    setEntryServerId(group.entry_server_id ? String(group.entry_server_id) : "any");
    setExitIds(group.exit_ids);
    setClientIds(group.clients.map((client) => client.id));
    setEnabled(group.enabled);
    setError(null);
  }, [open, group]);

  const entryServers = servers.filter((server) => server.roles === "entry" || server.roles === "both");

  function toggleServer(serverId: number) {
    const next = serverIds.includes(serverId) ? serverIds.filter((id) => id !== serverId) : [...serverIds, serverId];
    setServerIds(next);
    const selected = servers.filter((server) => next.includes(server.id));
    const derivedEntry = selected.find((server) => server.roles === "entry" || server.roles === "both");
    if (derivedEntry) setEntryServerId(String(derivedEntry.id));
    setExitIds(exits.filter((exit) => exit.server_id && next.includes(exit.server_id)).map((exit) => exit.id));
  }

  const save = useMutation({
    mutationFn: () => {
      if (!group) throw new Error("Группа не выбрана");
      return api.groups.update(group.id, {
        name: name.trim(),
        description: description.trim() || null,
        color,
        tags: splitTags(tagsText),
        server_ids: serverIds,
        entry_server_id: entryServerId === "any" ? null : Number(entryServerId),
        exit_ids: exitIds,
        client_ids: clientIds,
        enabled,
      });
    },
    onSuccess: () => {
      success("Настройки группы сохранены");
      onSaved();
      onOpenChange(false);
    },
    onError: (mutationError) => setError(errorMessage(mutationError)),
  });

  const toggleSite = useMutation({
    mutationFn: ({ rule, value }: { rule: SiteRule; value: boolean }) => api.sites.update(rule.id, { enabled: value }),
    onSuccess: () => invalidateSites(),
    onError: (mutationError) => toastError("Не удалось изменить правило", errorMessage(mutationError)),
  });

  const removeSite = useMutation({
    mutationFn: (rule: SiteRule) => api.sites.remove(rule.id),
    onSuccess: () => { success("Правило удалено"); invalidateSites(); },
    onError: (mutationError) => toastError("Не удалось удалить правило", errorMessage(mutationError)),
  });

  function invalidateSites() {
    if (group) void queryClient.invalidateQueries({ queryKey: queryKeys.groupSites(group.id) });
    void queryClient.invalidateQueries({ queryKey: queryKeys.sites });
    void queryClient.invalidateQueries({ queryKey: queryKeys.routingProfile });
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    if (!name.trim()) return setError("Укажите название группы");
    save.mutate();
  }

  if (!group) return null;

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent className="max-h-[94vh] max-w-4xl overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <span className="flex size-9 items-center justify-center rounded-[14px] border border-border bg-card-alt text-muted-foreground">
                <Settings2 className="size-4.5" aria-hidden />
              </span>
              Настройки группы «{group.name}»
            </DialogTitle>
            <DialogDescription>
              Всё внутри группы применяется только к её клиентам: маршрут по умолчанию, сайты, выходы и состав.
            </DialogDescription>
          </DialogHeader>

          <Tabs value={tab} onValueChange={setTab}>
            <TabsList className="flex w-full">
              <TabsTrigger value="general">Основное</TabsTrigger>
              <TabsTrigger value="route">Маршрут</TabsTrigger>
              <TabsTrigger value="sites">Сайты</TabsTrigger>
              <TabsTrigger value="clients">Клиенты</TabsTrigger>
            </TabsList>

            <form onSubmit={handleSubmit}>
              <TabsContent value="general" className="space-y-4 pt-3">
                <div className="grid gap-4 sm:grid-cols-[1fr_auto]">
                  <FormField label="Название" htmlFor="gs-name" required>
                    <Input id="gs-name" value={name} onChange={(event) => setName(event.target.value)} />
                  </FormField>
                  <FormField label="Цвет">
                    <div className="flex items-center gap-2">
                      <input type="color" aria-label="Цвет группы" value={color} onChange={(event) => setColor(event.target.value)} className="size-10 cursor-pointer rounded-md border bg-transparent p-1" />
                      <div className="flex flex-wrap gap-1">
                        {GROUP_COLORS.map((preset) => (
                          <button key={preset} type="button" aria-label={`Цвет ${preset}`} onClick={() => setColor(preset)} className="size-5 rounded-full border-2 border-transparent hover:scale-110" style={{ backgroundColor: preset }} />
                        ))}
                      </div>
                    </div>
                  </FormField>
                </div>
                <FormField label="Теги" htmlFor="gs-tags" hint="Через запятую">
                  <Input id="gs-tags" value={tagsText} onChange={(event) => setTagsText(event.target.value)} />
                </FormField>
                <FormField label="Описание" htmlFor="gs-description">
                  <Textarea id="gs-description" rows={2} value={description} onChange={(event) => setDescription(event.target.value)} />
                </FormField>
                <div className="flex items-center justify-between gap-3 rounded-[14px] border border-border bg-card-alt p-4">
                  <div>
                    <p className="text-sm font-medium">Группа включена</p>
                    <p className="text-xs text-muted-foreground">Выключенная группа не участвует в маршрутизации</p>
                  </div>
                  <Switch checked={enabled} onCheckedChange={setEnabled} />
                </div>
              </TabsContent>

              <TabsContent value="route" className="space-y-4 pt-3">
                <div className="space-y-2">
                  <p className="text-sm font-medium">Серверы группы</p>
                  <div className="max-h-56 overflow-y-auto rounded-[14px] border border-border bg-card-alt/60">
                    {servers.map((server) => {
                      const checked = serverIds.includes(server.id);
                      return (
                        <label key={server.id} className="flex cursor-pointer items-center gap-3 border-b border-border px-3 py-2 text-sm last:border-b-0 hover:bg-accent">
                          <Checkbox checked={checked} onCheckedChange={() => toggleServer(server.id)} />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate font-medium">{server.name}</span>
                            <span className="block truncate text-xs text-muted-foreground">{server.host} · {roleLabel(server.roles)} · {regionLabel(server.region)}</span>
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </div>
                <FormField label="Entry-узел">
                  <Select value={entryServerId} onValueChange={setEntryServerId}>
                    <SelectTrigger aria-label="Entry-узел группы"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="any">Любой entry</SelectItem>
                      {entryServers.map((server) => <SelectItem key={server.id} value={String(server.id)}>{server.name}</SelectItem>)}
                    </SelectContent>
                  </Select>
                </FormField>
                <div className="space-y-2">
                  <p className="text-sm font-medium">Выходы группы</p>
                  <AllowlistPicker exits={exits} value={exitIds} onChange={setExitIds} />
                </div>
              </TabsContent>

              <TabsContent value="clients" className="space-y-3 pt-3">
                <p className="text-sm text-muted-foreground">Клиенты группы используют её правила сайтов, выходы и entry. Один клиент — одна группа.</p>
                <div className="max-h-72 overflow-y-auto rounded-[14px] border border-border bg-card-alt/60">
                  {clients.length === 0 ? <p className="px-3 py-4 text-sm text-muted-foreground">Клиентов пока нет.</p> : clients.map((client) => {
                    const checked = clientIds.includes(client.id);
                    return (
                      <label key={client.id} className="flex cursor-pointer items-center gap-3 border-b border-border px-3 py-2 text-sm last:border-b-0 hover:bg-accent">
                        <Checkbox checked={checked} onCheckedChange={() => setClientIds((current) => checked ? current.filter((id) => id !== client.id) : [...current, client.id])} />
                        <span className="min-w-0 flex-1">
                          <span className="block truncate font-medium">{client.name}</span>
                          <span className="block truncate font-mono text-xs text-muted-foreground">{client.email_tag}</span>
                        </span>
                        {client.group_id && client.group_id !== group.id ? <Badge variant="warning">в другой группе</Badge> : null}
                      </label>
                    );
                  })}
                </div>
              </TabsContent>

              {error ? <Alert variant="destructive" className="mt-3"><CircleAlert aria-hidden /><AlertDescription>{error}</AlertDescription></Alert> : null}

              <DialogFooter className="mt-4">
                <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>Закрыть</Button>
                <Button type="submit" disabled={save.isPending}>
                  {save.isPending ? <Loader2 className="animate-spin" /> : null}
                  Сохранить настройки
                </Button>
              </DialogFooter>
            </form>

            <TabsContent value="sites" className="space-y-3 pt-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm text-muted-foreground">Эти правила действуют только для клиентов группы «{group.name}» и срабатывают раньше глобальных.</p>
                <Button type="button" size="sm" onClick={() => { setEditingSite(null); setSiteDialogOpen(true); }}>
                  <Plus />Добавить сайт
                </Button>
              </div>
              {siteRules.isLoading ? (
                <div className="flex justify-center py-8"><Loader2 className="animate-spin text-muted-foreground" /></div>
              ) : siteRules.isError ? (
                <Alert variant="destructive"><CircleAlert aria-hidden /><AlertDescription>{errorMessage(siteRules.error)}</AlertDescription></Alert>
              ) : (siteRules.data ?? []).length === 0 ? (
                <div className="rounded-[14px] border border-dashed border-border bg-card-alt/60 p-6 text-center text-sm text-muted-foreground">У группы пока нет своих правил сайтов. Добавь, например, Anthropic или OpenAI.</div>
              ) : (
                <div className="space-y-2">
                  {(siteRules.data ?? []).map((rule) => (
                    <div key={rule.id} className="flex flex-wrap items-start gap-3 rounded-[14px] border border-border bg-card-alt/60 p-4">
                      <Globe2 className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium">{rule.name}</span>
                          <Badge variant="muted">{matchTypeLabel(rule.match_type)}</Badge>
                          {!rule.enabled ? <Badge variant="muted">выключено</Badge> : null}
                        </div>
                        <div className="flex flex-wrap gap-1">
                          {rule.values.slice(0, 6).map((value) => <Badge key={value} variant="outline" className="font-mono font-normal">{value}</Badge>)}
                          {rule.values.length > 6 ? <Badge variant="muted">+{rule.values.length - 6}</Badge> : null}
                        </div>
                        <p className="text-xs text-muted-foreground">Выходы: {rule.allowed_exit_ids.map((id) => exits.find((exit) => exit.id === id)?.label ?? id).join(", ")}</p>
                      </div>
                      <div className="flex items-center gap-1">
                        <Switch checked={rule.enabled} onCheckedChange={(value) => toggleSite.mutate({ rule, value })} aria-label={`Включить правило ${rule.name}`} />
                        <Button type="button" variant="ghost" size="icon" onClick={() => { setEditingSite(rule); setSiteDialogOpen(true); }} aria-label={`Изменить ${rule.name}`}><Pencil className="size-4" /></Button>
                        <Button type="button" variant="ghost" size="icon" className="text-muted-foreground hover:text-destructive" onClick={() => removeSite.mutate(rule)} aria-label={`Удалить ${rule.name}`}><Trash2 className="size-4" /></Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </TabsContent>
          </Tabs>
        </DialogContent>
      </Dialog>

      <GroupSiteRuleDialog open={siteDialogOpen} onOpenChange={(next) => { setSiteDialogOpen(next); if (!next) setEditingSite(null); }} groupId={group.id} rule={editingSite} exits={exits} onSaved={invalidateSites} />
    </>
  );
}
