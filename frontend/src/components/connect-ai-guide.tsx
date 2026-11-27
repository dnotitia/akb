import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, Check, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { CodeSnippet } from "@/components/ui/code-snippet";
import { SetupChoice } from "@/components/connection-setup";
import { PatIssuanceForm } from "@/components/pat-issuance-form";
import { useAccessVerification, useCurrentUser } from "@/contexts/current-user-context";
import { useHomeVaultDirectory } from "@/hooks/use-home-inventory";
import { isCurrentAuthSession, listPATs, type AuthConfig, type AuthSessionSnapshot } from "@/lib/api";
import type { PatReceipt } from "@/lib/api-pat-issuance";
import { defaultPatDraft } from "@/lib/pat-draft";
import {
  HANDOFF_APP_LABELS, firstVaultRequest, followUpLink, setupLink, setupRequest, signInLabel, supportsSignIn, tryRequests,
  type HandoffApp, type HandoffCredential,
} from "@/lib/ai-app-handoff";

export type ConnectChoice = HandoffApp | "other";

// Easiest first: Claude Code and Codex sign in through this AKB when it offers
// MCP sign-in; Claude Desktop chats always need a connection key.
const CHOICES: { value: ConnectChoice; label: string }[] = [
  { value: "claude-code", label: HANDOFF_APP_LABELS["claude-code"] },
  { value: "codex", label: HANDOFF_APP_LABELS.codex },
  { value: "claude-desktop", label: HANDOFF_APP_LABELS["claude-desktop"] },
  { value: "other", label: "Other tools" },
];

/** How often the guide re-checks for a used key or a new vault while it waits. */
export const CONNECT_POLL_MS = 5000;

// One large action per step. It wraps instead of overflowing when a label gets
// longer, for example after a browser translates the page.
const bigAction = "h-auto min-h-12 w-full whitespace-normal py-3 text-base";

interface GuideProps {
  authConfig: AuthConfig;
  /** The person opened an app from the guide. */
  onStarted?: () => void;
  /** The guide created a connection key. */
  onTokenCreated?: () => void;
  /** Show the complete, tool-by-tool setup instead. */
  onManual: () => void;
  onClose: () => void;
  /** Opened by itself for a new account: closing reads as "Skip for now". */
  firstRun?: boolean;
}

/**
 * The quick way to connect an AI app, shown first in Connect an AI tool. Each
 * step is one line and one large action: create a key only when the app needs
 * one, open the app with a prepared setup request, then ask it for the first
 * vault, or try it when vaults already exist. It reads the same vault
 * directory as Home, so Home updates when the first vault appears.
 */
export function ConnectAiGuide(props: GuideProps) {
  const user = useCurrentUser();
  const access = useAccessVerification();
  const { directory, vaults } = useHomeVaultDirectory(user?.user_id ?? "", access.checking, access.revision);
  return <ConnectAiGuideView {...props} vaults={vaults} onRefreshVaults={() => { void directory.refetch(); }} />;
}

/** Fixed header and footer with a scrolling body, as in the complete setup. */
function GuideFrame({ title, footer, children }: { title: string; footer: ReactNode; children: ReactNode }) {
  return <>
    <DialogHeader className="shrink-0 px-5 pb-0 pt-5 pr-14 sm:px-7 sm:pr-14">
      <DialogTitle className="text-pretty">{title}</DialogTitle>
    </DialogHeader>
    <div className="connection-setup min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-5 sm:px-7">{children}</div>
    <DialogFooter className="connection-dialog-footer shrink-0 border-t border-border px-5 py-3 sm:px-7">{footer}</DialogFooter>
  </>;
}

/** The one line that says what the large action below it does. */
function Line({ children, busy }: { children: ReactNode; busy?: boolean }) {
  return <DialogDescription className="flex items-start gap-2 text-pretty text-base leading-relaxed text-foreground" role={busy ? "status" : undefined}>
    {busy && <Loader2 className="mt-1 h-4 w-4 shrink-0 animate-spin text-foreground-muted" aria-hidden />}
    <span>{children}</span>
  </DialogDescription>;
}

/**
 * The browser reads a link's target after its click handlers have run, and
 * React re-renders at the end of a click. If the guide moved to the next step
 * inside the handler, the next step's link would replace this one before the
 * browser followed it, and the app would open with the next request (the first
 * vault) instead of this one (the setup). `onOpen` therefore runs after the
 * browser has followed the link.
 */
function BigLink({ href, label, onOpen }: { href: string; label: string; onOpen?: () => void }) {
  return <Button asChild size="lg" className={bigAction}>
    <a href={href} onClick={() => { if (onOpen) window.setTimeout(onOpen, 0); }}>{label}<ArrowUpRight className="h-4 w-4 shrink-0" aria-hidden /></a>
  </Button>;
}

/** Deep links can be blocked or unregistered; the requests stay copyable. */
function CopyInstead({ snippets }: { snippets: { code: string; filename: string }[] }) {
  return <details className="connection-inline-help">
    <summary>Link not opening? Copy the request{snippets.length > 1 ? "s" : ""} instead</summary>
    <div className="mt-2 space-y-3">{snippets.map(item => <CodeSnippet key={item.filename} code={item.code} filename={item.filename} />)}</div>
  </details>;
}

export function ConnectAiGuideView({ authConfig, vaults, onRefreshVaults, onStarted, onTokenCreated, onManual, onClose, firstRun = false }: GuideProps & {
  vaults: { name: string }[];
  /** Re-read the vault directory; called while waiting for the first vault. */
  onRefreshVaults: () => void;
}) {
  const id = useId();
  const [choice, setChoice] = useState<ConnectChoice>("claude-code");
  const [keys, setKeys] = useState<Partial<Record<HandoffApp, { receipt: PatReceipt; snapshot: AuthSessionSnapshot }>>>({});
  const [opened, setOpened] = useState<Partial<Record<HandoffApp, boolean>>>({});
  const [usedTokens, setUsedTokens] = useState<Record<string, true>>({});
  // The app the first-vault request was opened in, if any.
  const [vaultRequestedIn, setVaultRequestedIn] = useState<HandoffApp | null>(null);
  const waitingForVault = vaultRequestedIn !== null;
  const refreshVaults = useRef(onRefreshVaults);
  refreshVaults.current = onRefreshVaults;

  const app = choice === "other" ? null : choice;
  const stored = app ? keys[app] : undefined;
  // A key belongs to the sign-in session that created it; never reuse it after a switch.
  const key = stored && isCurrentAuthSession(stored.snapshot) ? stored.receipt : null;
  const signIn = app ? supportsSignIn(app, authConfig) : false;
  const credential: HandoffCredential | null = !app ? null : signIn ? { kind: "oauth", signInWith: signInLabel(authConfig) } : key ? { kind: "key", token: key.token } : null;
  const request = app && credential ? setupRequest(app, credential) : null;
  const pendingTokenId = app && key && opened[app] && !usedTokens[key.token_id] ? key.token_id : null;
  const hasVault = vaults.length > 0;
  // A vault that appeared while this guide waited for it, shown with the app that made it.
  const firstVault = app && vaultRequestedIn === app && hasVault ? vaults.find(vault => vault.name.endsWith("-notes")) ?? vaults[0] : null;
  const started = Object.values(opened).some(Boolean) || waitingForVault;

  useEffect(() => {
    if (!pendingTokenId) return;
    let cancelled = false;
    const check = () => {
      listPATs().then(data => {
        if (cancelled) return;
        const token = Array.isArray(data.tokens) ? data.tokens.find(item => item.token_id === pendingTokenId) : undefined;
        if (token?.last_used_at) setUsedTokens(current => ({ ...current, [pendingTokenId]: true }));
      }).catch(() => { /* Retry on the next tick; a lookup failure is not a connection failure. */ });
    };
    check();
    const timer = window.setInterval(check, CONNECT_POLL_MS);
    window.addEventListener("focus", check);
    return () => { cancelled = true; window.clearInterval(timer); window.removeEventListener("focus", check); };
  }, [pendingTokenId]);

  useEffect(() => {
    if (!waitingForVault || hasVault) return;
    const refresh = () => refreshVaults.current();
    const timer = window.setInterval(refresh, CONNECT_POLL_MS);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [waitingForVault, hasVault]);

  function markOpened(target: HandoffApp) {
    setOpened(current => ({ ...current, [target]: true }));
    onStarted?.();
  }

  return <GuideFrame title={firstVault ? "Your first vault is ready" : "Connect an AI tool"}
    footer={<Button variant="outline" onClick={onClose}>{firstRun && !started ? "Skip for now" : "Close"}</Button>}>
    <SetupChoice label="AI app" appearance="compact" name={`${id}-app`} value={choice} disabled={false}
      onChange={value => setChoice(value as ConnectChoice)} options={CHOICES} />
    {app
      ? <AppStep key={app} app={app} signIn={signIn} signInWith={signInLabel(authConfig)} keyReceipt={key} request={request}
        opened={!!opened[app]} keyUsed={key ? !!usedTokens[key.token_id] : false} hasVault={hasVault} waitingForVault={vaultRequestedIn === app} firstVault={firstVault}
        onKeyCreated={(receipt, snapshot) => { setKeys(current => ({ ...current, [app]: { receipt, snapshot } })); onTokenCreated?.(); }}
        onOpenSetup={() => markOpened(app)}
        onOpenVaultRequest={() => { setVaultRequestedIn(app); onStarted?.(); }}
        onOpenVault={onClose}
        onAddChats={() => setChoice("claude-desktop")} />
      : <>
        <Line>Cursor, VS Code and other MCP tools each have their own settings.</Line>
        <Button size="lg" className={bigAction} onClick={onManual}>Set up another tool</Button>
      </>}
  </GuideFrame>;
}

/** The current step for one app: a key if needed, the setup, then the first vault or a first try. */
function AppStep({ app, signIn, signInWith, keyReceipt, request, opened, keyUsed, hasVault, waitingForVault, firstVault, onKeyCreated, onOpenSetup, onOpenVaultRequest, onOpenVault, onAddChats }: {
  app: HandoffApp; signIn: boolean; signInWith: string; keyReceipt: PatReceipt | null; request: string | null;
  opened: boolean; keyUsed: boolean; hasVault: boolean; waitingForVault: boolean; firstVault: { name: string } | null;
  onKeyCreated: (receipt: PatReceipt, snapshot: AuthSessionSnapshot) => void;
  onOpenSetup: () => void; onOpenVaultRequest: () => void; onOpenVault: () => void; onAddChats: () => void;
}) {
  const label = HANDOFF_APP_LABELS[app];
  // Claude Desktop chats are configured from a Claude Code session in the same app.
  const setupApp = app === "claude-desktop" ? "Claude Code" : label;
  const connected = keyUsed && <p role="status" className="flex items-center gap-2 text-sm text-foreground-muted"><Check className="h-4 w-4 shrink-0 text-success" aria-hidden />{label} is connected.</p>;

  if (!request) {
    return <>
      <Line>{app === "claude-desktop" ? "Claude chats connect to AKB with a key." : `This AKB connects ${label} with a key.`}</Line>
      <PatIssuanceForm initial={{ ...defaultPatDraft(), name: label, expiration: "30" }} quick={{ label: "Create a 30-day key", className: bigAction }} onCreated={onKeyCreated} />
    </>;
  }

  const setupSnippet = { code: request, filename: `Setup request · paste into ${setupApp}` };
  if (!opened) {
    return <>
      <Line>{signIn
        ? `Press Send in ${setupApp}, then sign in with ${signInWith}${app === "claude-code" ? " within 5 minutes" : ""}.`
        : app === "claude-desktop" ? "Claude Code sets up your Claude chats. Press Send." : `Press Send in ${setupApp}. The request includes your key.`}</Line>
      {keyReceipt && <p role="status" className="sr-only">Key “{keyReceipt.name}” created.</p>}
      <BigLink href={setupLink(app, request)} label={`Open ${setupApp}`} onOpen={onOpenSetup} />
      <CopyInstead snippets={[setupSnippet]} />
    </>;
  }

  if (!hasVault) {
    const vaultRequest = firstVaultRequest();
    return <>
      <Line busy={waitingForVault}>{waitingForVault
        ? "Press Send. This updates when your vault appears."
        : app === "claude-desktop"
          ? "When Claude Code is done, quit and reopen Claude. Then ask for your first vault."
          : `When ${label} says AKB is connected, ask it for your first vault.`}</Line>
      {connected}
      <BigLink href={followUpLink(app, vaultRequest)} label="Create my first vault" onOpen={onOpenVaultRequest} />
      <CopyInstead snippets={[setupSnippet, { code: vaultRequest, filename: "First vault request" }]} />
    </>;
  }

  const tryIn = app === "claude-desktop" ? "Claude" : label;
  const tryRequest = tryRequests(firstVault?.name ?? "")[0].request;
  return <>
    <Line>{firstVault
      ? `${firstVault.name} is in AKB. Try it in ${tryIn}.`
      // Claude reads its MCP servers only when it starts.
      : app === "claude-desktop"
        ? "When Claude Code is done, quit and reopen Claude. Then try AKB in a new chat."
        : `When ${label} says AKB is connected, try it.`}</Line>
    {connected}
    <BigLink href={followUpLink(app, tryRequest)} label={`Try it in ${tryIn}`} />
    {(firstVault || app !== "claude-desktop") && <div className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
      {firstVault && <Link className="text-link underline-offset-4 hover:underline" to={`/vault/${encodeURIComponent(firstVault.name)}`} onClick={onOpenVault}>Open {firstVault.name}</Link>}
      {app !== "claude-desktop" && <button type="button" className="text-link underline-offset-4 hover:underline" onClick={onAddChats}>Also use AKB in Claude chats</button>}
    </div>}
    <CopyInstead snippets={[setupSnippet, { code: tryRequest, filename: "Request to try" }]} />
  </>;
}
