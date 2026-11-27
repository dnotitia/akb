import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, Box, FileText, FolderPlus, Plus, Star } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Panel } from "@/components/ui/panel";
import { Badge } from "@/components/ui/badge";
import { Alert } from "@/components/ui/alert";
import { LoadingState } from "@/components/ui/loading-state";
import { RelativeTime } from "@/components/ui/relative-time";
import { HomeConnectionInvitation } from "@/components/home-connection-invitation";
import { QuickstartDialog } from "@/components/quickstart-dialog";
import { HomeWorkspaceSummary } from "@/components/home-workspace-summary";
import { VaultCreateDialog } from "@/components/vault-create-dialog";
import { HomeRecentUpdates } from "@/components/home-recent-updates";
import type { VaultRow } from "@/components/vault-list";
import { useVaultFavorites } from "@/hooks/use-vault-favorites";
import { useAccessVerification, useCurrentUser } from "@/contexts/current-user-context";
import { listPATs, getAuthConfig, type AuthConfig } from "@/lib/api";
import { useHomeVaultDirectory, useHomeVaultMetrics, type VaultMetrics } from "@/hooks/use-home-inventory";
import { readRecentDocumentViews, type RecentDocumentView } from "@/lib/recent-document-views";
import { firstRunGuideSeen, rememberConnectionInvitationSeen, rememberFirstRunGuideSeen } from "@/lib/home-guide-seen";

const PREVIEW_LIMIT = 4;
const focus = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background";
const cardGrid = "grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4";

export default function HomePage() {
  const user = useCurrentUser();
  const access = useAccessVerification();
  // Personal history and pending requests must never survive an account switch.
  return <HomeWorkspace key={user?.user_id ?? "anonymous"} userId={user?.user_id ?? ""} accessChecking={access.checking} accessRevision={access.revision} />;
}

function HomeWorkspace({ userId, accessChecking, accessRevision }: { userId: string; accessChecking: boolean; accessRevision: number }) {
  const location = useLocation();
  const navigate = useNavigate();
  const { directory, vaults, loading, error } = useHomeVaultDirectory(userId, accessChecking, accessRevision);
  const [summaryRevision, setSummaryRevision] = useState(0);
  const [recentViews, setRecentViews] = useState<RecentDocumentView[]>([]);
  const { isFavorite, toggleFavorite, favOrder } = useVaultFavorites();
  const [connection, setConnection] = useState<"loading" | "unused" | "used" | "unknown">("loading");
  const [oauthEnabled, setOauthEnabled] = useState(false);
  const [setupAvailable, setSetupAvailable] = useState(false);
  const [authConfig, setAuthConfig] = useState<AuthConfig | null>(null);
  const [firstRunOpen, setFirstRunOpen] = useState(false);
  const [firstRunStarted, setFirstRunStarted] = useState(false);
  const [connectOpen, setConnectOpen] = useState(false);
  const connectTrigger = useRef<HTMLButtonElement | null>(null);
  const firstRunOffered = useRef(false);
  const [createOpen, setCreateOpen] = useState(false);
  const createTrigger = useRef<HTMLButtonElement | null>(null);

  function refreshVaults() {
    // Explicit retries/mutations refresh both independently scoped snapshots.
    // Initial directory completion must not restart the already running total.
    setSummaryRevision(revision => revision + 1);
    void directory.refetch();
  }

  useEffect(() => {
    let cancelled = false;
    // Token presence suppresses the optional nudge; it is not agent-health proof.
    listPATs().then(data => {
      if (cancelled) return;
      setConnection(Array.isArray(data.tokens) ? data.tokens.length > 0 ? "used" : "unused" : "unknown");
    }).catch(() => { if (!cancelled) setConnection("unknown"); });
    getAuthConfig().then(config => {
      if (!cancelled) {
        setOauthEnabled(config.available && config.mcp_oauth.enabled);
        setSetupAvailable(config.available);
        setAuthConfig(config);
      }
    }).catch(() => { /* Optional: token connection remains available. */ });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    setRecentViews(readRecentDocumentViews(userId, 12));
  }, [userId, location.key]);

  const previewVaults = useMemo(() => {
    const favorites = vaults.filter(vault => isFavorite(vault.id))
      .sort((a, b) => favOrder(a.id) - favOrder(b.id));
    const others = vaults.filter(vault => !isFavorite(vault.id))
      .sort((a, b) => Number(a.status === "archived") - Number(b.status === "archived"));
    return [...favorites, ...others].slice(0, PREVIEW_LIMIT);
  }, [vaults, isFavorite, favOrder]);

  const metrics = useHomeVaultMetrics(previewVaults, userId, accessChecking || !directory.isSuccess, accessRevision);

  const recentlyViewed = useMemo(() => {
    if (loading || error) return [];
    const accessible = new Set(vaults.map(vault => vault.name));
    return recentViews.filter(view => accessible.has(view.vault)).slice(0, PREVIEW_LIMIT);
  }, [recentViews, vaults, loading, error]);

  useEffect(() => {
    const target = location.hash.slice(1);
    if (!["vaults", "recent"].includes(target)) return;
    const frame = requestAnimationFrame(() => {
      document.getElementById(target)?.scrollIntoView({
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
        block: "start",
      });
    });
    return () => cancelAnimationFrame(frame);
  }, [location.hash, location.key]);

  function toggleVaultFavorite(vault: VaultRow) {
    toggleFavorite(vault.id);
    requestAnimationFrame(() => {
      (document.getElementById(`home-favorite-${vault.id}`) ?? document.getElementById("home-vaults-link"))?.focus();
    });
  }

  const noVaults = !loading && !error && vaults.length === 0;
  const verifyingDirectory = accessChecking || loading;

  // A new account with no vaults gets Connect an AI tool once, opened by itself
  // over Home. Home's own layout and actions stay as they are underneath, and
  // the launcher and the empty vault panel reopen the same dialog later.
  // Only on Home itself: /settings renders Home behind the Settings dialog.
  const onHomeRoute = location.pathname === "/";
  useEffect(() => {
    if (firstRunOffered.current || !onHomeRoute || !authConfig?.available || verifyingDirectory || error || !noVaults) return;
    firstRunOffered.current = true;
    if (!firstRunGuideSeen(userId)) setFirstRunOpen(true);
  }, [onHomeRoute, authConfig, verifyingDirectory, error, noVaults, userId]);

  // While the guide waits it re-reads only the directory. When the first vault
  // appears there, refresh the summary once so its count is not left at zero.
  const firstVaultCounted = useRef(false);
  const hasVaults = vaults.length > 0;
  useEffect(() => {
    if (!firstRunStarted || !hasVaults || firstVaultCounted.current) return;
    firstVaultCounted.current = true;
    setSummaryRevision(revision => revision + 1);
  }, [firstRunStarted, hasVaults]);

  function closeConnect(open: boolean) {
    if (open) return;
    if (firstRunOpen) rememberFirstRunGuideSeen(userId);
    setFirstRunOpen(false);
    setConnectOpen(false);
  }

  function startFirstRun() {
    if (firstRunStarted) return;
    setFirstRunStarted(true);
    // The person already connected from the guide; do not invite them again.
    rememberConnectionInvitationSeen(userId);
  }

  return <><h1 className="sr-only">Home</h1>
    <HomeWorkspaceSummary userId={userId} accessKey={`${accessRevision}:${summaryRevision}`} accessChecking={accessChecking} vaultCount={!verifyingDirectory && !error ? vaults.length : undefined} directoryLoading={verifyingDirectory} />
    <div className="w-full space-y-7 pb-[calc(5rem+env(safe-area-inset-bottom))] lg:space-y-8">

    {recentlyViewed.length > 0 && <section aria-labelledby="home-viewed-heading">
      <SectionHeader id="home-viewed-heading" title="Recently viewed" accessory={<span className="text-xs text-foreground-muted">On this browser</span>} />
      <ul className={recentlyViewed.length === 1 ? "grid grid-cols-1" : cardGrid}>
        {recentlyViewed.map(item => <li key={`${item.vault}:${item.path}`} className="min-w-0"><RecentDocumentCard item={item} compact={recentlyViewed.length === 1} /></li>)}
      </ul>
    </section>}

    <section id="vaults" className="scroll-mt-24" aria-labelledby="home-vaults-heading" aria-busy={loading}>
      <SectionHeader id="home-vaults-heading" title="Your vaults" accessory={<div className="flex flex-wrap items-center gap-3"><Link id="home-vaults-link" to="/vault" className={`inline-flex min-h-9 items-center gap-2 rounded-[var(--radius-sm)] text-sm text-link hover:text-link-hover ${focus}`}>
        View all vaults<ArrowRight className="h-4 w-4" aria-hidden />
      </Link></div>} />
      {loading && vaults.length === 0 ? <LoadingState label="Loading your vaults"><div className={cardGrid}>
        {Array.from({ length: 4 }, (_, i) => <Panel key={i} className="min-h-36 space-y-4 p-4"><div className="h-5 w-2/3 rounded bg-surface-2" /><div className="h-9 rounded bg-surface-2" /><div className="h-4 w-1/2 rounded bg-surface-2" /></Panel>)}
      </div></LoadingState> : error && vaults.length === 0 ? <Alert><p>Could not load your vaults.</p><Button variant="link" onClick={refreshVaults}>Retry</Button></Alert> : noVaults ? <Panel className="p-6 sm:p-8">
        <FolderPlus className="mb-4 h-6 w-6 text-link" aria-hidden />
        <h3 className="text-lg font-semibold">Create your first vault</h3>
        <p className="mt-2 max-w-xl text-sm leading-relaxed text-foreground-muted">A vault keeps related documents, tables, and files together. You can invite your team after creating it.</p>
        <Button ref={createTrigger} variant="accent" className="mt-5" onClick={() => setCreateOpen(true)}><Plus className="h-4 w-4" aria-hidden />Create a vault</Button>
        {authConfig?.available && <p className="mt-4 text-sm text-foreground-muted">Or <button ref={connectTrigger} type="button" className="text-link underline-offset-4 hover:underline" onClick={() => setConnectOpen(true)} aria-haspopup="dialog">ask your AI app to create it</button>.</p>}
        <p className="mt-4 text-sm text-foreground-muted">Joining an existing team? Ask a vault owner to invite you.</p>
      </Panel> : <>
        {error && <Alert className="mb-4">Could not refresh your vaults. <Button variant="link" onClick={refreshVaults}>Retry</Button></Alert>}
        <ul className={cardGrid}>{previewVaults.map(vault => <li key={vault.id} className="min-w-0">
          <HomeVaultCard vault={vault} metrics={metrics[vault.name]?.metrics} metricsReady={metrics[vault.name]?.ready ?? false} metricsError={metrics[vault.name]?.error} onRetryMetrics={metrics[vault.name]?.retry} favorite={isFavorite(vault.id)} onToggleFavorite={() => toggleVaultFavorite(vault)} />
        </li>)}</ul>
      </>}
    </section>

    <div className="grid items-start gap-8 xl:grid-cols-2 2xl:gap-10">
      <section id="recent" className="min-w-0 scroll-mt-24" aria-label="Recent document updates"><HomeRecentUpdates scope="all" /></section>
      <section className="min-w-0" aria-label="Watched document updates"><HomeRecentUpdates scope="watching" /></section>
    </div>

    <HomeConnectionInvitation userId={userId} eligible={connection === "unused" && setupAvailable && !firstRunStarted && !verifyingDirectory && !error && vaults.length > 0} oauthEnabled={oauthEnabled} authConfig={authConfig} onStarted={startFirstRun} onTokenCreated={() => setConnection("used")} />
    <VaultCreateDialog open={createOpen} onOpenChange={setCreateOpen} returnFocusRef={createTrigger}
      onCreated={name => navigate(`/vault/${encodeURIComponent(name)}`)} onOpenExisting={name => navigate(`/vault/${encodeURIComponent(name)}`)} />
    <QuickstartDialog open={firstRunOpen || connectOpen} onOpenChange={closeConnect} authConfig={authConfig} mcpOauthEnabled={oauthEnabled}
      firstRun={firstRunOpen} onStarted={startFirstRun} onTokenCreated={() => setConnection("used")} returnFocusRef={connectTrigger} />
  </div></>;
}

function SectionHeader({ id, title, accessory }: { id: string; title: string; accessory?: ReactNode }) {
  return <header className="mb-3 flex min-h-9 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-border pb-2">
    <h2 id={id} tabIndex={-1} className={`rounded-[var(--radius-sm)] text-base font-semibold tracking-tight ${focus}`}>{title}</h2>{accessory}
  </header>;
}

function RecentDocumentCard({ item, compact = false }: { item: RecentDocumentView; compact?: boolean }) {
  const parts = item.path.split("/").filter(Boolean);
  const collection = parts.length > 1 ? parts.slice(0, -1).join(" / ") : "";
  return <Panel className="h-full">
    <Link to={`/vault/${encodeURIComponent(item.vault)}/doc/${encodeURIComponent(item.path)}`} className={`group flex h-full gap-3 px-4 ${compact ? "py-3" : "py-4"} transition-token hover:bg-surface-hover ${focus} focus-visible:ring-inset`}>
      <FileText className="mt-0.5 h-4 w-4 shrink-0 text-link" aria-hidden />
      <div className={compact ? "min-w-0 flex-1 sm:flex sm:items-center sm:justify-between sm:gap-6" : "min-w-0 flex-1"}>
        <div className="min-w-0">
        <h3 className="line-clamp-2 break-words text-sm font-semibold leading-snug group-hover:text-link" title={item.title}>{item.title}</h3>
        <p className="mt-1 truncate text-xs text-foreground-muted" title={`${item.vault}${collection ? ` / ${collection}` : ""}`}>{item.vault}{collection ? ` / ${collection}` : ""}</p>
        </div>
        <p className={`text-xs text-subtle ${compact ? "mt-2 shrink-0 sm:mt-0" : "mt-1"}`}>Viewed <RelativeTime iso={item.viewedAt} /></p>
      </div>
    </Link>
  </Panel>;
}

function HomeVaultCard({ vault, metrics, metricsReady, metricsError, onRetryMetrics, favorite, onToggleFavorite }: {
  vault: VaultRow; metrics?: VaultMetrics; metricsReady: boolean; metricsError?: boolean; onRetryMetrics?: () => void; favorite: boolean; onToggleFavorite: () => void;
}) {
  const counts = [
    { label: "Documents", value: metrics?.document_count },
    { label: "Tables", value: metrics?.table_count },
    { label: "Files", value: metrics?.file_count },
  ].filter((item): item is { label: string; value: number } => typeof item.value === "number" && Number.isFinite(item.value) && item.value >= 0);
  return <Panel inset={false} className="relative h-full overflow-hidden">
    <Link to={`/vault/${encodeURIComponent(vault.name)}`} className={`group flex h-full flex-col p-4 transition-token hover:bg-surface-hover ${focus} focus-visible:ring-inset`}>
      <div className="flex items-start gap-2 pr-7"><Box className="mt-0.5 h-4 w-4 shrink-0 text-link" aria-hidden /><h3 className="line-clamp-2 break-words text-base font-semibold leading-snug group-hover:text-link" title={vault.name}>{vault.name}</h3></div>
      {vault.description?.trim() && <p className="mt-2 line-clamp-2 text-sm leading-relaxed text-foreground-muted" title={vault.description}>{vault.description}</p>}
      {(vault.role === "reader" || vault.status === "archived") && <div className="mt-2 flex flex-wrap gap-2">{vault.status === "archived" && <Badge variant="archived">Archived</Badge>}{vault.role === "reader" && <Badge>Read only</Badge>}</div>}
      <div className="mt-auto pt-4">
        {counts.length > 0 ? <dl className="flex flex-wrap gap-x-3 gap-y-1 text-xs text-foreground-muted">{counts.map(item => <div key={item.label} className="flex items-baseline gap-1"><dt>{item.label}</dt><dd className="font-medium tabular-nums text-foreground">{item.value.toLocaleString()}</dd></div>)}</dl> : !metricsReady ? <span className="text-xs text-subtle">Loading details…</span> : <span className="inline-flex items-center gap-1 text-sm text-link">Open vault<ArrowRight className="h-3.5 w-3.5" aria-hidden /></span>}
      </div>
    </Link>
    {metricsError && <div className="border-t border-border px-4 py-2 text-xs text-foreground-muted" role="status">Details unavailable. <Button variant="link" size="sm" aria-label={`Retry details for ${vault.name}`} onClick={onRetryMetrics}>Retry</Button></div>}
    <Button id={`home-favorite-${vault.id}`} variant="ghost" size="icon" aria-label={`${favorite ? "Remove" : "Add"} ${vault.name} ${favorite ? "from" : "to"} favorites`} aria-pressed={favorite} onClick={onToggleFavorite} className="absolute right-2 top-2 h-9 w-9">
      <Star className={`h-4 w-4 ${favorite ? "fill-current text-link" : "text-foreground-muted"}`} aria-hidden />
    </Button>
  </Panel>;
}
