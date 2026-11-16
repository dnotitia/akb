import { useEffect, useRef, useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { KeyRound, RotateCw, Trash2 } from "lucide-react";
import { authSessionSnapshot, isCurrentAuthSession, type AuthSessionSnapshot } from "@/lib/api";
import { canonicalScope, revokeIssuedPat, type PatMetadata } from "@/lib/api-pat-issuance";
import { replacementDraft, scopeSummary, type PatDraft } from "@/lib/pat-draft";
import { formatDate, timeAgo } from "@/lib/utils";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { EmptyState } from "@/components/empty-state";
import { ConnectionSetup } from "@/components/connection-setup";

import { LoadingState, InlineLoadingState } from "@/components/ui/loading-state";
import { Skeleton } from "@/components/ui/skeleton";
import { SettingsHeading } from "./settings-ui";
import { ConnectedApps } from "./connected-apps";
import type { AIConnection } from "@/lib/api-connections";

export type PAT = PatMetadata;
interface Props {
  pats: PAT[] | null; patsError: boolean; patsLoading?: boolean; mcpOauthEnabled: boolean; onReloadPats: () => void | Promise<boolean>;
  onDirtyChange?: (dirty: boolean) => void; onBusyChange?: (busy: boolean) => void;
  ownsOperation?: () => boolean;
  visible?: boolean;
  initialView?: ConnectionView;
}
export type ConnectionView = "setup" | "apps" | "keys";
export function TokensSection({ pats, patsError, patsLoading = false, mcpOauthEnabled, onReloadPats, onDirtyChange, onBusyChange, ownsOperation, visible = true, initialView = "setup" }: Props) {
  const [view, setView] = useState(initialView);
  const [revokedIds, setRevokedIds] = useState<string[]>([]);
  const visiblePats = pats?.filter(token => !revokedIds.includes(token.token_id));
  const [invalidatedTokenId, setInvalidatedTokenId] = useState<string>();
  const [setupDirty, setSetupDirty] = useState(false);
  const [setupBusy, setSetupBusy] = useState(false);
  const [replacement, setReplacement] = useState<{ token: PAT; draft: PatDraft; snapshot: AuthSessionSnapshot } | null>(null);
  const [replacementDirty, setReplacementDirty] = useState(false);
  const [replacementBusy, setReplacementBusy] = useState(false);
  const [replacementCreated, setReplacementCreated] = useState(false);
  const [originalRevoked, setOriginalRevoked] = useState(false);
  const [closeReplacement, setCloseReplacement] = useState(false);
  const [pendingRevoke, setPendingRevoke] = useState<{ token: PAT; snapshot: AuthSessionSnapshot } | null>(null);
  const [revoking, setRevoking] = useState(false);
  const revokePending = useRef(false);
  const [notice, setNotice] = useState("");
  const [connectionsRevision, setConnectionsRevision] = useState(0);
  const patForConnection = (connection: AIConnection) => connection.auth_kind === "pat" && connection.token_id ? visiblePats?.find(token => token.token_id === connection.token_id) : undefined;
  function disconnect(connection: AIConnection) {
    const token = patForConnection(connection);
    if (token) setPendingRevoke({ token, snapshot: authSessionSnapshot() });
  }
  useEffect(() => { onDirtyChange?.(setupDirty || replacementDirty); }, [setupDirty, replacementDirty, onDirtyChange]);
  useEffect(() => { onBusyChange?.(setupBusy || replacementBusy || revoking); }, [setupBusy, replacementBusy, revoking, onBusyChange]);
  useEffect(() => () => { onDirtyChange?.(false); onBusyChange?.(false); }, [onDirtyChange, onBusyChange]);
  useEffect(() => {
    if (!replacement) return;
    const check = () => { if (!isCurrentAuthSession(replacement.snapshot)) { setReplacement(null); setReplacementCreated(false); setNotice("Your sign-in session changed. Review token management again."); } };
    window.addEventListener("focus", check); window.addEventListener("storage", check);
    const timer = window.setInterval(check, 1000);
    return () => { window.removeEventListener("focus", check); window.removeEventListener("storage", check); window.clearInterval(timer); };
  }, [replacement]);
  function requestCloseReplacement() {
    if (replacementBusy || revoking) return;
    if (replacementDirty) setCloseReplacement(true); else setReplacement(null);
  }
  async function revoke() {
    if (!pendingRevoke || revokePending.current) return;
    revokePending.current = true; setRevoking(true);
    try {
      await revokeIssuedPat(pendingRevoke.snapshot, pendingRevoke.token.token_id);
      if (ownsOperation?.() === false || !isCurrentAuthSession(pendingRevoke.snapshot)) return;
      setInvalidatedTokenId(pendingRevoke.token.token_id);
      if (replacement?.token.token_id === pendingRevoke.token.token_id) setOriginalRevoked(true);
      setRevokedIds(ids => [...ids, pendingRevoke.token.token_id]);
      setConnectionsRevision(value => value + 1);
      setNotice("Token revoked.");
      const refreshed = await onReloadPats();
      if (ownsOperation?.() !== false && isCurrentAuthSession(pendingRevoke.snapshot) && refreshed === false) setNotice("Token revoked. The token list could not be updated; retry the list below.");
    } finally { revokePending.current = false; setRevoking(false); }
  }
  return <>
    <div className="settings-connections space-y-7">
      {notice && <Alert variant="warning">{notice}</Alert>}
      <SettingsHeading id="connection-heading" title="AI connections" description="Use your AI tool with the knowledge your account can access." />
      <Tabs value={view} onValueChange={value => setView(value === "keys" || value === "apps" ? value : "setup")}>
        <TabsList aria-label="AI connection views" className="max-w-full flex-wrap"><TabsTrigger value="setup" disabled={setupBusy || replacementBusy}>Connection setup</TabsTrigger><TabsTrigger value="apps" disabled={setupBusy || replacementBusy}>Connected apps</TabsTrigger><TabsTrigger value="keys" disabled={setupBusy || replacementBusy}>Connection keys</TabsTrigger></TabsList>
        <TabsContent value="setup" forceMount hidden={view !== "setup"} inert={view !== "setup"}>
        <div id="setup-guide-body"><ConnectionSetup ownsOperation={ownsOperation} layout="settings" mcpOauthEnabled={mcpOauthEnabled} onTokenCreated={onReloadPats} onDirtyChange={setSetupDirty} onBusyChange={setSetupBusy} invalidatedTokenId={invalidatedTokenId} /></div>
        </TabsContent>
        <TabsContent value="apps" forceMount hidden={view !== "apps"} inert={view !== "apps"}>
          <ConnectedApps active={visible && view === "apps"} revision={connectionsRevision} revokedTokenIds={revokedIds} canDisconnect={connection => patForConnection(connection) !== undefined} keyList={patsError ? "unavailable" : pats ? "ready" : "loading"} onDisconnect={disconnect} busy={setupBusy || replacementBusy || revoking} />
        </TabsContent>
        <TabsContent value="keys" forceMount hidden={view !== "keys"} inert={view !== "keys"}>
      <section aria-labelledby="tokens-heading" aria-busy={patsLoading}><header className="mb-3 flex items-start justify-between gap-4 border-b border-border pb-3"><div><h2 id="tokens-heading" className="text-base font-semibold">Connection keys</h2><p className="mt-1 text-sm text-foreground-muted">Manage the personal keys used by your tools. Recent use does not confirm a live connection.</p></div><Badge variant="default">{visiblePats?.length ?? "··"}</Badge></header>
        {patsLoading && pats && <InlineLoadingState label="Updating tokens" className="py-3" />}
        {patsError && pats && <Alert variant="warning">Could not update tokens. Previous tokens are shown.<Button variant="outline" loading={patsLoading} onClick={() => void onReloadPats()}>Retry</Button></Alert>}
        {patsError && !pats ? <EmptyState title="Couldn't load tokens" description="Something went wrong fetching your tokens." action={<Button variant="outline" loading={patsLoading} onClick={() => void onReloadPats()}>Retry</Button>} /> : !visiblePats ? <LoadingState label="Loading tokens" className="space-y-3 py-3">{[0, 1, 2].map(row => <Skeleton key={row} className="h-24 w-full" />)}</LoadingState> : visiblePats.length === 0 ? <EmptyState title="No connection keys yet" description="Sign-in connections work without a personal key. For a key-based connection, open Connection setup to create one." /> : <div className="divide-y divide-border overflow-hidden rounded-[var(--radius-md)] border border-border">{visiblePats.map(token => {
          const replacementOptions = replacementDraft(token);
          const expired = typeof token.expires_at === "string" && Date.parse(token.expires_at) <= Date.now();
          return <div key={token.token_id} className="flex min-w-0 flex-wrap items-center justify-between gap-3 px-4 py-3">
            <div className="flex min-w-0 flex-1 items-start gap-3"><KeyRound className="h-4 w-4 shrink-0 text-foreground-muted" aria-hidden /><div className="min-w-0 flex-1 space-y-1">
              <div className="flex flex-wrap items-center gap-2"><span className="break-all text-sm font-semibold">{token.name}</span><code className="text-xs text-foreground-muted">{token.prefix}••••</code><Badge variant={expired ? "warning" : "default"}>{expired ? "Expired" : token.expires_at === undefined ? "Expiration unknown" : "Active"}</Badge><span className="text-xs text-foreground-muted">{token.key_class === "pat" ? "PAT" : token.key_class === "service" ? "Service key" : "Credential type unknown"}</span></div>
              <p className="break-words text-xs text-foreground-muted">{token.scopes?.length ? `Permissions: ${token.scopes.join(" + ")}` : "Permissions unknown"} · {scopeSummary(canonicalScope(token.vault_scope))}</p>
              <p className="text-xs text-foreground-muted">{token.expires_at === null ? "No expiration" : token.expires_at === undefined ? "Expiration unavailable" : `${expired ? "Expired" : "Expires"} ${formatDate(token.expires_at)}`}</p>
              <p className="text-xs text-foreground-muted">Created {timeAgo(token.created_at)} · {token.last_used_at ? `Used ${timeAgo(token.last_used_at)}` : "Never used"}</p>
              {!replacementOptions && <p className="text-xs text-foreground-muted">Replacement requires complete PAT metadata. Create a new token independently and revoke this one separately.</p>}
            </div></div>
            <div className="flex flex-wrap items-center gap-1"><Button variant="ghost" size="sm" disabled={!replacementOptions || setupBusy || replacementBusy || revoking} aria-label={`Replace key ${token.name}`} onClick={() => { if (replacementOptions) { setReplacement({ token, draft: replacementOptions, snapshot: authSessionSnapshot() }); setReplacementCreated(false); setOriginalRevoked(false); } }}><RotateCw className="h-3 w-3" aria-hidden />Replace</Button><Button variant="ghost" size="sm" disabled={setupBusy || replacementBusy || revoking} aria-label={`Revoke key ${token.name}`} onClick={() => setPendingRevoke({ token, snapshot: authSessionSnapshot() })}><Trash2 className="h-3 w-3" aria-hidden />Revoke</Button></div>
          </div>;
        })}</div>}
      </section>
        </TabsContent>
      </Tabs>
    </div>
    <Dialog open={replacement !== null} onOpenChange={open => { if (!open) requestCloseReplacement(); }}><DialogContent hidden={!visible} className="settings-studio max-h-[90dvh] max-w-3xl overflow-y-auto"><DialogHeader><DialogTitle>Replace key {replacement?.token.name}</DialogTitle><DialogDescription>Review expiration, permissions and Vault write restrictions before creating a replacement. The original is retained.</DialogDescription></DialogHeader>
      {replacement && <ConnectionSetup ownsOperation={ownsOperation} layout="settings" key={replacement.token.token_id} mcpOauthEnabled={false} initialDraft={replacement.draft} replacement onTokenCreated={onReloadPats} onDirtyChange={setReplacementDirty} onBusyChange={setReplacementBusy} invalidatedTokenId={invalidatedTokenId} onReceipt={() => setReplacementCreated(true)} />}
      {replacementCreated && <Alert variant="info">{originalRevoked ? "The original token was revoked. Keep the replacement secret somewhere private." : "Both tokens now exist. Update your agents, save the replacement, then explicitly revoke the original."}</Alert>}
      <DialogFooter><Button variant="outline" disabled={replacementBusy || revoking} onClick={requestCloseReplacement}>Close replacement</Button>{replacementCreated && !originalRevoked && replacement && <Button variant="destructive" disabled={replacementBusy || revoking} onClick={() => setPendingRevoke({ token: replacement.token, snapshot: replacement.snapshot })}>Revoke original key</Button>}</DialogFooter>
    </DialogContent></Dialog>
    <ConfirmDialog open={visible && pendingRevoke !== null} onOpenChange={open => { if (!open) setPendingRevoke(null); }} title={pendingRevoke ? `Revoke "${pendingRevoke.token.name}"?` : "Revoke key?"} description="Any agent using this token will lose access immediately. This cannot be undone. Other tokens stay active." confirmLabel="Revoke key" variant="destructive" busy={revoking} onConfirm={revoke} />
    <ConfirmDialog open={visible && closeReplacement} onOpenChange={setCloseReplacement} title="Have you saved your replacement?" description="Closing discards draft changes and the one-time replacement secret. It does not revoke either token." confirmLabel="I've saved it — close" onConfirm={() => { setReplacement(null); setCloseReplacement(false); }} />
  </>;
}
