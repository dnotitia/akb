import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type RefObject,
} from "react";
import { DocumentCreateForm } from "@/components/document-create-form";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { discardAsset } from "@/lib/api";
import { clearDocumentDraft } from "@/lib/document-draft";
import { useCurrentUser } from "@/contexts/current-user-context";

export interface DocumentCreateDialogProps {
  open: boolean;
  vault: string;
  initialCollection?: string;
  onOpenChange: (open: boolean) => void;
  onCreated: (path?: string) => void;
  returnFocusRef?: RefObject<HTMLElement | null>;
  /** Desktop workspace navigation width plus its visual breathing room. */
  desktopLeftOffset?: number;
}

/**
 * Vault-scoped document workbench. The dialog keeps creation in context while
 * giving the editor and metadata inspector enough room to feel like a focused
 * writing surface rather than a form squeezed into a popup.
 */
export function DocumentCreateDialog({
  open,
  vault,
  initialCollection,
  onOpenChange,
  onCreated,
  returnFocusRef,
  desktopLeftOffset = 112,
}: DocumentCreateDialogProps) {
  const userId = useCurrentUser()?.user_id ?? "";
  const [dirty, setDirty] = useState(false);
  const [creating, setCreating] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [discardOpen, setDiscardOpen] = useState(false);
  const [draftAssetIds, setDraftAssetIds] = useState<readonly string[]>([]);
  const [unclaimedAssetIds, setUnclaimedAssetIds] = useState<readonly string[]>([]);
  const slashMenuDismissRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    if (open) return;
    setDirty(false);
    setCreating(false);
    setUploading(false);
    setDiscardOpen(false);
    setDraftAssetIds([]);
    setUnclaimedAssetIds([]);
    slashMenuDismissRef.current = null;
  }, [open]);

  const handleSlashOpenChange = useCallback(
    (slashOpen: boolean, dismiss?: () => void) => {
      slashMenuDismissRef.current = slashOpen ? dismiss ?? null : null;
    },
    [],
  );

  function handleEscapeKeyDown(event: KeyboardEvent) {
    const dismissSlashMenu = slashMenuDismissRef.current;
    if (dismissSlashMenu) {
      event.preventDefault();
      event.stopPropagation();
      slashMenuDismissRef.current = null;
      dismissSlashMenu();
      return;
    }

    event.preventDefault();
    requestClose();
  }

  function requestClose() {
    if (creating) return;
    if (dirty || uploading) {
      setDiscardOpen(true);
      return;
    }
    onOpenChange(false);
  }

  function handleOpenChange(next: boolean) {
    if (next) onOpenChange(true);
    // Radix can request `false` when focus returns from a native file picker.
    // The composer owns its close paths explicitly so selecting a local image
    // can never dismiss a clean draft before the upload state is observable.
  }

  return (
    <>
      <Dialog open={open} onOpenChange={handleOpenChange}>
        <DialogContent
          hideClose
          className="flex h-dvh max-h-none w-full max-w-none flex-col gap-0 !overflow-hidden rounded-none border-0 p-0 sm:h-[calc(100dvh-1rem)] sm:w-[calc(100%-1rem)] sm:rounded-[var(--radius-md)] sm:border lg:left-[min(var(--document-dialog-left),calc(100vw-57rem))] lg:right-4 lg:h-[calc(100dvh-2rem)] lg:w-auto lg:translate-x-0"
          style={
            {
              "--document-dialog-left": `${desktopLeftOffset}px`,
            } as CSSProperties
          }
          onEscapeKeyDown={handleEscapeKeyDown}
          onInteractOutside={(event) => {
            // A document composer is a workbench, not a lightweight prompt.
            // Native file pickers and imprecise background clicks can move
            // focus outside the Radix layer; never let that dismiss the draft.
            // Cancel, Close, and Escape remain the explicit close paths.
            event.preventDefault();
          }}
          onCloseAutoFocus={(event) => {
            if (!returnFocusRef?.current) return;
            event.preventDefault();
            returnFocusRef.current.focus();
          }}
        >
          {open && (
            <DocumentCreateForm
              key={userId}
              vault={vault}
              initialCollection={initialCollection}
              onCreated={onCreated}
              onRequestClose={requestClose}
              onDirtyChange={setDirty}
              onCreatingChange={setCreating}
              onUploadingChange={setUploading}
              onSlashOpenChange={handleSlashOpenChange}
              onAssetIdsChange={setDraftAssetIds}
              onUnclaimedAssetIdsChange={setUnclaimedAssetIds}
            />
          )}
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={discardOpen}
        onOpenChange={setDiscardOpen}
        title="Discard this draft?"
        description={
          uploading
            ? "The image upload will be cancelled and your unsaved document will be lost."
            : "Your unsaved title, content, and document details will be lost."
        }
        confirmLabel="Discard draft"
        variant="destructive"
        onConfirm={async () => {
          // Only uploads made since the form opened are deleted: the form
          // leaves out those that came in with the restored draft, which
          // another tab may still be showing. Closing without a discard keeps
          // every upload so a reload can recover the draft; the server expires
          // what nobody saves. The limit: the new-document draft is one record
          // shared by every tab, so the tab that made an upload still deletes
          // it here even if another tab restored the draft and shows it; that
          // tab's create is then rejected with a message naming the image, and
          // its text is kept.
          await Promise.allSettled(
            [...new Set([...draftAssetIds, ...unclaimedAssetIds])].map((assetId) => discardAsset(vault, assetId)),
          );
          clearDocumentDraft(userId, vault);
          onOpenChange(false);
        }}
      />
    </>
  );
}
