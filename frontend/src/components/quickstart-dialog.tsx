import { useCallback, useState, type FocusEvent, type RefObject } from "react";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { ConnectionSetup } from "@/components/connection-setup";
import { ConnectAiGuide } from "@/components/connect-ai-guide";
import type { AuthConfig } from "@/lib/api";
import { isModalOpen } from "@/lib/modal-visibility";

export const QUICKSTART_DISMISS_KEY = "akb.quickstartDismissed";

function revealSetupFocus(event: FocusEvent<HTMLDivElement>) {
  const scroller = event.currentTarget;
  // Radix's focus trap wraps with preventScroll. Reveal the full radio label
  // inside this body only, without shifting the modal or background workspace.
  const target = event.target instanceof HTMLInputElement && event.target.type === "radio"
    ? event.target.closest("label") ?? event.target
    : event.target;
  const viewport = scroller.getBoundingClientRect();
  const bounds = target.getBoundingClientRect();
  const top = viewport.top + 4;
  const bottom = viewport.bottom - 4;
  if (bounds.top < top) scroller.scrollTop += bounds.top - top;
  else if (bounds.bottom > bottom) scroller.scrollTop += Math.min(bounds.bottom - bottom, bounds.top - top);
}

/**
 * Connect an AI tool. When this AKB describes its sign-in, the dialog opens on
 * the quick guide (one line and one action per step for Claude Code, Codex and
 * Claude Desktop); Other tools leads to the complete, tool-by-tool setup in the
 * same dialog. Without the auth config it shows the complete setup directly.
 * Every entry point opens this one dialog, so closing it never loses the guide.
 */
export function QuickstartDialog({ open, onOpenChange, onTokenCreated, mcpOauthEnabled, returnFocusRef, authConfig, onStarted, firstRun }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onTokenCreated?: () => void;
  mcpOauthEnabled: boolean;
  returnFocusRef?: RefObject<HTMLElement | null>;
  /** Enables the quick guide when available. */
  authConfig?: AuthConfig | null;
  /** The person opened an AI app from the quick guide. */
  onStarted?: () => void;
  /** Opened by itself for a new account. */
  firstRun?: boolean;
}) {
  const quickAvailable = !!authConfig?.available;
  const [manual, setManual] = useState(false);
  const showManual = manual || !quickAvailable;
  const [hasSecret, setHasSecret] = useState(false);
  const [createdSecret, setCreatedSecret] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const reportDirty = useCallback((dirty: boolean) => { setHasSecret(dirty); if (!dirty) setCreatedSecret(false); }, []);
  function close() {
    setHasSecret(false);
    setCreatedSecret(false);
    setConfirmClose(false);
    setManual(false);
    onOpenChange(false);
  }
  // Leaving the complete setup clears its draft and any key shown there, so it
  // asks first exactly as closing does; confirming returns to the quick guide.
  const [confirmBack, setConfirmBack] = useState(false);
  function leaveManual() {
    setHasSecret(false);
    setCreatedSecret(false);
    setConfirmClose(false);
    setConfirmBack(false);
    setManual(false);
  }
  function backToQuick() {
    if (busy) return;
    if (hasSecret) { setConfirmBack(true); setConfirmClose(true); return; }
    leaveManual();
  }
  function requestClose(next: boolean) {
    if (busy) return;
    if (next) onOpenChange(true);
    else if (hasSecret) setConfirmClose(true);
    else close();
  }
  return <>
    <Dialog open={open} onOpenChange={requestClose}>
      {/* keep-all stops a translated page from splitting Korean words mid-syllable. */}
      <DialogContent className={`connection-dialog flex flex-col gap-0 overflow-hidden p-0 ${showManual ? "max-w-3xl" : "max-w-xl break-keep"}`} onCloseAutoFocus={event => {
        if (!returnFocusRef) return;
        event.preventDefault();
        // The floating trigger becomes visible after the last modal releases
        // ownership. Never steal focus from another modal or a new route.
        requestAnimationFrame(() => {
          const target = returnFocusRef.current;
          if (target?.isConnected && !isModalOpen()) target.focus({ preventScroll: true });
        });
      }}>
        {open && !showManual && authConfig && <ConnectAiGuide authConfig={authConfig} firstRun={firstRun} onStarted={onStarted} onTokenCreated={onTokenCreated}
          onManual={() => setManual(true)} onClose={() => requestClose(false)} />}
        {showManual && <>
          <DialogHeader className="shrink-0 border-b border-border px-5 py-5 pr-14 sm:px-7 sm:pr-14">
            <DialogTitle>Connect an AI tool</DialogTitle>
            <DialogDescription>Choose your tool, add AKB, then check the result in that tool.</DialogDescription>
          </DialogHeader>
          {open && <div data-connection-scroll className="min-h-0 overflow-y-auto px-5 pt-5 sm:px-7" onFocusCapture={revealSetupFocus}><ConnectionSetup mcpOauthEnabled={mcpOauthEnabled} onTokenCreated={onTokenCreated} onDirtyChange={reportDirty} onSecretCreated={() => setCreatedSecret(true)} onBusyChange={setBusy} /></div>}
          <DialogFooter className="connection-dialog-footer shrink-0 border-t border-border px-5 py-3 sm:px-7">
            {quickAvailable && <Button variant="ghost" disabled={busy} onClick={backToQuick}>Back to the quick guide</Button>}
            <Button variant="outline" disabled={busy} onClick={() => requestClose(false)}>Close</Button>
          </DialogFooter>
        </>}
      </DialogContent>
    </Dialog>
    <ConfirmDialog className="connection-confirmation" open={confirmClose} onOpenChange={next => { setConfirmClose(next); if (!next) setConfirmBack(false); }} title={createdSecret ? "Have you saved your connection key?" : "Leave connection setup?"} description={createdSecret ? "Save the key or its configuration privately before closing. The new key cannot be shown again here. Closing does not revoke it." : "Your setup draft and any entered key will be cleared from this window. Existing keys and connections remain active."} confirmLabel={createdSecret ? (confirmBack ? "I've saved it — go back" : "I've saved it — close") : "Leave setup"} cancelLabel="Keep setup open" onConfirm={confirmBack ? leaveManual : close} />
  </>;
}
