import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, Check, Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { CodeSnippet } from "@/components/ui/code-snippet";
import { CopyButton } from "@/components/ui/copy-button";
import { SetupChoice } from "@/components/connection-setup";
import { PatIssuanceForm } from "@/components/pat-issuance-form";
import { QuickstartDialog } from "@/components/quickstart-dialog";
import { isCurrentAuthSession, listPATs, type AuthConfig, type AuthSessionSnapshot } from "@/lib/api";
import type { PatReceipt } from "@/lib/api-pat-issuance";
import { defaultPatDraft } from "@/lib/pat-draft";
import {
  HANDOFF_APP_LABELS, firstVaultRequest, followUpLink, setupLink, setupRequest, signInLabel, supportsSignIn, tryRequests,
  type HandoffApp, type HandoffCredential,
} from "@/lib/ai-app-handoff";

export type FirstRunChoice = HandoffApp | "other";

const CHOICES: { value: FirstRunChoice; label: string; introduction: string }[] = [
  { value: "claude-code", label: "Claude Code", introduction: "Use the Code tab in the Claude desktop app, or Claude Code in a terminal." },
  { value: "codex", label: "Codex", introduction: "Use the Codex app, Codex in the ChatGPT app, or Codex in a terminal." },
  { value: "claude-desktop", label: "Claude Desktop", introduction: "Use AKB in chats in the Claude desktop app. A Claude Code session in the same app sets it up." },
  { value: "other", label: "Other tools", introduction: "Cursor, VS Code, OpenClaw and other MCP tools each have their own settings. The full setup guide shows what to add for each one." },
];

/** How often the guide re-checks for a used key or a new vault while it waits. */
export const FIRST_RUN_POLL_MS = 5000;

// Buttons here wrap instead of overflowing when a label gets longer, for
// example after a browser translates the page.
const wrapButton = "h-auto min-h-9 whitespace-normal py-2 text-left";

/**
 * First-run guide, opened as a dialog over Home the first time a new account
 * arrives with no vaults: pick an AI app, open it with a prepared setup request,
 * approve once, then ask that app for the first vault. It advances on signals
 * AKB can observe today: a connection key's last use and a vault appearing in
 * the directory. Home itself is unchanged underneath.
 *
 * The frame, app choice, numbered instructions and inline help reuse the
 * Connect an AI tool dialog's parts so the two read as one product.
 */
export function HomeFirstRunDialog({ open, onOpenChange, ...guide }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
} & Omit<GuideProps, "onDone">) {
  return <Dialog open={open} onOpenChange={onOpenChange}>
    {/* keep-all stops a translated page from splitting Korean words mid-syllable. */}
    <DialogContent className="connection-dialog flex max-w-2xl flex-col gap-0 overflow-hidden break-keep p-0">
      <FirstRunGuide {...guide} onDone={() => onOpenChange(false)} />
    </DialogContent>
  </Dialog>;
}

interface GuideProps {
  authConfig: AuthConfig;
  vaults: { name: string }[];
  /** Re-read the vault directory; called while waiting for the first vault. */
  onRefreshVaults: () => void;
  /** The person opened an app from the guide. */
  onStarted: () => void;
  onDone: () => void;
}

/** Fixed header and footer with a scrolling body, as in Connect an AI tool. */
function GuideFrame({ title, description, footer, children }: { title: string; description: ReactNode; footer: ReactNode; children: ReactNode }) {
  return <>
    <DialogHeader className="shrink-0 border-b border-border px-5 py-5 pr-14 sm:px-7 sm:pr-14">
      <DialogTitle className="text-pretty">{title}</DialogTitle>
      <DialogDescription className="text-pretty leading-relaxed">{description}</DialogDescription>
    </DialogHeader>
    <div className="connection-setup min-h-0 flex-1 overflow-y-auto px-5 py-5 sm:px-7">{children}</div>
    <DialogFooter className="connection-dialog-footer shrink-0 border-t border-border px-5 py-3 sm:px-7">{footer}</DialogFooter>
  </>;
}

function FirstRunGuide({ authConfig, vaults, onRefreshVaults, onStarted, onDone }: GuideProps) {
  const id = useId();
  const [choice, setChoice] = useState<FirstRunChoice>("claude-code");
  const [keys, setKeys] = useState<Partial<Record<HandoffApp, { receipt: PatReceipt; snapshot: AuthSessionSnapshot }>>>({});
  const [opened, setOpened] = useState<Partial<Record<HandoffApp, boolean>>>({});
  const [usedTokens, setUsedTokens] = useState<Record<string, true>>({});
  const [waitingForVault, setWaitingForVault] = useState(false);
  const [guideOpen, setGuideOpen] = useState(false);
  const guideTrigger = useRef<HTMLButtonElement>(null);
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
  const firstVault = vaults.find(vault => vault.name.endsWith("-notes")) ?? vaults[0];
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
    const timer = window.setInterval(check, FIRST_RUN_POLL_MS);
    window.addEventListener("focus", check);
    return () => { cancelled = true; window.clearInterval(timer); window.removeEventListener("focus", check); };
  }, [pendingTokenId]);

  const hasVault = vaults.length > 0;
  useEffect(() => {
    if (!waitingForVault || hasVault) return;
    const refresh = () => refreshVaults.current();
    const timer = window.setInterval(refresh, FIRST_RUN_POLL_MS);
    window.addEventListener("focus", refresh);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", refresh); };
  }, [waitingForVault, hasVault]);

  if (hasVault && firstVault) {
    const label = app ? HANDOFF_APP_LABELS[app] : null;
    const openIn = app === "claude-desktop" ? "Claude" : label;
    return <GuideFrame title="Your first vault is ready"
      description={`${firstVault.name} is in AKB. ${label ? `Try one of these in ${label}.` : "Try one of these in your AI tool."}`}
      footer={<>
        <Button variant="outline" onClick={onDone}>Done</Button>
        <Button asChild className={wrapButton}><Link to={`/vault/${encodeURIComponent(firstVault.name)}`} onClick={onDone}>Open {firstVault.name}</Link></Button>
      </>}>
      <ul className="divide-y divide-border overflow-hidden rounded-[var(--radius-md)] border border-border" aria-label="Requests to try">
        {tryRequests(firstVault.name).map(item => <li key={item.title} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
          <div className="min-w-0 flex-[1_1_16rem] space-y-0.5">
            <p className="font-medium text-foreground">{item.title}</p>
            <p className="text-xs leading-relaxed text-foreground-muted [overflow-wrap:anywhere]">{item.request}</p>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {app && <Button asChild variant="outline" size="sm" className={wrapButton}><a href={followUpLink(app, item.request)}>Open in {openIn}<ArrowUpRight className="h-3.5 w-3.5 shrink-0" aria-hidden /></a></Button>}
            <CopyButton value={item.request} label={`Copy request: ${item.title}`} />
          </div>
        </li>)}
      </ul>
    </GuideFrame>;
  }

  function markOpened(target: HandoffApp) {
    setOpened(current => ({ ...current, [target]: true }));
    onStarted();
  }

  const introduction = CHOICES.find(option => option.value === choice)?.introduction;
  return <GuideFrame title="Use AKB from your AI app"
    description="Pick the app you use. AKB prepares the setup request, the app runs it, and you approve it once. Then ask the app for your first vault."
    footer={<Button variant="outline" onClick={onDone}>{started ? "Close" : "Skip for now"}</Button>}>
    <div className="space-y-5">
      <div className="space-y-3">
        <SetupChoice label="AI app" appearance="compact" name={`${id}-app`} value={choice} disabled={false}
          onChange={value => setChoice(value as FirstRunChoice)} options={CHOICES.map(({ value, label }) => ({ value, label }))} />
        <p className="text-pretty leading-relaxed text-foreground-muted">{introduction}</p>
      </div>

      {app ? <AppSteps key={app} app={app} signIn={signIn} signInWith={signInLabel(authConfig)} keyReceipt={key} request={request}
        opened={!!opened[app]} keyUsed={key ? !!usedTokens[key.token_id] : false} waitingForVault={waitingForVault}
        onKeyCreated={(receipt, snapshot) => setKeys(current => ({ ...current, [app]: { receipt, snapshot } }))}
        onOpenSetup={() => markOpened(app)}
        onOpenVaultRequest={() => { setWaitingForVault(true); onStarted(); }} />
        : <Button ref={guideTrigger} className={wrapButton} onClick={() => setGuideOpen(true)} aria-haspopup="dialog">Open the full setup guide</Button>}
    </div>
    <QuickstartDialog open={guideOpen} onOpenChange={setGuideOpen} mcpOauthEnabled={authConfig.available && authConfig.mcp_oauth.enabled} returnFocusRef={guideTrigger} />
  </GuideFrame>;
}

type StepState = "todo" | "current" | "done";

function Step({ number, state, title, children, action }: { number: number; state: StepState; title: string; children?: ReactNode; action?: ReactNode }) {
  return <li className="connection-instruction" data-state={state} aria-current={state === "current" ? "step" : undefined}>
    <span aria-hidden>{state === "done" ? <Check className="h-3.5 w-3.5" /> : number}</span>
    <div className="flex-1 space-y-1.5">
      <h4 className="text-pretty">{state === "done" && <span className="sr-only">Done: </span>}{title}</h4>
      {children}
      {action && <div className="flex flex-wrap items-center gap-2 pt-1.5">{action}</div>}
    </div>
  </li>;
}

function OpenLink({ href, label, primary, onOpen }: { href: string; label: string; primary: boolean; onOpen: () => void }) {
  return <Button asChild variant={primary ? "default" : "outline"} className={wrapButton}>
    <a href={href} onClick={onOpen}>{label}<ArrowUpRight className="h-4 w-4 shrink-0" aria-hidden /></a>
  </Button>;
}

function AppSteps({ app, signIn, signInWith, keyReceipt, request, opened, keyUsed, waitingForVault, onKeyCreated, onOpenSetup, onOpenVaultRequest }: {
  app: HandoffApp; signIn: boolean; signInWith: string; keyReceipt: PatReceipt | null; request: string | null;
  opened: boolean; keyUsed: boolean; waitingForVault: boolean;
  onKeyCreated: (receipt: PatReceipt, snapshot: AuthSessionSnapshot) => void;
  onOpenSetup: () => void; onOpenVaultRequest: () => void;
}) {
  const label = HANDOFF_APP_LABELS[app];
  // Claude Desktop chats are configured from a Claude Code session in the same app.
  const setupApp = app === "claude-desktop" ? "Claude Code" : label;
  const setupPlace = app === "codex" ? "chat" : "session";
  const vaultRequest = firstVaultRequest();
  const steps: { title: string; state: StepState; body?: ReactNode; action?: ReactNode }[] = [];

  if (!signIn) {
    steps.push({
      title: "Create a connection key",
      state: keyReceipt ? "done" : "current",
      body: keyReceipt
        ? <p role="status">Key “{keyReceipt.name}” created{typeof keyReceipt.expires_at === "string" ? `, expires ${new Date(keyReceipt.expires_at).toLocaleDateString()}` : ""}. The setup request below includes it.</p>
        : <>
          <p>{app === "claude-desktop"
            ? "Claude Desktop chats reach AKB through a small local helper that uses a connection key."
            : "This AKB connects AI apps with a connection key."} Your account permissions still apply.</p>
          <div className="pt-1.5"><PatIssuanceForm initial={{ ...defaultPatDraft(), name: label, expiration: "30" }} advancedOpen={false} onCreated={onKeyCreated} /></div>
        </>,
    });
  }

  steps.push({
    title: `Open ${setupApp} with the setup request`,
    state: !request ? "todo" : opened ? "done" : "current",
    body: <p>A new {setupApp === "Codex" ? "chat" : "session"} opens with the request filled in. Check it and press Send. If your browser asks to open the app, allow it.</p>,
    action: request
      ? <OpenLink href={setupLink(app, request)} label={`Open in ${setupApp}`} primary={!opened} onOpen={onOpenSetup} />
      : <Button variant="outline" className={wrapButton} disabled>Open in {setupApp}</Button>,
  });

  // A connection key reports its first use; an OAuth sign-in is not visible to
  // the browser, so asking for the vault is the next observable step.
  const connected = signIn ? waitingForVault : keyUsed;
  steps.push({
    title: signIn ? `Approve and sign in with ${signInWith}` : `Approve in ${setupApp}`,
    state: !opened ? "todo" : connected ? "done" : "current",
    body: <>
      <p>{signIn
        ? `Allow the command when ${setupApp} asks. A browser window opens for the sign-in${app === "claude-code" ? "; finish it within 5 minutes" : ""}.`
        : `Allow the command when ${setupApp} asks.${app === "claude-desktop" ? " It also installs Node.js if that is missing." : ""}`}</p>
      {!signIn && opened && <p role="status" className="flex items-center gap-2">
        {keyUsed ? <><Check className="h-4 w-4 shrink-0 text-success" aria-hidden />{label} is connected.</>
          : <><Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden />Waiting for {label} to use the key…</>}
      </p>}
    </>,
  });

  const vaultCurrent = waitingForVault || (opened && connected);
  steps.push({
    title: "Ask for your first vault",
    state: vaultCurrent ? "current" : "todo",
    body: <>
      <p>{app === "claude-desktop"
        ? "Quit and reopen the Claude app first, then open this request in a new chat."
        : `A new ${setupPlace} opens so ${label} loads AKB. Press Send.`}</p>
      {waitingForVault && <p role="status" className="flex items-center gap-2"><Loader2 className="h-4 w-4 shrink-0 animate-spin" aria-hidden />This guide updates when your first vault appears.</p>}
    </>,
    action: <OpenLink href={followUpLink(app, vaultRequest)} label="Open the vault request" primary={vaultCurrent && !waitingForVault} onOpen={onOpenVaultRequest} />,
  });

  return <div className="space-y-4">
    <ol className="space-y-5" aria-label={`Connect ${label}`}>
      {steps.map((step, index) => <Step key={step.title} number={index + 1} state={step.state} title={step.title} action={step.action}>{step.body}</Step>)}
    </ol>
    <details className="connection-inline-help">
      <summary>Link not opening? Copy the requests instead</summary>
      <div className="mt-2 space-y-3">
        {request ? <CodeSnippet code={request} filename={`Setup request · paste into ${setupApp}`} />
          : <p>Create the connection key first. The setup request appears here.</p>}
        <CodeSnippet code={vaultRequest} filename="First vault request" />
      </div>
    </details>
  </div>;
}
