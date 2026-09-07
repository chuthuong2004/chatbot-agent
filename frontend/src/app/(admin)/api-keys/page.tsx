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
  listDomains,
  revokeApiKey,
  setApiKeyAgents,
  setApiKeyDomains,
} from "@/lib/api";
import type { Agent, ApiKey, Domain } from "@/lib/types";
import { cn } from "@/lib/utils";

interface CreateFormState {
  name: string;
  rateLimitPerMinute: string;
  allAgents: boolean;
  agentIds: string[];
  documentsWrite: boolean;
  domainIds: string[];
}

const EMPTY_FORM: CreateFormState = {
  name: "",
  rateLimitPerMinute: "",
  // Everything empty by default, and that is the whole point: a key created
  // without asking for a scope reaches nothing — not everything, which is what
  // "no scope recorded" used to mean.
  allAgents: false,
  agentIds: [],
  documentsWrite: false,
  domainIds: [],
};

function toggleId(ids: string[], id: string): string[] {
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
}

export default function ApiKeysPage() {
  const [apiKeys, setApiKeys] = useState<ApiKey[]>([]);
  const [domains, setDomains] = useState<Domain[]>([]);
  const [agents, setAgents] = useState<Agent[]>([]);
  const [loading, setLoading] = useState(true);

  const [scopeTarget, setScopeTarget] = useState<ApiKey | null>(null);
  const [scopeAgentIds, setScopeAgentIds] = useState<string[]>([]);
  const [scopeDomainIds, setScopeDomainIds] = useState<string[]>([]);
  const [savingScope, setSavingScope] = useState(false);

  const [createOpen, setCreateOpen] = useState(false);
  const [createForm, setCreateForm] = useState<CreateFormState>(EMPTY_FORM);
  const [creating, setCreating] = useState(false);
  const [createdKey, setCreatedKey] = useState<string | null>(null);

  const [revokeTarget, setRevokeTarget] = useState<ApiKey | null>(null);
  const [revoking, setRevoking] = useState(false);

  async function refresh() {
    setLoading(true);
    // `allSettled`: the domain list is only needed to *name* a scope, so a
    // failure there must not blank the key table — same shape as agents/page.
    const [keysResult, domainsResult, agentsResult] = await Promise.allSettled([
      listApiKeys(),
      listDomains(),
      listAgents(),
    ]);
    if (keysResult.status === "fulfilled") setApiKeys(keysResult.value);
    if (domainsResult.status === "fulfilled") setDomains(domainsResult.value);
    if (agentsResult.status === "fulfilled") setAgents(agentsResult.value);

    for (const [label, result] of [
      ["API keys", keysResult],
      ["domains", domainsResult],
      ["agents", agentsResult],
    ] as const) {
      if (result.status === "rejected") {
        const err = result.reason;
        if (err instanceof ApiError && err.status !== 401) {
          toast.error(`Failed to load ${label}`, { description: err.message });
        }
      }
    }
    setLoading(false);
  }

  const domainNameById = useMemo(
    () => new Map(domains.map((d) => [d.id, d.name])),
    [domains]
  );
  const agentNameById = useMemo(
    () => new Map(agents.map((a) => [a.id, a.name])),
    [agents]
  );

  function openScopeDialog(apiKey: ApiKey) {
    setScopeTarget(apiKey);
    setScopeAgentIds(apiKey.agent_ids);
    setScopeDomainIds(apiKey.domain_ids);
  }

  async function handleSaveScope() {
    if (!scopeTarget) return;
    setSavingScope(true);
    try {
      // Sequential, not Promise.all: two separate writes, and if the second
      // fails the operator needs to know the first already landed rather than
      // guessing which half applied.
      if (!scopeTarget.all_agents) {
        await setApiKeyAgents(scopeTarget.id, { agent_ids: scopeAgentIds });
      }
      if (scopeTarget.documents_write) {
        await setApiKeyDomains(scopeTarget.id, { domain_ids: scopeDomainIds });
      }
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

  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoading(true);
      try {
        const data = await listApiKeys();
        if (!cancelled) setApiKeys(data);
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
        all_agents: createForm.allAgents,
        agent_ids: createForm.allAgents ? [] : createForm.agentIds,
        documents_write: createForm.documentsWrite,
        // Sent even when the capability is off, so the server is the one place
        // that decides what an incomplete scope means.
        domain_ids: createForm.domainIds,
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
                  <div className="flex flex-col gap-2 rounded-lg border p-3">
                    <Label className="text-sm font-medium">Chat with agents</Label>
                    <p className="text-xs text-muted-foreground">
                      Which agents this key may message and read history from. A
                      key with none of these cannot chat at all.
                    </p>
                    <button
                      type="button"
                      aria-pressed={createForm.allAgents}
                      onClick={() =>
                        setCreateForm((f) => ({ ...f, allAgents: !f.allAgents }))
                      }
                      className="flex items-center gap-2 pt-1 text-left text-sm"
                    >
                      <span
                        className={cn(
                          "flex size-4 shrink-0 items-center justify-center rounded border transition-colors",
                          createForm.allAgents
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-input bg-transparent"
                        )}
                      >
                        {createForm.allAgents ? <CheckIcon className="size-3" /> : null}
                      </span>
                      Every agent, including ones created later
                    </button>
                    {createForm.allAgents ? (
                      <p className="text-xs text-amber-600 dark:text-amber-500">
                        Blanket reach. Prefer naming the agents unless this is an
                        internal ops tool.
                      </p>
                    ) : agents.length === 0 ? (
                      <p className="text-xs text-muted-foreground">
                        No agents yet — create one first, or this key cannot chat.
                      </p>
                    ) : (
                      <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
                        {agents.map((agent) => {
                          const selected = createForm.agentIds.includes(agent.id);
                          return (
                            <button
                              key={agent.id}
                              type="button"
                              aria-pressed={selected}
                              onClick={() =>
                                setCreateForm((f) => ({
                                  ...f,
                                  agentIds: toggleId(f.agentIds, agent.id),
                                }))
                              }
                              className={cn(
                                "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                                selected
                                  ? "border-primary bg-primary text-primary-foreground"
                                  : "border-input bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground"
                              )}
                            >
                              {selected ? <CheckIcon className="size-3" /> : null}
                              {agent.name}
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>
                  <div className="flex flex-col gap-2 rounded-lg border p-3">
                    <button
                      type="button"
                      aria-pressed={createForm.documentsWrite}
                      onClick={() =>
                        setCreateForm((f) => ({
                          ...f,
                          documentsWrite: !f.documentsWrite,
                        }))
                      }
                      className="flex items-center gap-2 text-left text-sm font-medium"
                    >
                      <span
                        className={cn(
                          "flex size-4 shrink-0 items-center justify-center rounded border transition-colors",
                          createForm.documentsWrite
                            ? "border-primary bg-primary text-primary-foreground"
                            : "border-input bg-transparent"
                        )}
                      >
                        {createForm.documentsWrite ? (
                          <CheckIcon className="size-3" />
                        ) : null}
                      </span>
                      Manage documents
                    </button>
                    <p className="text-xs text-muted-foreground">
                      Lets this key upload, list and delete documents — instead of
                      handing the integration the admin credential, which can also
                      delete domains and read analytics.
                    </p>
                    {createForm.documentsWrite ? (
                      <>
                        <Label className="pt-1 text-xs">In which knowledge bases</Label>
                        {domains.length === 0 ? (
                          <p className="text-xs text-muted-foreground">
                            No domains yet — create one first, or this key reaches
                            nothing.
                          </p>
                        ) : (
                          <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
                            {domains.map((domain) => {
                              const selected = createForm.domainIds.includes(domain.id);
                              return (
                                <button
                                  key={domain.id}
                                  type="button"
                                  aria-pressed={selected}
                                  onClick={() =>
                                    setCreateForm((f) => ({
                                      ...f,
                                      domainIds: toggleId(f.domainIds, domain.id),
                                    }))
                                  }
                                  className={cn(
                                    "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                                    selected
                                      ? "border-primary bg-primary text-primary-foreground"
                                      : "border-input bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground"
                                  )}
                                >
                                  {selected ? <CheckIcon className="size-3" /> : null}
                                  {domain.name}
                                </button>
                              );
                            })}
                          </div>
                        )}
                        {createForm.domainIds.length === 0 ? (
                          <p className="text-xs text-amber-600 dark:text-amber-500">
                            Pick at least one — the capability alone reaches nothing.
                          </p>
                        ) : null}
                      </>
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
              <TableHead>Chat</TableHead>
              <TableHead>Documents</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Created</TableHead>
              <TableHead className="text-right">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {loading ? (
              <TableRow>
                <TableCell colSpan={8} className="py-8 text-center text-muted-foreground">
                  Loading API keys...
                </TableCell>
              </TableRow>
            ) : sortedKeys.length === 0 ? (
              <TableRow>
                <TableCell colSpan={8} className="py-14 text-center">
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
                    <TableCell>
                      {/*
                        The chat scope, shown next to the document scope so the
                        two are visibly separate — neither implies the other.
                      */}
                      {apiKey.all_agents ? (
                        <Badge variant="outline" className="text-amber-600 dark:text-amber-500">
                          all agents
                        </Badge>
                      ) : apiKey.agent_ids.length === 0 ? (
                        <span className="text-xs text-muted-foreground">—</span>
                      ) : (
                        <span className="text-xs text-muted-foreground">
                          {apiKey.agent_ids
                            .map((id) => agentNameById.get(id) ?? id)
                            .join(", ")}
                        </span>
                      )}
                    </TableCell>
                    <TableCell>
                      {/*
                        Both halves are shown, because either one alone means the
                        key reaches nothing — "Manage documents" with an empty
                        domain list is a permission that does not work, and an
                        operator has to be able to see that from here.
                      */}
                      {!apiKey.documents_write ? (
                        <span className="text-xs text-muted-foreground">—</span>
                      ) : apiKey.domain_ids.length === 0 ? (
                        <Badge variant="outline" className="text-amber-600 dark:text-amber-500">
                          no domains
                        </Badge>
                      ) : (
                        <span className="text-xs text-muted-foreground">
                          {apiKey.domain_ids
                            .map((id) => domainNameById.get(id) ?? id)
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
                        onClick={() => openScopeDialog(apiKey)}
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

      {/*
        Editing the scope, not just setting it at creation. Without this, taking
        one knowledge base away from a key means revoking it and reissuing —
        which means touching the integration's config for a permission change.
      */}
      <Dialog
        open={!!scopeTarget}
        onOpenChange={(open) => {
          if (!open) setScopeTarget(null);
        }}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Scope</DialogTitle>
            <DialogDescription>
              What &quot;{scopeTarget?.name}&quot; may reach. The two scopes below
              are independent — neither implies the other.
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-col gap-2">
            <Label className="text-xs">Chat with agents</Label>
            {scopeTarget?.all_agents ? (
              <p className="text-sm text-muted-foreground">
                This key has blanket reach over every agent. Narrowing it is
                revoke-and-reissue on purpose — an operator should not be able to
                quietly turn a wildcard into a list and believe the old reach is
                gone from the audit trail.
              </p>
            ) : agents.length === 0 ? (
              <p className="text-sm text-muted-foreground">No agents yet.</p>
            ) : (
              <div className="flex max-h-40 flex-wrap gap-1.5 overflow-y-auto">
                {agents.map((agent) => {
                  const selected = scopeAgentIds.includes(agent.id);
                  return (
                    <button
                      key={agent.id}
                      type="button"
                      aria-pressed={selected}
                      onClick={() => setScopeAgentIds((ids) => toggleId(ids, agent.id))}
                      className={cn(
                        "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                        selected
                          ? "border-primary bg-primary text-primary-foreground"
                          : "border-input bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground"
                      )}
                    >
                      {selected ? <CheckIcon className="size-3" /> : null}
                      {agent.name}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          <Label className="pt-2 text-xs">Manage documents in</Label>
          {!scopeTarget?.documents_write ? (
            <p className="text-sm text-muted-foreground">
              This key cannot manage documents at all, so a domain list would
              have no effect. The capability is set when the key is created —
              create a new key to grant it.
            </p>
          ) : domains.length === 0 ? (
            <p className="text-sm text-muted-foreground">No domains yet.</p>
          ) : (
            <div className="flex max-h-56 flex-wrap gap-1.5 overflow-y-auto">
              {domains.map((domain) => {
                const selected = scopeDomainIds.includes(domain.id);
                return (
                  <button
                    key={domain.id}
                    type="button"
                    aria-pressed={selected}
                    onClick={() => setScopeDomainIds((ids) => toggleId(ids, domain.id))}
                    className={cn(
                      "inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                      selected
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-input bg-transparent text-muted-foreground hover:bg-muted hover:text-foreground"
                    )}
                  >
                    {selected ? <CheckIcon className="size-3" /> : null}
                    {domain.name}
                  </button>
                );
              })}
            </div>
          )}

          {scopeTarget?.documents_write && scopeDomainIds.length === 0 ? (
            <p className="text-xs text-amber-600 dark:text-amber-500">
              Saving with none selected removes this key&apos;s document access.
            </p>
          ) : null}

          <DialogFooter>
            <Button
              onClick={handleSaveScope}
              // Enabled when EITHER half is editable. Gating on
              // `documents_write` alone made the agent list unsaveable on every
              // chat-only key — which is most of them.
              disabled={
                savingScope ||
                (!!scopeTarget?.all_agents && !scopeTarget?.documents_write)
              }
            >
              {savingScope ? <Loader2Icon className="animate-spin" /> : null}
              Save scope
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
