"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import { toast } from "sonner";
import {
  AlertTriangleIcon,
  CheckIcon,
  CopyIcon,
  KeyRoundIcon,
  Loader2Icon,
  Plus,
  ShieldIcon,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  ApiError,
  createApiKey,
  listAgents,
  listApiKeys,
  revokeApiKey,
  setApiKeyAgents,
} from "@/lib/api";
import type { Agent, ApiKey } from "@/lib/types";
import { cn } from "@/lib/utils";

interface CreateFormState {
  name: string;
  rateLimitPerMinute: string;
  /** Agents this key may call. Empty + allAgents false = the key reaches nothing. */
  agentIds: string[];
  allAgents: boolean;
}

const EMPTY_FORM: CreateFormState = {
  name: "",
  rateLimitPerMinute: "",
  agentIds: [],
  allAgents: false,
};

function toggleId(ids: string[], id: string): string[] {
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
}

/** Chip list of agents — same control the agents page uses for domains, so
 *  "pick some of these" looks the same wherever it appears. */
function AgentPicker({
  agents,
  selected,
  disabled = false,
  onToggle,
}: {
  agents: Agent[];
  selected: string[];
  disabled?: boolean;
  onToggle: (id: string) => void;
}) {
  if (agents.length === 0) {
    return <p className="text-xs text-muted-foreground">No agents yet.</p>;
  }
  return (
    <div className="flex max-h-48 flex-wrap gap-1.5 overflow-y-auto pt-1">
      {agents.map((agent) => {
        const isSelected = selected.includes(agent.id);
        return (
          <button
            key={agent.id}
            type="button"
            aria-pressed={isSelected}
            disabled={disabled}
            onClick={() => onToggle(agent.id)}
            className={cn(
              "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
              disabled && "opacity-40",
              isSelected
                ? "border-primary bg-primary text-primary-foreground"
                : "border-input bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground"
            )}
          >
            {isSelected ? <CheckIcon className="size-3" /> : null}
            {agent.name}
          </button>
        );
      })}
    </div>
  );
}

export default function ApiKeysPage() {
  const [apiKeys, setApiKeys] = useState<ApiKey[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [loading, setLoading] = useState(true);

  const [scopeTarget, setScopeTarget] = useState<ApiKey | null>(null);
  const [scopeIds, setScopeIds] = useState<string[]>([]);
  const [savingScope, setSavingScope] = useState(false);

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState<CreateFormState>(EMPTY_FORM);
  const [creating, setCreating] = useState(false);
  const [createdKey, setCreatedKey] = useState<string | null>(null);

  const [revokeTarget, setRevokeTarget] = useState<ApiKey | null>(null);
  const [revoking, setRevoking] = useState(false);

  async function refresh() {
    setLoading(true);
    try {
      const [data, agentList] = await Promise.all([listApiKeys(), listAgents()]);
      setApiKeys(data);
      setAgents(agentList);
    } catch (err) {
      if (err instanceof ApiError && err.status !== 401) {
        toast.error("Failed to load API keys", { description: err.message });
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const [data, agentList] = await Promise.all([listApiKeys(), listAgents()]);
        if (!cancelled) {
          setApiKeys(data);
          setAgents(agentList);
        }
      } catch (err) {
        if (!cancelled && err instanceof ApiError && err.status !== 401) {
          toast.error("Failed to load API keys", { description: err.message });
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const agentNameById = useMemo(
    () => new Map(agents.map((a) => [a.id, a.name] as const)),
    [agents]
  );

  const sortedKeys = useMemo(
    () =>
      [...apiKeys].sort(
        (a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime()
      ),
    [apiKeys]
  );

  function closeCreateDialog(open: boolean) {
    setCreateOpen(open);
    if (!open) {
      setCreateForm(EMPTY_FORM);
      setCreatedKey(null);
    }
  }

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCreating(true);
    try {
      const rateLimit = createForm.rateLimitPerMinute.trim();
      const response = await createApiKey({
        name: createForm.name.trim(),
        rate_limit_per_minute: rateLimit ? Number(rateLimit) : undefined,
        agent_ids: createForm.allAgents ? [] : createForm.agentIds,
        all_agents: createForm.allAgents,
      });
      setCreatedKey(response.key);
      toast.success("API key created");
      refresh();
    } catch (err) {
      if (err instanceof ApiError) {
        toast.error("Failed to create API key", { description: err.message });
      }
    } finally {
      setCreating(false);
    }
  }

  async function handleCopy(key: string) {
    try {
      await navigator.clipboard.writeText(key);
      toast.success("Copied to clipboard");
    } catch {
      toast.error("Could not copy to clipboard");
    }
  }

  async function handleSaveScope() {
    if (!scopeTarget) return;
    setSavingScope(true);
    try {
      await setApiKeyAgents(scopeTarget.id, { agent_ids: scopeIds });
      toast.success("Scope updated");
      setScopeTarget(null);
      refresh();
    } catch (err) {
      if (err instanceof ApiError) {
        toast.error("Failed to update scope", { description: err.message });
      }
    } finally {
      setSavingScope(false);
    }
  }

  async function handleRevoke() {
    if (!revokeTarget) return;
    setRevoking(true);
    try {
      await revokeApiKey(revokeTarget.id);
      toast.success("API key revoked");
      setRevokeTarget(null);
      refresh();
    } catch (err) {
      if (err instanceof ApiError) {
        toast.error("Failed to revoke API key", { description: err.message });
      }
    } finally {
      setRevoking(false);
    }
  }

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="font-heading text-3xl tracking-tight">API Keys</h1>
          <p className="text-sm text-muted-foreground">
            Manage the integration apps (mobile app, website widget, bot...)
            allowed to call the chat webhook.
          </p>
        </div>
        <Dialog open={createOpen} onOpenChange={closeCreateDialog}>
          <DialogTrigger render={<Button><Plus />New API key</Button>} />
          <DialogContent>
            {createdKey ? (
              <>
                <DialogHeader>
                  <DialogTitle>API key created</DialogTitle>
                  <DialogDescription>
                    Copy this key now — it will not be shown again.
                  </DialogDescription>
                </DialogHeader>
                <div className="flex items-center gap-2 rounded-md border border-primary/40 bg-primary/5 px-3 py-2 font-mono text-sm">
                  <span className="flex-1 truncate">{createdKey}</span>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon-sm"
                    aria-label="Copy key"
                    onClick={() => handleCopy(createdKey)}
                  >
                    <CopyIcon />
                  </Button>
                </div>
                <p className="flex items-start gap-2 text-sm text-muted-foreground">
                  <AlertTriangleIcon className="mt-0.5 size-4 shrink-0 text-amber-500" />
                  Store this key securely. Anyone with it can call the webhook
                  as this app.
                </p>
                <DialogFooter>
                  <Button type="button" onClick={() => closeCreateDialog(false)}>
                    Done
                  </Button>
                </DialogFooter>
              </>
            ) : (
              <>
                <DialogHeader>
                  <DialogTitle>New API key</DialogTitle>
                  <DialogDescription>
                    Create a key for a new integration app. It is shown once.
                  </DialogDescription>
                </DialogHeader>
                <form onSubmit={handleCreate} className="flex flex-col gap-4">
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="create-name">App name</Label>
                    <Input
                      id="create-name"
                      placeholder="e.g. Website widget"
                      value={createForm.name}
                      onChange={(e) =>
                        setCreateForm((f) => ({ ...f, name: e.target.value }))
                      }
                      required
                      autoFocus
                    />
                  </div>
                  <div className="flex flex-col gap-2">
                    <Label htmlFor="create-rate-limit">
                      Rate limit per minute (optional)
                    </Label>
                    <Input
                      id="create-rate-limit"
                      type="number"
                      min={1}
                      placeholder="Uses server default if empty"
                      value={createForm.rateLimitPerMinute}
                      onChange={(e) =>
                        setCreateForm((f) => ({
                          ...f,
                          rateLimitPerMinute: e.target.value,
                        }))
                      }
                    />
                  </div>
                  <div className="flex flex-col gap-2">
                    <Label>Agents this key may call</Label>
                    {/* Closed by default: a key with no scope reaches nothing.
                        Before this existed, any valid key could call every
                        agent — and read every domain that agent serves. */}
                    <label className="flex items-center gap-2 text-sm">
                      <input
                        type="checkbox"
                        className="size-4 accent-primary"
                        checked={createForm.allAgents}
                        onChange={(e) =>
                          setCreateForm((f) => ({ ...f, allAgents: e.target.checked }))
                        }
                      />
                      All agents (including ones created later)
                    </label>
                    <AgentPicker
                      agents={agents}
                      selected={createForm.agentIds}
                      disabled={createForm.allAgents}
                      onToggle={(id) =>
                        setCreateForm((f) => ({ ...f, agentIds: toggleId(f.agentIds, id) }))
                      }
                    />
                    {!createForm.allAgents && createForm.agentIds.length === 0 ? (
                      <p className="flex items-start gap-2 text-xs text-amber-600">
                        <AlertTriangleIcon className="mt-0.5 size-3.5 shrink-0" />
                        With no agent selected this key cannot call anything yet.
                      </p>
                    ) : null}
                  </div>
                  <DialogFooter>
                    <Button type="submit" disabled={creating}>
                      {creating ? <Loader2Icon className="animate-spin" /> : null}
                      Create key
                    </Button>
                  </DialogFooter>
                </form>
              </>
            )}
          </DialogContent>
        </Dialog>
      </div>

      <div className="rounded-xl border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>App name</TableHead>
              <TableHead>Key prefix</TableHead>
              <TableHead>Rate limit / min</TableHead>
              <TableHead>Agents</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Created</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading ? (
              <TableRow>
                <TableCell colSpan={7} className="py-8 text-center text-muted-foreground">
                  Loading API keys...
                </TableCell>
              </TableRow>
            ) : sortedKeys.length === 0 ? (
              <TableRow>
                <TableCell colSpan={7} className="py-14 text-center">
                  <div className="flex flex-col items-center gap-2 text-muted-foreground">
                    <KeyRoundIcon className="size-6 opacity-50" />
                    <p className="text-sm">
                      No API keys yet. Create one to allow an app to call the webhook.
                    </p>
                  </div>
                </TableCell>
              </TableRow>
            ) : (
              sortedKeys.map((apiKey) => {
                const revoked = !!apiKey.revoked_at;
                return (
                  <TableRow
                    key={apiKey.id}
                    className="border-l-2 border-l-transparent transition-colors hover:border-l-primary hover:bg-accent/30"
                  >
                    <TableCell className="font-medium">
                      <span className="flex items-center gap-1.5">
                        <KeyRoundIcon className="size-3.5 text-muted-foreground" />
                        {apiKey.name}
                      </span>
                    </TableCell>
                    <TableCell className="font-mono text-muted-foreground">
                      {apiKey.key_prefix}…
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {apiKey.rate_limit_per_minute ?? "default"}
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {apiKey.all_agents ? (
                        // Nói thẳng ra, vì đây chính là quyền mà lỗ hổng cũ cho
                        // mọi key một cách âm thầm.
                        <Badge variant="outline" className="gap-1">
                          <ShieldIcon className="size-3" />
                          All agents
                        </Badge>
                      ) : apiKey.agent_ids.length === 0 ? (
                        <span className="text-xs text-amber-600">No access</span>
                      ) : (
                        <span className="text-xs">
                          {apiKey.agent_ids
                            .map((id) => agentNameById.get(id) ?? id)
                            .join(", ")}
                        </span>
                      )}
                    </TableCell>
                    <TableCell>
                      <Badge variant={revoked ? "destructive" : "secondary"}>
                        {revoked ? "Revoked" : "Active"}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {new Date(apiKey.created_at).toLocaleDateString()}
                    </TableCell>
                    <TableCell className="text-right">
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={revoked}
                        onClick={() => {
                          setScopeTarget(apiKey);
                          setScopeIds(apiKey.agent_ids);
                        }}
                      >
                        Scope
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={revoked}
                        onClick={() => setRevokeTarget(apiKey)}
                      >
                        Revoke
                      </Button>
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </div>

      <Dialog
        open={!!scopeTarget}
        onOpenChange={(open) => !open && setScopeTarget(null)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Agent scope</DialogTitle>
            <DialogDescription>
              {scopeTarget
                ? `Which agents "${scopeTarget.name}" may call. A key can only reach the agents listed here.`
                : ""}
            </DialogDescription>
          </DialogHeader>

          {scopeTarget?.all_agents ? (
            /* Wildcard keys are the ones migrated from before the scope existed.
               Listing agents here would look like it narrowed them, and it would
               not: `all_agents` short-circuits the check. Say so instead. */
            <p className="flex items-start gap-2 text-sm text-muted-foreground">
              <ShieldIcon className="mt-0.5 size-4 shrink-0 text-amber-500" />
              This key is marked <strong className="mx-1">all agents</strong>, so
              a list has no effect. Revoke it and issue a scoped key to narrow it
              down.
            </p>
          ) : (
            <AgentPicker
              agents={agents}
              selected={scopeIds}
              onToggle={(id) => setScopeIds((prev) => toggleId(prev, id))}
            />
          )}

          <DialogFooter>
            <Button
              type="button"
              disabled={savingScope || !!scopeTarget?.all_agents}
              onClick={handleSaveScope}
            >
              {savingScope ? <Loader2Icon className="animate-spin" /> : null}
              Save scope
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={!!revokeTarget}
        onOpenChange={(open) => !open && setRevokeTarget(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Revoke API key?</AlertDialogTitle>
            <AlertDialogDescription>
              &quot;{revokeTarget?.name}&quot; will no longer be able to call the
              webhook. This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/80"
              onClick={handleRevoke}
              disabled={revoking}
            >
              {revoking ? <Loader2Icon className="animate-spin" /> : null}
              Revoke
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
