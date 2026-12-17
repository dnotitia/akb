import { readWithAccessBoundary } from "@/lib/query-access-boundary";
import { DocumentReadingWorkspace } from "@/components/document-reading-workspace";
import { DocumentUnavailableState } from "@/components/document-unavailable-state";
import { DocumentFindBar, DocumentReaderToolsActions } from "@/components/document-reader-tools";
import { Suspense, lazy, useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { createPortal, flushSync } from "react-dom";
import { useReadingChrome } from "@/contexts/reading-chrome-context";
import { DocumentByline } from "@/components/document-byline";
import { documentAuthorName } from "@/lib/document-author";
import {
  Link,
  Navigate,
  useLocation,
  useNavigate,
  useParams,
  useSearchParams,
  type NavigateOptions,
} from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  CheckCircle2,
  Copy,
  Globe2,
  Link2,
  Info,
  SlidersHorizontal,
  History,
  Maximize2,
  Pencil,
  FileText,
} from "lucide-react";
import {
  ApiError,
  browseVault,
  discardAsset,
  deleteDocument,
  getDocument,
  getDocumentHistoryWithFallback,
  getRelations,
  getVaultInfo,
  type DocumentUpdateInput,
  type DocumentHistoryEntry,
  unpublishDoc,
  updateDocument,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { docUri } from "@/lib/uri";
import { DocumentWatch } from "@/components/document-watch";
import { WorkspacePin } from "@/components/workspace-pin";
import { sameCommitRef } from "@/lib/commit";
import { VAULT_SKILL_PATH } from "@/lib/skill";
import { vaultGuideHref } from "@/lib/vault-guide-navigation";
import { DocumentOutline } from "@/components/doc-outline";
import { readingDocumentHref } from "@/lib/reading-workspace";
import { DocumentView } from "@/components/document-view";
import { DocumentCopyButton, DocumentIconButton, DocumentReadModes, DocumentStatistics, DocumentTimestamp, type DocumentCopyHandle } from "@/components/document-reading-controls";
import { DocumentContextPanel } from "@/components/document-context-panel";
import { DocumentContents } from "@/components/document-contents";
import { DocumentReferences } from "@/components/document-references";
import { relationIsInVault } from "@/components/relations/relation-row-utils";
import { useReaderTools } from "@/contexts/reader-tools-context";
import { DocumentPublicationControl } from "@/components/document-publication-control";
import { ResourceCommandRow } from "@/components/resource-command-row";
import { ResourceBreadcrumb } from "@/components/resource-breadcrumb";
import { usePublishResourceLocation } from "@/contexts/resource-location-context";
import { useResourceNavigationGuard } from "@/contexts/resource-navigation-context";
import { usePreviewEditorSession } from "@/contexts/document-preview-editor-context";
import { useDocumentHistoryGuard } from "@/hooks/use-document-history-guard";
import { Alert } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { HistoryList } from "@/components/history-list";
import { DocumentAuthoringLayout } from "@/components/document-authoring-layout";
import { DocumentDetailsFields } from "@/components/document-details-fields";
import { changedDocumentDetails, documentDetailsEqual, documentDetailsFrom, type DocumentDetailsValues } from "@/lib/document-details";
import { MarkdownEditorFallback } from "@/components/markdown-editor-fallback";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { TooltipText } from "@/components/ui/tooltip-text";
import { InlineLoadingState, LoadingState } from "@/components/ui/loading-state";
import { Skeleton } from "@/components/ui/skeleton";
import { useVaultRefresh } from "@/contexts/vault-refresh-context";
import { RelationsPanel } from "@/components/relations/relations-panel";
import { useAccessVerification, useCurrentUser } from "@/contexts/current-user-context";
import { recordRecentDocumentView } from "@/lib/recent-document-views";
import { ResourceActionsMenu } from "@/components/resource-actions-menu";
import { ResourceDeleteDialog } from "@/components/resource-delete-dialog";
import { DocumentMoveDialog } from "@/components/document-move-dialog";
import { DocumentRenameDialog } from "@/components/document-rename-dialog";
import { ArchiveVerificationError, changeDocumentArchiveState, checkDocumentArchiveState, documentArchiveDisabledReason } from "@/lib/document-archive";
import { DocumentTitleConflictNotice } from "@/components/document-title-conflict-notice";
import { DocumentConflictNotice } from "@/components/document-conflict-notice";
import {
  clearDocumentEditDraft,
  createDocumentEditDraftId,
  DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
  DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
  documentEditDraftStorageKey,
  documentEditDraftTabId,
  loadDocumentEditDraft,
  listDocumentEditDrafts,
  saveDocumentEditDraft,
  type DocumentEditDraftLoadResult,
  type DocumentEditDraftInput,
  type StoredDocumentEditDraft,
} from "@/lib/document-draft";
import {
  documentCollection,
  documentTitleConflictFromError,
  documentTitleKey,
  findDocumentTitleConflict,
  type DocumentTitleConflict,
} from "@/lib/document-title-conflict";
import {
  unavailableImageIdsFromError,
  unavailableImageMessage,
} from "@/lib/unavailable-image-reference";

// The shared editor package is lazy-loaded so the read-only path
// (Rendered / Raw) stays cheap.
const MarkdownEditor = lazy(() => import("@/components/markdown-editor"));
const DocumentDiffView = lazy(() => import("@/components/document-diff-view"));

type DocView = "rendered" | "raw" | "edit" | "diff";
const EMPTY_DOCUMENT_HISTORY: DocumentHistoryEntry[] = [];

type BrowsedDocumentTitle = {
  type: "document";
  name: string;
  path: string;
};

function isBrowsedDocumentTitle(item: unknown): item is BrowsedDocumentTitle {
  if (!item || typeof item !== "object") return false;
  const candidate = item as Record<string, unknown>;
  return (
    candidate.type === "document" &&
    typeof candidate.name === "string" &&
    typeof candidate.path === "string"
  );
}

function documentIdentity(vault: string, document: Record<string, any>): string {
  return typeof document.uri === "string" && document.uri
    ? document.uri
    : `${vault}:${String(document.path || "")}`;
}

function validRevision(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function isRevisionConflict(error: unknown): error is ApiError {
  return (
    error instanceof ApiError &&
    error.status === 409 &&
    (error.detail as { code?: unknown } | null)?.code === "conflict"
  );
}

interface DocumentPageProps {
  /** Search-launched previews are read-first and keep the search route behind them. */
  presentation?: "page" | "preview";
  /** A background editor cannot intercept the foreground preview's history. */
  active?: boolean;
  onClosePreview?: () => void;
}

export default function DocumentPage(props: DocumentPageProps) {
  const user = useCurrentUser();
  // Local drafts and editor state must never survive an account switch.
  return <DocumentReadingWorkspace enabled={props.presentation !== "preview"}>
    <DocumentPageContent key={user?.user_id ?? "anonymous"} {...props} />
  </DocumentReadingWorkspace>;
}

function DocumentPageContent({
  presentation = "page",
  active = true,
  onClosePreview,
}: DocumentPageProps) {
  const { name, id } = useParams<{ name: string; id: string }>();
  const currentUser = useCurrentUser();
  const readingChrome = useReadingChrome();
  const readerTools = useReaderTools();
  const [referenceMode, setReferenceMode] = useState<"map" | "list">("list");
  const { checking: accessChecking, revision: accessRevision } = useAccessVerification();
  const resourceScope = JSON.stringify([name, id, currentUser?.user_id, accessRevision]);
  const viewId = useId();
  const navigate = useNavigate();
  const routeLocation = useLocation();
  const queryClient = useQueryClient();
  const { refetchTree } = useVaultRefresh();
  const [searchParams] = useSearchParams();
  const commitHash = searchParams.get("commit") || undefined;
  const rawView = searchParams.get("view");
  const view: DocView =
    rawView === "raw"
      ? "raw"
      : rawView === "edit"
        ? "edit"
        : rawView === "diff" && commitHash
          ? "diff"
          : "rendered";
  const isDiffMode = view === "diff";
  // Diff owns revision validation and its compatibility/error states. Keep the
  // surrounding document identity on HEAD so a stale or mistyped revision can
  // still render the comparison frame instead of replacing the whole page with
  // the generic document error state.
  const documentVersion = isDiffMode ? undefined : commitHash;
  const [pendingView, setPendingView] = useState<DocView | null>(null);
  const [pendingNavigation, setPendingNavigation] = useState<{ href: string; options?: NavigateOptions } | { proceed: () => void; history?: boolean } | null>(null);
  const [leavingEditor, setLeavingEditor] = useState(false);
  useLayoutEffect(() => {
    // A confirmed transition is not permanent permission to leave. The same
    // editor may remain mounted behind a preview or be reused by another route.
    setLeavingEditor(false);
  }, [active, routeLocation.key]);
  const editorMenuDismissRef = useRef<(() => void) | null>(null);
  const navigationFocusRef = useRef<HTMLDivElement | null>(null);
  const [pendingExistingPath, setPendingExistingPath] = useState<string | null>(null);
  const [override, setOverride] = useState<{ scope: string; value: any } | null>(null);
  const docOverride = override?.scope === resourceScope ? override.value : null;
  const setDocOverride = (value: any) => setOverride(value ? { scope: resourceScope, value } : null);
  const [articleEl, setArticleEl] = useState<HTMLElement | null>(null);
  const [moveOpen, setMoveOpen] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiveNotice, setArchiveNotice] = useState("");
  const [archivePending, setArchivePending] = useState<{ vault: string; ref: string; status: "active" | "archived" } | null>(null);
  const [localDetailsOpen, setLocalDetailsOpen] = useState(false);
  const detailsOpen = readingChrome?.detailsOpen ?? localDetailsOpen;
  const setDetailsOpen = readingChrome?.setDetailsOpen ?? setLocalDetailsOpen;
  const [detailsTab, setDetailsTab] = useState<"info" | "relations" | "history">("info");
  const [contextFocusRequest, setContextFocusRequest] = useState(0);
  const [historyReturnFocus, setHistoryReturnFocus] = useState<string | null>(null);
  const historyReturnFocusRef = useRef<HTMLButtonElement | null>(null);
  const finishHistoryReturnFocus = useCallback(() => setHistoryReturnFocus(null), []);
  const [copyNotice, setCopyNotice] = useState<{ label: string } | null>(null);
  useEffect(() => {
    if (!copyNotice) return;
    const timer = window.setTimeout(() => setCopyNotice(null), 2500);
    return () => window.clearTimeout(timer);
  }, [copyNotice]);
  const detailsTriggerRef = useRef<HTMLButtonElement | null>(null);
  const publicationTriggerRef = useRef<HTMLButtonElement | null>(null);
  const copyActionRef = useRef<DocumentCopyHandle | null>(null);
  const linkCopyActionRef = useRef<DocumentCopyHandle | null>(null);
  const menuHandoff = useRef<"copy" | "link" | "publication" | "reading" | null>(null);
  useEffect(() => {
    setDetailsOpen(false);
    setRenameOpen(false);
    setCopyNotice(null);
    setDetailsTab("info");
    setHistoryReturnFocus(null);
    menuHandoff.current = null;
  }, [resourceScope, setDetailsOpen]);
  const actionsTriggerRef = useRef<HTMLButtonElement | null>(null);
  const lastConnectionsRequest = useRef(readingChrome?.connectionManagerRequest ?? 0);
  useEffect(() => {
    const request = readingChrome?.connectionManagerRequest ?? 0;
    if (request === lastConnectionsRequest.current) return;
    lastConnectionsRequest.current = request;
    detailsTriggerRef.current = readingChrome?.connectionManagerOpener?.current ?? null;
    setHistoryReturnFocus(null); setDetailsTab("relations"); setDetailsOpen(true);
    setContextFocusRequest(value => value + 1);
  }, [readingChrome?.connectionManagerRequest, readingChrome?.connectionManagerOpener, setDetailsOpen]);
  const editButtonRef = useRef<HTMLButtonElement | null>(null);
  const cancelEditButtonRef = useRef<HTMLButtonElement | null>(null);
  const editTitleRef = useRef<HTMLInputElement | HTMLHeadingElement | null>(null);
  const mountEditTitle = useCallback((input: HTMLInputElement | HTMLHeadingElement | null) => {
    editTitleRef.current = input;
    if (!input) return;
    // Start the document form at its title. Body autofocus can scroll this
    // field behind the command row, especially in a short viewport.
    const canvas = input.closest<HTMLElement>("#document-reading-canvas");
    if (canvas) canvas.scrollTop = 0;
    input.focus({ preventScroll: true });
  }, []);
  const titleConflictRef = useRef<HTMLDivElement | null>(null);
  const diffOriginHashRef = useRef<string | null>(null);
  const wasDiffModeRef = useRef(false);
  const restoreEditFocusRef = useRef(false);
  // The editor owns its document state; remount via `editorKey` when hydrating
  // a fresh server value rather than treating `value` as controlled.
  const [editingContent, setEditingContent] = useState("");
  const [editingTitle, setEditingTitle] = useState("");
  const [editingAssetIds, setEditingAssetIds] = useState<readonly string[]>([]);
  const [editingAssetExpirations, setEditingAssetExpirations] = useState<Readonly<Record<string, string>>>({});
  const [unclaimedAssetIds, setUnclaimedAssetIds] = useState<readonly string[]>([]);
  const [originalContent, setOriginalContent] = useState("");
  const [originalTitle, setOriginalTitle] = useState("");
  const [originalDetails, setOriginalDetails] = useState(() => documentDetailsFrom({}));
  const [editingDetails, setEditingDetails] = useState(() => documentDetailsFrom({}));
  const summaryFieldRef = useRef<HTMLTextAreaElement>(null);
  const focusDetailsRef = useRef(false);
  const readingScrollRef = useRef(0);
  const returnReadModeRef = useRef<DocView>("rendered");
  const [titleTouched, setTitleTouched] = useState(false);
  const [serverTitleConflict, setServerTitleConflict] = useState<DocumentTitleConflict | null>(null);
  const [editorKey, setEditorKey] = useState(0);
  const [savingBody, setSavingBody] = useState(false);
  const [uploadingImage, setUploadingImage] = useState(false);
  const [claimedAssetIds, setClaimedAssetIds] = useState<readonly string[] | null>(null);
  const [bodyError, setBodyError] = useState("");
  // The unavailable-image message last shown. A body edit clears only that
  // body error; the others stay in view.
  const unavailableImageErrorRef = useRef("");
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const [moveNotice, setMoveNotice] = useState<{ collection: string } | null>(null);
  const [editBaseCommit, setEditBaseCommit] = useState<string | null>(null);
  const [saveConflict, setSaveConflict] = useState(false);
  const [rebasing, setRebasing] = useState(false);
  const [draftStatus, setDraftStatus] = useState<
    "idle" | "restored" | "saving" | "saved" | "error" | "expired" | "incompatible" | "unavailable"
  >("idle");
  const [draftNotice, setDraftNotice] = useState("");
  const [draftRecovery, setDraftRecovery] = useState<DocumentEditDraftLoadResult | null>(null);
  const [editorInitialContent, setEditorInitialContent] = useState("");
  // The editor's Markdown roundtrip is not byte-identity: adopt the first
  // post-hydration emission as the new `originalContent` baseline so the
  // editor doesn't flash "UNSAVED" the moment it mounts.
  const hydratedKey = useRef<number | null>(null);
  const editorHydrationModeRef = useRef<"server" | "draft">("server");
  const documentIdentityRef = useRef<string | null>(null);
  // Set from the commit where the document identity changed until the page's
  // `[editorKey]` effect resets it on the next commit, whether or not an
  // editor is shown (read view, loading). In that commit the page state still
  // holds the previous document while `doc` is already the new one, so the
  // two effects that store a draft skip it: no snapshot is kept for the
  // unmount save and no debounced local save is started. The editor that
  // unmounts was editing the previous document, so it deletes nothing.
  const identityChangingRef = useRef(false);
  const hydratedDocumentSnapshotRef = useRef<unknown>(null);
  const editBaseCommitRef = useRef<string | null>(null);
  const draftHydratedForRef = useRef<string | null>(null);
  const draftSessionRef = useRef<StoredDocumentEditDraft | null>(null);
  // The other tabs' drafts this visit to edit mode was restored from. A save
  // or a discard here settles them too. Kept apart from the draft session,
  // which is dropped whenever no changes are left.
  const restoredFromRef = useRef<StoredDocumentEditDraft["supersedes"]>(undefined);
  // Leaving edit mode with no unsaved draft forgets them: a later, unrelated
  // edit on this page must leave the source drafts stored. A draft kept by
  // "Leave document" is still that restored edit.
  useEffect(() => {
    if (view !== "edit" && !draftSessionRef.current) restoredFromRef.current = undefined;
  }, [view]);
  // Uploads that came in with a restored draft. This page never deletes them:
  // the tab that made them may still be showing them, and a duplicated tab
  // restores its source's draft under the same tab and draft id. The server
  // expires an upload nobody saves.
  const inheritedAssetIdsRef = useRef(new Set<string>());
  const draftTabIdRef = useRef<string | null>(null);
  const skipNextDraftSaveRef = useRef(false);
  const restoredDraftRevisionRef = useRef<number | null>(null);
  const draftRevisionRef = useRef(0);
  const storageSaveTimerRef = useRef<number | null>(null);
  const latestDraftInputRef = useRef<DocumentEditDraftInput | null>(null);
  const editingSnapshotRef = useRef({
    title: "",
    content: "",
    details: documentDetailsFrom({}),
    assetIds: [] as readonly string[],
    assetExpirations: {} as Readonly<Record<string, string>>,
  });
  const contentChanged = editingContent !== originalContent;
  const normalizedEditingTitle = documentTitleKey(editingTitle);
  const titleChanged = normalizedEditingTitle !== documentTitleKey(originalTitle);
  const isDirty = contentChanged || titleChanged || !documentDetailsEqual(editingDetails, originalDetails);
  const hasUnsavedWork = isDirty || uploadingImage || unclaimedAssetIds.length > 0;
  const requestEditorExit = useCallback((proceed: () => void) => {
    if (view === "edit" && (hasUnsavedWork || savingBody || rebasing)) setPendingNavigation({ proceed });
    else proceed();
  }, [hasUnsavedWork, rebasing, savingBody, view]);
  useDocumentHistoryGuard(active && !leavingEditor && view === "edit" && (hasUnsavedWork || savingBody || rebasing),
    (proceed) => setPendingNavigation({ proceed, history: true }));
  usePreviewEditorSession(view === "edit" ? {
    requestExit: requestEditorExit,
    dismissMenu: () => {
      const dismiss = editorMenuDismissRef.current;
      if (!dismiss) return false;
      editorMenuDismissRef.current = null;
      dismiss();
      return true;
    },
  } : null);
  const handleEditorMenuChange = useCallback((open: boolean, dismiss?: () => void) => {
    editorMenuDismissRef.current = open ? dismiss ?? null : null;
  }, []);
  const confirmResourceNavigation = useCallback((href: string, options?: NavigateOptions) => {
    setPendingNavigation({ href, options });
    return false;
  }, []);
  const continueNavigation = useResourceNavigationGuard(
    view === "edit" && (hasUnsavedWork || savingBody || rebasing)
      ? confirmResourceNavigation
      : null,
  );

  useEffect(() => {
    editingSnapshotRef.current = {
      title: editingTitle,
      content: editingContent,
      details: editingDetails,
      assetIds: editingAssetIds,
      assetExpirations: editingAssetExpirations,
    };
  }, [editingAssetExpirations, editingAssetIds, editingContent, editingTitle, editingDetails]);

  useEffect(() => {
    // A real editor can emit one canonicalization event while mounting. The
    // page state already owns the server/draft baseline, so user input from
    // the mounted editor must not be mistaken for that first emission (the
    // mock editor has no mount event and otherwise makes clear() rewrite the
    // OCC base to an empty string). The key also changes with the document
    // identity, so this commit, which renders the new document's state, ends
    // the identity change.
    hydratedKey.current = editorKey;
    identityChangingRef.current = false;
  }, [editorKey]);

  function setBaseCommit(commit: string | null) {
    editBaseCommitRef.current = commit;
    setEditBaseCommit(commit);
  }

  function currentDraftInput(
    overrides: Partial<{
      baseCommit: string;
      baseTitle: string;
      baseBody: string;
      baseDetails: DocumentDetailsValues;
      details: DocumentDetailsValues;
      title: string;
      body: string;
      assetIds: readonly string[];
      assetExpiresAt: Readonly<Record<string, string>>;
    }> = {},
  ) {
    if (!currentUserId || !name || !doc?.path || !editBaseCommitRef.current) return null;
    if (!draftSessionRef.current) {
      draftSessionRef.current = {
        version: 2,
        kind: "document-edit",
        draftId: createDocumentEditDraftId(),
        tabId: draftTabIdRef.current || documentEditDraftTabId(),
        userId: currentUserId,
        vault: name,
        document: documentIdentity(name, doc),
        baseCommit: editBaseCommitRef.current,
        baseTitle: originalTitle,
        baseBody: originalContent,
        baseDetails: originalDetails,
        details: editingDetails,
        title: editingTitle,
        body: editingContent,
        assetIds: [...editingAssetIds],
        assetExpiresAt: { ...editingAssetExpirations },
        editorVersion: DOCUMENT_EDIT_DRAFT_EDITOR_VERSION,
        markdownProfile: DOCUMENT_EDIT_DRAFT_MARKDOWN_PROFILE,
        updatedAt: new Date().toISOString(),
        expiresAt: new Date().toISOString(),
      };
    }
    const session = draftSessionRef.current;
    return {
      ...session,
      userId: currentUserId,
      vault: name,
      document: documentIdentity(name, doc),
      baseCommit: overrides.baseCommit ?? editBaseCommitRef.current,
      baseTitle: overrides.baseTitle ?? originalTitle,
      baseBody: overrides.baseBody ?? originalContent,
      baseDetails: overrides.baseDetails ?? originalDetails,
      details: overrides.details ?? editingDetails,
      title: overrides.title ?? editingTitle,
      body: overrides.body ?? editingContent,
      assetIds: [...(overrides.assetIds ?? editingAssetIds)],
      assetExpiresAt: {
        ...(overrides.assetExpiresAt ?? editingAssetExpirations),
      },
      tabId: draftTabIdRef.current || session.tabId,
      // Stored so this tab still knows them after a reload.
      supersedes: restoredFromRef.current,
    };
  }

  function persistEditDraft(overrides: Parameters<typeof currentDraftInput>[0] = {}): boolean {
    const input = currentDraftInput(overrides);
    if (!input) return false;
    latestDraftInputRef.current = input;
    const saved = saveDocumentEditDraft(input);
    setDraftStatus(saved ? "saved" : "error");
    setDraftNotice(saved ? "Draft saved locally" : "Could not save this draft locally; it remains only in this tab.");
    return saved;
  }

  useEffect(() => {
    if (!moveNotice) return;
    const timer = window.setTimeout(() => setMoveNotice(null), 4_500);
    return () => window.clearTimeout(timer);
  }, [moveNotice]);

  const docId = id ? decodeURIComponent(id) : "";

  const applyView = (next: DocView) => {
    const p = new URLSearchParams(searchParams);
    if (next === "rendered") p.delete("view");
    else p.set("view", next);
    updateRouteParams(p, { replace: true });
  };
  const setView = (next: DocView) => {
    // Leaving Edit with unsaved changes routes through a ConfirmDialog
    // (design system bans window.confirm); the actual switch happens on confirm.
    if (view === "edit" && next !== "edit" && hasUnsavedWork) {
      setPendingView(next);
      return;
    }
    if (view === "edit" && next !== "edit") {
      restoreEditFocusRef.current = true;
    }
    applyView(next);
  };

  function updateRouteParams(
    params: URLSearchParams,
    options: { replace: boolean },
  ) {
    const search = params.toString();
    navigate(
      {
        pathname: routeLocation.pathname,
        search: search ? `?${search}` : "",
      },
      {
        ...options,
        // Rendered/Raw and version changes must not discard the search route
        // stored in history state, otherwise the preview unexpectedly becomes
        // a full-page document navigation.
        state: routeLocation.state,
      },
    );
  }

  function openFullPage(nextView: DocView = view) {
    const p = new URLSearchParams(searchParams);
    if (nextView === "rendered") p.delete("view");
    else p.set("view", nextView);
    const search = p.toString();
    requestEditorExit(() => navigate(
      {
        pathname: routeLocation.pathname,
        search: search ? `?${search}` : "",
      },
      { replace: true, state: null },
    ));
  }

  function requestEdit(details = false) {
    readingScrollRef.current = navigationFocusRef.current?.scrollTop ?? 0;
    returnReadModeRef.current = view === "raw" ? "raw" : "rendered";
    focusDetailsRef.current = details;
    setDetailsOpen(false);
    setHistoryReturnFocus(null);
    setView("edit");
  }

  const vaultInfoQuery = useQuery({
    queryKey: ["document-vault-info", name, currentUser?.user_id, accessRevision],
    queryFn: () => getVaultInfo(name!),
    enabled: Boolean(name) && !accessChecking,
    retry: false,
  });
  const verifiedVault = !accessChecking && !vaultInfoQuery.isError ? vaultInfoQuery.data : null;
  const vaultRole = verifiedVault?.role ?? null;
  const vaultKind = vaultInfoQuery.isError ? "error" : verifiedVault ? (verifiedVault.is_external_git ? "mirror" : "normal") : null;
  const vaultReadOnly = !verifiedVault || Boolean(verifiedVault.is_archived || verifiedVault.is_external_git);

  useEffect(() => {
    if (view === "edit" || !restoreEditFocusRef.current) return;
    restoreEditFocusRef.current = false;
    const frame = window.requestAnimationFrame(() => {
      if (navigationFocusRef.current) navigationFocusRef.current.scrollTop = readingScrollRef.current;
      editButtonRef.current?.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [view]);

  const docQuery = useQuery({
    queryKey: ["document", name, docId, documentVersion, currentUser?.user_id, accessRevision],
    queryFn: ({ queryKey, signal }) => readWithAccessBoundary(queryClient, queryKey, () => getDocument(name!, docId, documentVersion), signal),
    enabled: !!name && !!docId && !accessChecking,
    retry: false,
  });

  useEffect(() => {
    if (import.meta.env.VITE_AKB_TEST_MODE !== "mock" || !name || !docId) return;
    const onMockRefetch = (event: Event) => {
      const detail = (event as CustomEvent<{ vault?: unknown; document?: unknown }>).detail;
      if (detail?.vault !== name || detail.document !== docId) return;
      void queryClient.refetchQueries({ queryKey: ["document", name, docId] });
    };
    window.addEventListener("akb:mock-document-refetch", onMockRefetch);
    return () => window.removeEventListener("akb:mock-document-refetch", onMockRefetch);
  }, [docId, name, queryClient]);

  const documentAccessDenied = docQuery.error instanceof ApiError && [401, 403, 404].includes(docQuery.error.status);
  const doc = useMemo(() => {
    if (documentAccessDenied || !docQuery.data) return null;
    // A saved-body override must not mask a subsequent title-only rename.
    return docOverride ? { ...docOverride, title: docQuery.data.title } : docQuery.data;
  }, [documentAccessDenied, docQuery.data, docOverride]);
  // Dates also come from the current server snapshot, never an optimistic clock.
  const lastEditedAt = docQuery.data?.updated_at;
  useEffect(() => {
    // Access verification intentionally removes the previous query's data.
    // If that temporarily unmounts a dirty editor, seed its next mount from
    // the in-memory draft, not the original server body. This does not carry
    // authorized resource data across scopes; a new resource resets the seed
    // in the identity hydration effect below.
    if ((accessChecking || !doc) && view === "edit" && documentIdentityRef.current) {
      setEditorInitialContent(editingSnapshotRef.current.content);
      editorHydrationModeRef.current = "draft";
    }
  }, [accessChecking, doc, view]);
  // Publish only the current query's resolved identity, never an optimistic
  // override left over from the preceding resource or a denied background read.
  const resolvedLocation = name && docQuery.data && !docQuery.isError && !accessChecking ? {
    vault: name,
    title: docQuery.data.title || "Untitled document",
    kind: "Document" as const,
    collectionPath: documentCollection(docQuery.data.path || ""),
    resourceRef: docQuery.data.path,
    status: docQuery.data.status,
  } : null;
  usePublishResourceLocation(resolvedLocation, presentation === "page");
  const historyQuery = useQuery({
    queryKey: ["document-history", name, doc?.path, currentUser?.user_id, accessRevision],
    queryFn: ({ queryKey, signal }) => readWithAccessBoundary(queryClient, queryKey, () => getDocumentHistoryWithFallback(name!, doc!.path, 20), signal),
    enabled: Boolean(name && doc?.path) && !accessChecking,
    staleTime: 30_000,
    retry: false,
  });
  const historyDenied = historyQuery.error instanceof ApiError && [401, 403, 404].includes(historyQuery.error.status);
  const provenance = historyDenied ? EMPTY_DOCUMENT_HISTORY : historyQuery.data?.history ?? EMPTY_DOCUMENT_HISTORY;
  const currentUserId = currentUser?.user_id;
  const editTitleCandidatesQuery = useQuery({
    queryKey: ["document-edit-title-candidates", name],
    queryFn: () => browseVault(name!),
    enabled: Boolean(name && view === "edit"),
    staleTime: 30_000,
  });
  const editTitleCandidates = useMemo(
    () =>
      (editTitleCandidatesQuery.data?.items || [])
        .filter(isBrowsedDocumentTitle)
        .map((item) => ({ name: item.name, path: item.path })),
    [editTitleCandidatesQuery.data?.items],
  );
  const detectedTitleConflict = useMemo(
    () =>
      titleChanged && doc?.path
        ? findDocumentTitleConflict(
            editTitleCandidates,
            normalizedEditingTitle,
            documentCollection(doc.path),
            doc.path,
          )
        : null,
    [
      doc?.path,
      editTitleCandidates,
      normalizedEditingTitle,
      titleChanged,
    ],
  );
  const titleConflict =
    serverTitleConflict ?? (titleTouched ? detectedTitleConflict : null);
  const titleError =
    titleTouched && !normalizedEditingTitle ? "Enter a document title." : "";
  const titleDescriptionIds = [
    titleError ? "document-edit-title-error" : "",
    titleConflict ? "document-edit-title-conflict" : "",
  ]
    .filter(Boolean)
    .join(" ");

  useEffect(() => {
    const loaded = docQuery.data;
    if (!currentUserId || !name || !loaded?.path || !loaded?.title) return;
    recordRecentDocumentView(currentUserId, {
      vault: name,
      path: loaded.path,
      title: loaded.title,
      type: loaded.type,
      updatedAt: loaded.updated_at,
    });
  }, [currentUserId, docQuery.data, name]);

  // A versioned read reports current_commit = the requested version (not HEAD),
  // so `doc` alone can't reveal the doc's true latest commit. While a commit is
  // pinned, fetch HEAD separately so we can tell a pin that IS the latest (a
  // Recent-activity / commit-log click on the newest commit) apart from a
  // genuinely older one. The key matches the un-pinned docQuery key so the two
  // share a cache entry rather than double-fetching HEAD.
  const headQuery = useQuery({
    queryKey: ["document", name, docId, undefined, currentUser?.user_id, accessRevision],
    queryFn: ({ queryKey, signal }) => readWithAccessBoundary(queryClient, queryKey, () => getDocument(name!, docId), signal),
    enabled: !!name && !!docId && !!commitHash && !isDiffMode && !accessChecking,
    retry: false,
  });
  const headCommit = commitHash
    ? isDiffMode
      ? doc?.current_commit
      : headQuery.data?.current_commit
    : doc?.current_commit;
  // Genuinely historical only when the pin points at a commit OTHER than HEAD.
  // sameCommitRef does a prefix-tolerant compare (the commit log links 12-char
  // short hashes; current_commit is the full SHA) and returns false while HEAD
  // is still loading — so a real older version is never briefly editable.
  const isHistorical = !!commitHash && !sameCommitRef(commitHash, headCommit);
  const isGuideDocument = doc?.path === VAULT_SKILL_PATH;
  const canEdit =
    !vaultReadOnly &&
    !isHistorical &&
    !isDiffMode &&
    (isGuideDocument ? vaultRole === "owner" : vaultRole === "writer" || vaultRole === "admin" || vaultRole === "owner");

  // Publishing has its own policy: the guide's owner-only editing restriction
  // does not apply to publications, but historical/diff views must not publish HEAD.
  const publishDisabledReason = accessChecking || vaultInfoQuery.isPending
    ? "Checking publishing access…"
    : !verifiedVault ? "Publishing access could not be verified."
    : isHistorical || isDiffMode ? "Open the latest document to manage publications."
    : verifiedVault.is_archived ? "Restore this Vault before managing publications."
    : verifiedVault.is_external_git ? "External Git vaults are read-only."
    : !["writer", "admin", "owner"].includes(vaultRole ?? "") ? "Writer access or higher is required to publish."
    : undefined;

  const selectedHistoryIndex = useMemo(
    () =>
      commitHash
        ? provenance.findIndex((entry) => sameCommitRef(entry.hash, commitHash))
        : -1,
    [commitHash, provenance],
  );
  const selectedHistoryEntry: DocumentHistoryEntry | undefined =
    selectedHistoryIndex >= 0 ? provenance[selectedHistoryIndex] : undefined;
  const baseHistoryEntry: DocumentHistoryEntry | undefined =
    selectedHistoryIndex >= 0 ? provenance[selectedHistoryIndex + 1] : undefined;

  useEffect(() => {
    if (isDiffMode) {
      wasDiffModeRef.current = true;
      return;
    }
    if (!wasDiffModeRef.current || !diffOriginHashRef.current) return;
    wasDiffModeRef.current = false;
    setHistoryReturnFocus(diffOriginHashRef.current);
    setDetailsTab("history");
    setDetailsOpen(true);
  }, [isDiffMode, setDetailsOpen]);

  // Each response belongs to this resource/account/access revision. Old
  // requests may populate their own cache, but cannot update the next reader.
  const relationsQuery = useQuery({
    queryKey: ["document-relations", name, doc?.path, currentUser?.user_id, accessRevision, doc?.current_commit],
    queryFn: ({ queryKey, signal }) => readWithAccessBoundary(queryClient, queryKey, () => getRelations(name!, doc.path), signal),
    enabled: !!name && !!doc?.path && !accessChecking,
    retry: false,
  });
  const relationsDenied = relationsQuery.error instanceof ApiError && [401, 403, 404].includes(relationsQuery.error.status);
  const relations = accessChecking || relationsDenied ? [] : relationsQuery.data?.relations || [];
  const relationsError = !accessChecking && relationsQuery.isError;
  const reloadRelations = () => {
    if (name && doc?.path && !accessChecking) void relationsQuery.refetch();
  };

  useEffect(() => {
    const d = docQuery.data;
    if (!d?.path || !name || hydratedDocumentSnapshotRef.current === d) return;
    // Effect replay must not replace a recovered draft with the same cached
    // server snapshot before the restored state has committed.
    hydratedDocumentSnapshotRef.current = d;

    const identity = documentIdentity(name, d);
    const identityChanged = documentIdentityRef.current !== identity;
    const preserveEditState =
      view === "edit" &&
      (isDirty ||
        draftStatus === "restored" ||
        draftStatus === "saving" ||
        draftStatus === "saved" ||
        draftStatus === "error" ||
        draftStatus === "expired" ||
        saveConflict);

    if (identityChanged) {
      documentIdentityRef.current = identity;
      identityChangingRef.current = true;
      draftHydratedForRef.current = null;
      draftSessionRef.current = null;
      inheritedAssetIdsRef.current.clear();
      restoredFromRef.current = undefined;
      skipNextDraftSaveRef.current = false;
      draftTabIdRef.current = currentUserId ? documentEditDraftTabId() : null;
      setDocOverride(null);
      setBodyError("");
      setTitleTouched(false);
      setServerTitleConflict(null);
      setSaveConflict(false);
      setDraftRecovery(null);
      setDraftStatus("idle");
      setDraftNotice("");
      setClaimedAssetIds(null);
      setOriginalContent(d.content || "");
      setEditingContent(d.content || "");
      setOriginalTitle(d.title || "");
      setEditingTitle(d.title || "");
      setOriginalDetails(documentDetailsFrom(d));
      setEditingDetails(documentDetailsFrom(d));
      setEditingAssetIds([]);
      setEditingAssetExpirations({});
      setUnclaimedAssetIds([]);
      setEditorInitialContent(d.content || "");
      editorHydrationModeRef.current = "server";
      hydratedKey.current = null;
      setBaseCommit(validRevision(d.current_commit) ? d.current_commit : null);
      setEditorKey((k) => k + 1);
    } else if (!preserveEditState) {
      // A clean editor can follow an external refresh. Once the user has a
      // dirty draft, this branch is never used, so the base revision remains
      // pinned until the user explicitly reapplies it to the latest version.
      setOriginalContent(d.content || "");
      setEditingContent(d.content || "");
      setOriginalTitle(d.title || "");
      setEditingTitle(d.title || "");
      setOriginalDetails(documentDetailsFrom(d));
      setEditingDetails(documentDetailsFrom(d));
      setEditingAssetIds([]);
      setEditingAssetExpirations({});
      setUnclaimedAssetIds([]);
      setEditorInitialContent(d.content || "");
      editorHydrationModeRef.current = "server";
      hydratedKey.current = null;
      setBaseCommit(validRevision(d.current_commit) ? d.current_commit : null);
      setEditorKey((k) => k + 1);
    }

    if (d.path && d.path !== docId) {
      navigate({
        pathname: `/vault/${name}/doc/${encodeURIComponent(d.path)}`,
        search: routeLocation.search,
        hash: routeLocation.hash,
      }, {
        replace: true,
        state: routeLocation.state,
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [docQuery.data]);

  useEffect(() => {
    const d = docQuery.data;
    if (view !== "edit" || !d?.path || !name || !currentUserId) return;
    const identity = documentIdentity(name, d);
    const hydrationKey = `${currentUserId}\u0000${identity}`;
    if (draftHydratedForRef.current === hydrationKey) return;
    draftHydratedForRef.current = hydrationKey;
    draftTabIdRef.current ||= documentEditDraftTabId();
    const result = loadDocumentEditDraft(
      currentUserId,
      name,
      identity,
      draftTabIdRef.current,
    );
    setDraftRecovery(
      result.status === "expired" || result.status === "incompatible" ? result : null,
    );

    if (result.status === "restored" || result.status === "expired") {
      const stored = result.draft;
      for (const assetId of stored.assetIds) inheritedAssetIdsRef.current.add(assetId);
      const sameTab = stored.tabId === draftTabIdRef.current;
      // Another tab's draft is copied, and the copy is stored only once edited
      // (unedited, it would be restored again after its source was saved). Until
      // then the source tab cannot see this tab shows the same uploads: if it
      // discards them first, a save here is rejected and names the missing images.
      draftSessionRef.current = sameTab
        ? stored
        : { ...stored, draftId: createDocumentEditDraftId(), tabId: draftTabIdRef.current };
      // Saving or discarding a copy also settles the draft it came from, so a
      // reload does not restore that one again.
      restoredFromRef.current = sameTab || result.status === "expired"
        ? stored.supersedes
        : [
            { tabId: stored.tabId, draftId: stored.draftId, updatedAt: stored.updatedAt },
            ...(stored.supersedes ?? []),
          ];
      skipNextDraftSaveRef.current = true;
      restoredDraftRevisionRef.current = draftRevisionRef.current;
      setOriginalContent(stored.baseBody);
      setOriginalTitle(stored.baseTitle);
      setOriginalDetails(stored.baseDetails ?? documentDetailsFrom(d));
      setEditingDetails(stored.details ?? documentDetailsFrom(d));
      setEditingContent(stored.body);
      setEditingTitle(stored.title);
      setEditingAssetIds(stored.assetIds);
      setEditingAssetExpirations(stored.assetExpiresAt ?? {});
      setUnclaimedAssetIds(stored.assetIds);
      setEditorInitialContent(stored.body);
      editorHydrationModeRef.current = "draft";
      hydratedKey.current = null;
      setBaseCommit(validRevision(stored.baseCommit) ? stored.baseCommit : null);
      setEditorKey((k) => k + 1);
      setDraftStatus(result.status === "expired" ? "expired" : "restored");
      setDraftNotice(
        result.status === "expired"
          ? "This draft has expired. Its text is kept for copying; attached images may no longer be available."
          : "Local draft restored",
      );
    } else if (result.status === "incompatible") {
      setDraftStatus("incompatible");
      setDraftNotice(
        "This draft uses an incompatible editor profile. Its original text remains available to copy.",
      );
    } else if (result.status === "storage-unavailable") {
      setDraftStatus("unavailable");
      setDraftNotice("Local draft storage is unavailable; edits remain only in this tab.");
    }
  }, [currentUserId, docQuery.data, name, view]);

  useEffect(() => {
    if (view !== "edit" || identityChangingRef.current || !currentUserId || !name || !doc?.path) return;
    if (draftStatus === "expired" || draftStatus === "incompatible" || draftStatus === "unavailable") {
      return;
    }
    if (
      skipNextDraftSaveRef.current ||
      (draftStatus === "restored" &&
        draftRevisionRef.current === restoredDraftRevisionRef.current)
    ) {
      // A replay still has the initial clean render's state. Consume this
      // marker only once the recovered draft has reached a committed render.
      if (draftStatus === "restored") skipNextDraftSaveRef.current = false;
      return;
    }
    if (!isDirty) {
      // Only the stored draft goes. Its uploads stay: undo can bring a removed
      // image back.
      if (draftSessionRef.current) clearDocumentEditDraft(draftSessionRef.current);
      draftSessionRef.current = null;
      setDraftStatus("idle");
      setDraftNotice("");
      return;
    }

    if (storageSaveTimerRef.current !== null) {
      window.clearTimeout(storageSaveTimerRef.current);
    }
    setDraftStatus("saving");
    setDraftNotice("Saving draft locally…");
    storageSaveTimerRef.current = window.setTimeout(() => {
      storageSaveTimerRef.current = null;
      persistEditDraft();
    }, 300);
    return () => {
      if (storageSaveTimerRef.current !== null) {
        window.clearTimeout(storageSaveTimerRef.current);
        storageSaveTimerRef.current = null;
      }
    };
    // `draftStatus` is intentionally read from the render that scheduled this
    // write. Including it here would restart the debounce after every status
    // update and could mark an expired draft active again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    currentUserId,
    doc?.path,
    editingAssetExpirations,
    editingAssetIds,
    editingContent,
    editingTitle,
    editingDetails,
    originalDetails,
    isDirty,
    name,
    originalContent,
    originalTitle,
    view,
  ]);

  useEffect(() => {
    if (
      view !== "edit" ||
      identityChangingRef.current ||
      !isDirty ||
      draftStatus === "expired" ||
      draftStatus === "incompatible" ||
      (draftStatus === "restored" &&
        draftRevisionRef.current === restoredDraftRevisionRef.current)
    ) {
      latestDraftInputRef.current = null;
      return;
    }
    latestDraftInputRef.current = currentDraftInput();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    currentUserId,
    doc?.path,
    editingAssetExpirations,
    draftStatus,
    editingAssetIds,
    editingContent,
    editingTitle,
    editingDetails,
    originalDetails,
    isDirty,
    name,
    originalContent,
    originalTitle,
    view,
  ]);

  // Persist the latest snapshot synchronously before a fast tab close, Back
  // navigation, or preview dismissal. This effect intentionally has no state
  // dependencies: its cleanup is an actual component-unmount boundary.
  useEffect(
    () => () => {
      const input = latestDraftInputRef.current;
      if (input) saveDocumentEditDraft(input);
    },
    [],
  );

  // Another tab that restored this tab's draft removes it when it saves or
  // discards its copy. While this tab is still editing, put the record back
  // so a reload keeps the unsaved work and its uploads stay referenced. A
  // record this tab wrote after the removal is newer, so it stays.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      const session = draftSessionRef.current;
      if (!session || !event.key || event.newValue !== null || !event.oldValue) return;
      if (
        event.key !==
        documentEditDraftStorageKey(
          session.userId,
          session.vault,
          session.document,
          draftTabIdRef.current || session.tabId,
          session.draftId,
        )
      ) return;
      try {
        if (window.localStorage.getItem(event.key) === null) {
          window.localStorage.setItem(event.key, event.oldValue);
        }
      } catch {
        // The draft then remains only in this tab, as for any failed write.
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  // Warn before page navigation (close tab, browser back) when dirty.
  useEffect(() => {
    if (!hasUnsavedWork) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [hasUnsavedWork]);

  function openExistingDocument(existingPath: string) {
    const nextSearch = new URLSearchParams(searchParams);
    nextSearch.delete("commit");
    nextSearch.delete("view");
    const search = nextSearch.toString();
    navigate(
      {
        pathname: `/vault/${name}/doc/${encodeURIComponent(existingPath)}`,
        search: search ? `?${search}` : "",
      },
      { state: routeLocation.state },
    );
  }

  async function showTitleConflict(conflict: DocumentTitleConflict) {
    let exactContent = false;
    try {
      const existing = await getDocument(name!, conflict.existingPath);
      exactContent =
        typeof existing?.content === "string" &&
        existing.content === editingContent;
    } catch {
      // The structured conflict still gives enough information to recover.
    }
    setServerTitleConflict({ ...conflict, exactContent });
    window.requestAnimationFrame(() => titleConflictRef.current?.focus());
  }

  async function applyDraftToLatest() {
    setRebasing(true);
    try {
      // Read at the moment of the choice: an earlier read could already be stale.
      let missing = false;
      const latest = await getDocument(name!, docId).catch((error: unknown) => {
        missing = error instanceof ApiError && error.status === 404;
        return null;
      });
      if (!latest || !validRevision(latest.current_commit)) {
        setBodyError(missing
          ? "This document is no longer at this location. Your draft is still here; copy it before leaving."
          : "The latest version could not be loaded. Your draft is still here; try again.");
        return;
      }
      // An old path can still resolve after a move. Adopting that document
      // here would reset the editor to it and strand the draft under the old
      // location, so the draft stays put and the user is told.
      if (documentIdentity(name!, latest) !== documentIdentityRef.current) {
        setBodyError("This document was moved while you were editing. Your draft is still here; copy it before leaving.");
        return;
      }
      // Editing and leaving are locked while the read is in flight, so this
      // is the draft the action was chosen for.
      const draft = editingSnapshotRef.current;
      const draftChangesBody = draft.content !== originalContent;
      const draftChangesTitle = documentTitleKey(draft.title) !== documentTitleKey(originalTitle);
      const baseBody = typeof latest.content === "string" ? latest.content : "";
      const baseTitle = typeof latest.title === "string" ? latest.title : "";
      const nextBody = draftChangesBody ? draft.content : baseBody;
      const nextTitle = draftChangesTitle ? draft.title : baseTitle;
      setEditingTitle(nextTitle);
      if (!draftChangesBody) {
        setEditingContent(nextBody);
        setEditorInitialContent(nextBody);
        editorHydrationModeRef.current = "draft";
        setEditorKey((key) => key + 1);
      }
      const baseDetails = documentDetailsFrom(latest);
      const rebasedDetails = documentDetailsFrom({ ...baseDetails, ...changedDocumentDetails(draft.details, originalDetails) });
      setOriginalDetails(baseDetails);
      setEditingDetails(rebasedDetails);
      setOriginalContent(baseBody);
      setOriginalTitle(baseTitle);
      setBaseCommit(latest.current_commit);
      setDocOverride(latest);
      queryClient.setQueryData(
        ["document", name, docId, undefined, currentUser?.user_id, accessRevision],
        latest,
      );
      setSaveConflict(false);
      setBodyError("");
      persistEditDraft({
        baseCommit: latest.current_commit,
        baseTitle,
        baseBody,
        baseDetails,
        details: rebasedDetails,
        title: nextTitle,
        body: nextBody,
        assetIds: draft.assetIds,
        assetExpiresAt: draft.assetExpirations,
      });
    } finally {
      setRebasing(false);
    }
  }

  async function copyDraftText(text: string, message: string) {
    try {
      await navigator.clipboard?.writeText(text);
      setDraftNotice(message);
    } catch {
      setDraftNotice("Clipboard access is unavailable; select the preserved text manually.");
    }
  }

  async function handleSaveDocument(
    titleConflictPolicy: "allow" | "reject" = "reject",
  ) {
    if (!name || !docId || uploadingImage || rebasing) return;
    if (!canEdit) {
      setBodyError("Editing is unavailable with the current vault access. Your draft is preserved.");
      return;
    }
    setTitleTouched(true);
    if (!isGuideDocument && !normalizedEditingTitle) {
      window.requestAnimationFrame(() => editTitleRef.current?.focus());
      return;
    }
    const activeConflict = serverTitleConflict ?? detectedTitleConflict;
    if (!isGuideDocument && titleConflictPolicy === "reject" && activeConflict) {
      await showTitleConflict(activeConflict);
      return;
    }

    const contentToSave = editingContent;
    const assetIdsToClaim = editingAssetIds;
    const payload: DocumentUpdateInput = isGuideDocument ? {} : changedDocumentDetails(editingDetails, originalDetails);
    if (contentChanged) payload.content = contentToSave;
    if (!isGuideDocument && titleChanged) {
      payload.title = normalizedEditingTitle;
      payload.title_conflict_policy = titleConflictPolicy;
    }
    if (Object.keys(payload).length === 0) return;

    const baseCommit = editBaseCommitRef.current;
    if (!validRevision(baseCommit)) {
      setBodyError("This document has no valid revision. Reload it before saving.");
      return;
    }
    payload.expected_commit = baseCommit;

    const saveRevision = draftRevisionRef.current;
    setSavingBody(true);
    setBodyError("");
    try {
      const saved = await updateDocument(name, docId, payload);
      const savedCommit = saved.current_commit ?? saved.commit_hash ?? null;
      if (!validRevision(savedCommit)) {
        throw new Error("The server did not return a document revision after saving.");
      }
      const titleToSave = !isGuideDocument && titleChanged ? normalizedEditingTitle : originalTitle;
      const hasFollowupEdits = draftRevisionRef.current !== saveRevision;
      const followup = editingSnapshotRef.current;
      // Advance the body immediately, but don't fabricate an exact server
      // timestamp from the browser clock. The post-save read fills it in.
      // DocumentView consumes this same query key independently.
      const nextDoc = {
        ...(doc || {}),
        ...(!isGuideDocument ? changedDocumentDetails(editingDetails, originalDetails) : {}),
        content: contentToSave,
        title: titleToSave,
        updated_at: typeof saved.updated_at === "string" ? saved.updated_at : undefined,
        current_commit: savedCommit,
      };
      setBaseCommit(savedCommit);
      setDocOverride(nextDoc);
      queryClient.setQueryData(
        ["document", name, docId, undefined, currentUser?.user_id, accessRevision],
        (cached: Record<string, unknown> | undefined) => ({
          ...(cached || {}),
          ...nextDoc,
        }),
      );
      setOriginalContent(contentToSave);
      setOriginalTitle(titleToSave);
      const savedDetails = documentDetailsFrom(nextDoc);
      setOriginalDetails(savedDetails);
      if (!hasFollowupEdits) setEditingDetails(savedDetails);
      if (nextDoc.status !== doc.status) window.dispatchEvent(new CustomEvent("akb:document-status-changed", { detail: { vault: name, path: nextDoc.path, status: nextDoc.status } }));
      if (!hasFollowupEdits) setEditingTitle(titleToSave);
      setTitleTouched(false);
      setServerTitleConflict(null);
      setSaveConflict(false);
      // This save settles them once, below; a draft that carries later edits
      // must not keep pointing at them.
      const restoredFrom = restoredFromRef.current;
      restoredFromRef.current = undefined;
      if (hasFollowupEdits) {
        // Keep later edits in a new draft whose base is the commit that just
        // succeeded. The accepted snapshot alone is the one being claimed.
        persistEditDraft({
          baseCommit: savedCommit,
          baseTitle: titleToSave,
          baseBody: contentToSave,
          baseDetails: savedDetails,
          details: followup.details,
          title: followup.title,
          body: followup.content,
          assetIds: followup.assetIds,
          assetExpiresAt: followup.assetExpirations,
        });
      } else if (draftSessionRef.current) {
        clearDocumentEditDraft(draftSessionRef.current);
        draftSessionRef.current = null;
        latestDraftInputRef.current = null;
        setDraftStatus("idle");
        setDraftNotice("");
        setEditingAssetExpirations({});
      }
      // Sidebar refresh is best-effort — its failure must not leave the
      // user looking at a "still dirty" editor after a successful save.
      try {
        refetchTree();
      } catch {
        // intentionally swallowed
      }
      // Commit `savedAt` before the view switch so the SAVED badge
      // renders in its own paint; bundling it with `setSearchParams`
      // lets React squash the indicator into the same commit as the
      // tab-strip remount and the user never sees it.
      flushSync(() => {
        flashSaved();
        // Let the editor's unmount cleanup run only after the server has
        // atomically claimed referenced uploads. During the request this stays
        // true so navigation cleanup cannot discard assets being saved.
        setSavingBody(false);
        setClaimedAssetIds(assetIdsToClaim);
      });
      // The save settles the drafts this edit was restored from. Their uploads
      // came in with the restore, so the editor cleanup above kept them.
      clearSupersededDrafts(restoredFrom);
      const p = new URLSearchParams(searchParams);
      if (returnReadModeRef.current === "raw") p.set("view", "raw");
      else p.delete("view");
      // A commit pin equal to HEAD is editable, but this save just created a
      // newer HEAD. Return to the live document instead of leaving the URL on
      // the now-historical revision while showing the new body.
      p.delete("commit");
      restoreEditFocusRef.current = true;
      continueNavigation(() => updateRouteParams(p, { replace: true }));
      void queryClient.invalidateQueries({ queryKey: ["document", name, docId] });
      void queryClient.invalidateQueries({ queryKey: ["document-history", name] });
      if (isGuideDocument) void queryClient.invalidateQueries({ queryKey: ["vault-skill-preview", name] });
    } catch (e: unknown) {
      const conflict = documentTitleConflictFromError(e);
      if (conflict) {
        await showTitleConflict(conflict);
        return;
      }
      if (isRevisionConflict(e)) {
        setSaveConflict(true);
        setDraftNotice("Your local draft is preserved after the conflict.");
        return;
      }
      const status = e instanceof ApiError ? e.status : 0;
      const unavailableImages = unavailableImageIdsFromError(e);
      // 5xx responses can carry stack traces or SQL fragments — never
      // surface those verbatim. 4xx are intentional API errors so the
      // message is OK to show.
      const safe = unavailableImages
        ? unavailableImageMessage(contentToSave, unavailableImages)
        : status >= 500
          ? "The server hit an error while saving. Please retry."
          : e instanceof Error
            ? e.message
            : "Save failed.";
      setBodyError(safe);
      if (unavailableImages) unavailableImageErrorRef.current = safe;
      setDraftNotice(
        unavailableImages
          ? "Your local draft is preserved."
          : "Your local draft is preserved. Retry when the server is available.",
      );
    } finally {
      // Always clear the spinner — a post-await setState throwing must not
      // leave the editor stuck on "Saving…".
      setSavingBody(false);
    }
  }

  const savedTimerRef = useRef<number | null>(null);
  function flashSaved() {
    setSavedAt(Date.now());
    if (savedTimerRef.current !== null) {
      window.clearTimeout(savedTimerRef.current);
    }
    savedTimerRef.current = window.setTimeout(() => {
      setSavedAt(null);
      savedTimerRef.current = null;
    }, 2500);
  }
  useEffect(
    () => () => {
      if (savedTimerRef.current !== null) {
        window.clearTimeout(savedTimerRef.current);
      }
    },
    [],
  );

  function handleCancelBody() {
    setBodyError("");
    setView(returnReadModeRef.current);
  }

  // The uploads this page must not delete: those that came in with a restored
  // draft, and those another stored draft references.
  function protectedDraftAssetIds(excludeDraftId?: string): Set<string> {
    const inherited = inheritedAssetIdsRef.current;
    if (!currentUserId || !name || !doc?.path) return new Set(inherited);
    return new Set([
      ...inherited,
      ...listDocumentEditDrafts(
        currentUserId,
        name,
        documentIdentity(name, doc),
      )
        .filter(
          (draft) =>
            draft.draftId !== excludeDraftId &&
            Date.parse(draft.expiresAt) > Date.now(),
        )
        .flatMap((draft) => draft.assetIds),
    ]);
  }

  // Removes the other tabs' drafts this one was restored from, unless their
  // own tab has written them again since and is therefore still editing.
  function clearSupersededDrafts(sources: StoredDocumentEditDraft["supersedes"]) {
    if (!sources?.length || !currentUserId || !name || !doc?.path) return;
    const stored = listDocumentEditDrafts(currentUserId, name, documentIdentity(name, doc));
    for (const source of sources) {
      const record = stored.find(
        (draft) => draft.tabId === source.tabId && draft.draftId === source.draftId,
      );
      if (!record || record.updatedAt !== source.updatedAt) continue;
      clearDocumentEditDraft(record);
    }
  }

  async function discardEditDraft() {
    if (storageSaveTimerRef.current !== null) window.clearTimeout(storageSaveTimerRef.current);
    storageSaveTimerRef.current = null;
    const draft = draftSessionRef.current;
    const protectedAssets = protectedDraftAssetIds(draft?.draftId);
    latestDraftInputRef.current = null;
    skipNextDraftSaveRef.current = false;
    const assets = new Set<string>([
      ...(draft?.assetIds || []),
      ...editingAssetIds,
      ...unclaimedAssetIds,
    ]);
    if (draft) clearDocumentEditDraft(draft);
    if (draftRecovery?.status === "expired") {
      clearDocumentEditDraft(draftRecovery.draft);
    }
    await Promise.allSettled(
      [...assets]
        .filter((assetId) => !protectedAssets.has(assetId))
        .map((assetId) => discardAsset(name!, assetId)),
    );
    // The discard settles the drafts this edit was restored from. Their
    // uploads came in with the restore, so the deletes above skipped them.
    clearSupersededDrafts(restoredFromRef.current);
    restoredFromRef.current = undefined;
    draftSessionRef.current = null;
    setEditingAssetExpirations({});
    setDraftRecovery(null);
    setDraftStatus("idle");
    setDraftNotice("");
    setSaveConflict(false);
  }

  // Same-account access verification can temporarily remove authorized query
  // data while preserving editor state. Its navigation confirmation must stay
  // available even when the resource itself shows loading or an access error.
  const navigationDialog = (
    <ConfirmDialog
      open={pendingNavigation !== null}
      onOpenChange={(open) => !open && setPendingNavigation(null)}
      title="Leave this document?"
      description={savingBody
        ? "Your document is still saving. Wait for the save to finish before leaving."
        : rebasing
          ? "The latest version is still loading. Wait for it to finish before leaving."
        : uploadingImage
          ? "An image is still uploading. Wait for the upload to finish before leaving."
          : hasUnsavedWork
            ? draftStatus === "error" || draftStatus === "unavailable"
              ? "Your changes have not been saved to the Vault, and this browser could not save a local draft. If you leave, these changes may be lost."
              : "Your changes have not been saved to the Vault. A local draft may be available in this browser, but recovery depends on browser storage and draft or attachment expiry."
            : "There are no unsaved document changes. You can now leave this page."}
      confirmLabel="Leave document"
      confirmDisabled={savingBody || rebasing || uploadingImage}
      cancelLabel="Keep editing"
      variant="destructive"
      returnFocusRef={doc && view === "edit" && !savingBody && !rebasing ? editTitleRef : navigationFocusRef}
      onConfirm={() => {
        if (savingBody || rebasing || uploadingImage) {
          throw new Error(savingBody
            ? "Wait for the document save to finish before leaving."
            : rebasing
              ? "Wait for the latest version to load before leaving."
              : "Wait for the image upload to finish before leaving.");
        }
        const destination = pendingNavigation;
        setPendingNavigation(null);
        // The existing unmount handler attempts draft persistence. Leaving is
        // not a discard: do not clear local drafts or delete uploaded assets.
        // Only changes are stored: an upload whose image was removed leaves
        // nothing to restore, and the editor's unmount deletes it.
        if (isDirty) persistEditDraft();
        if (destination) {
          // Direct close also uses Back. Once explicitly confirmed, let that
          // traversal pass; a guarded POP already owns its single-use replay.
          if (!("history" in destination && destination.history)) flushSync(() => setLeavingEditor(true));
          if ("proceed" in destination) {
            // Indexed history owns its replay. Router callbacks (such as
            // preview promotion) must bypass this editor's confirmed guard.
            if (destination.history) destination.proceed();
            else continueNavigation(destination.proceed);
          } else continueNavigation(() => navigate(destination.href, destination.options));
        }
      }}
    />
  );

  if (accessChecking) return <><DocumentPageLoading presentation={presentation} />{navigationDialog}</>;

  // Guide editing is owner-only, including references resolved by UUID. Its
  // shared editor saves body text and the revision pin, never managed metadata.
  if (isGuideDocument && view === "edit" && !vaultInfoQuery.isPending && !canEdit) {
    const params = new URLSearchParams(searchParams);
    params.delete("view");
    const search = params.toString();
    return <Navigate to={`${vaultGuideHref(name!)}${search ? `?${search}` : ""}`} state={routeLocation.state} replace />;
  }

  if (docQuery.isError && !doc) {
    const unavailableToolbar = <ResourceCommandRow appearance="reader" className="document-unified-toolbar" meta={
      <span className="flex items-center gap-2"><FileText className="h-4 w-4" aria-hidden />Document</span>
    } />;
    return (
      <section aria-label="Document workspace" data-presentation={presentation} className="flex h-full min-h-0 flex-col overflow-hidden bg-surface">
        <div className={presentation === "preview" ? "shrink-0 pr-12 sm:pr-14" : undefined}>
          {readingChrome?.toolbarHost ? createPortal(unavailableToolbar, readingChrome.toolbarHost) : unavailableToolbar}
        </div>
        <div ref={navigationFocusRef} tabIndex={-1} className="document-reading-inset rail-scroll min-h-0 flex-1 overflow-y-auto focus:outline-none">
          <DocumentUnavailableState error={docQuery.error} retrying={docQuery.isFetching} onRetry={() => void docQuery.refetch()}
            headingLevel={presentation === "preview" ? 2 : 1}
            recovery={presentation === "preview" && onClosePreview
              ? <Button variant={documentAccessDenied ? "default" : "outline"} onClick={onClosePreview}>Close preview</Button>
              : <Button asChild variant={documentAccessDenied ? "default" : "outline"}><Link to="/vault">Browse Vaults</Link></Button>} />
        </div>
        {navigationDialog}
      </section>
    );
  }

  if (!doc) {
    return <><DocumentPageLoading presentation={presentation} />{navigationDialog}</>;
  }

  async function handleUnpublish() {
    if (publishDisabledReason) throw new Error(publishDisabledReason);
    await unpublishDoc(name!, docId);
    setDocOverride({ ...doc, is_public: false, public_slug: null });
  }

  const commitShort = (commitHash || headCommit)?.slice(0, 7);
  const inEditMode = view === "edit";
  const fileName = doc.path?.split("/").pop() || doc.title || "Document";
  const collectionPath = doc.path?.includes("/")
    ? doc.path.slice(0, doc.path.lastIndexOf("/"))
    : "Vault root";
  const authorName = documentAuthorName(doc);
  const canWrite =
    vaultRole === "writer" || vaultRole === "admin" || vaultRole === "owner";
  const moveDisabledReason = documentMoveDisabledReason({
    path: doc.path,
    vaultRole,
    vaultKind,
    vaultReadOnly,
    isHistorical: isHistorical || isDiffMode,
  });
  const canDelete =
    canWrite &&
    !vaultReadOnly &&
    !isHistorical &&
    !isDiffMode &&
    doc.path !== VAULT_SKILL_PATH;
  const archiveDisabledReason = documentArchiveDisabledReason({
    role: vaultRole, readOnly: vaultReadOnly,
    historical: isHistorical || isDiffMode,
    guide: doc.path === VAULT_SKILL_PATH,
  });
  const pendingArchiveCheck = archivePending && archivePending.vault === name && archivePending.ref === docId ? archivePending : null;

  const openVersion = (hash?: string, options: { replace?: boolean } = {}) => {
    const params = new URLSearchParams(searchParams);
    params.delete("view");
    if (hash) params.set("commit", hash);
    else params.delete("commit");
    updateRouteParams(params, { replace: options.replace ?? false });
  };

  const openDiff = (hash: string, trigger: HTMLButtonElement) => {
    diffOriginHashRef.current = hash;
    trigger.blur();
    setContextFocusRequest(0);
    setHistoryReturnFocus(null);
    setDetailsOpen(false);
    const params = new URLSearchParams(searchParams);
    params.set("commit", hash);
    params.set("view", "diff");
    updateRouteParams(params, { replace: false });
  };

  const publication = !inEditMode && (
    <DocumentPublicationControl key={resourceScope} vault={name!} docId={docId}
        triggerRef={publicationTriggerRef} menuAnchorRef={actionsTriggerRef}
        publicSlug={!isHistorical && !isDiffMode && doc.is_public ? doc.public_slug : undefined}
        disabledReason={publishDisabledReason}
        onPublished={(slug) => setDocOverride({ ...doc, is_public: true, public_slug: slug })}
        onUnpublish={handleUnpublish} />
  );

  const detailsAction = <Button type="button" variant="ghost" size="sm" className="document-info-trigger" aria-label="Details" aria-haspopup="dialog" aria-expanded={detailsOpen && detailsTab !== "relations"} aria-controls={`${viewId}-details`} onClick={event => {
    detailsTriggerRef.current = event.currentTarget; setHistoryReturnFocus(null); setDetailsTab("info"); setDetailsOpen(true); setContextFocusRequest(value => value + 1);
  }}><Info size={14} aria-hidden /><span>Details</span></Button>;
  const metadata = <DocumentByline author={authorName}
    updatedAt={isHistorical || isDiffMode ? selectedHistoryEntry?.date : lastEditedAt}
    timestampLabel={isHistorical || isDiffMode ? "Version saved" : "Last edited"}
    status={doc.status} historical={isHistorical || isDiffMode} saved={Boolean(savedAt)} compact={!readingChrome} action={detailsAction} />;
  const commandToolbar = (
        <div role="group" aria-label={inEditMode ? "Document editing tools" : "Document reading tools"}
          data-slot="document-reading-toolbar" className="shrink-0 bg-surface">
        <ResourceCommandRow
          appearance="reader"
          className={cn("document-unified-toolbar", inEditMode && "document-edit-toolbar", isDiffMode && "document-diff-toolbar")}
          meta={inEditMode ? (
            <span role="status" aria-live="polite" className="text-xs text-foreground-muted">
              {accessChecking || vaultInfoQuery.isPending ? "Checking access…" : !canEdit ? "Read-only · Draft preserved" : uploadingImage ? "Uploading image…" : isDirty ? "Unsaved changes" : draftStatus === "saving" ? "Saving draft locally…" : draftStatus === "saved" ? "Draft saved locally" : "No changes"}
            </span>
          ) : isDiffMode ? (
            <div className="flex min-w-0 flex-wrap items-center gap-x-1">
              <Button type="button" variant="ghost" size="sm" data-reader-control aria-label="Back to version"
                onClick={() => openVersion(commitHash, { replace: true })}><ArrowLeft className="h-3.5 w-3.5" aria-hidden />Version</Button>
              <Button type="button" variant="ghost" size="sm" data-reader-control aria-label="Back to latest"
                onClick={() => openVersion(undefined, { replace: true })}>Latest</Button>
            </div>
          ) : !readingChrome ? metadata : undefined}
        >
          {inEditMode ? <>
            <Button ref={cancelEditButtonRef} type="button" variant="outline" size="sm" data-reader-control onClick={handleCancelBody} disabled={savingBody || rebasing}>Cancel</Button>
            <Button type="button" variant="accent" size="sm" aria-label="Save changes" loading={savingBody}
              data-reader-control onClick={() => void handleSaveDocument("reject")} disabled={!canEdit || uploadingImage || !isDirty || rebasing}>
              {savingBody ? "Saving…" : "Save changes"}
            </Button>
          </> : <>
            {!isDiffMode && <div role="group" aria-label="Reading controls" className="document-reader-controls">
              <DocumentReadModes view={view === "raw" ? "raw" : "rendered"} onChange={setView} idPrefix={viewId} contentId="document-reading-canvas" labelled={Boolean(readingChrome)} />
            </div>}
            {!isDiffMode && <DocumentReaderToolsActions anchorRef={actionsTriggerRef} settingsInMenu />}
            {isDiffMode && detailsAction}
            {readingChrome?.sideControl}
            <DocumentCopyButton key={resourceScope} content={doc.content || ""} actionRef={copyActionRef} returnFocusRef={actionsTriggerRef} onCopied={label => setCopyNotice({ label })} hidden={isDiffMode} />
            {canEdit && <DocumentIconButton ref={editButtonRef} label={isGuideDocument ? "Edit guide" : "Edit"} className="document-reader-edit text-link" onClick={() => requestEdit()}>
              <Pencil className="h-4 w-4" aria-hidden />
            </DocumentIconButton>}
            <ResourceActionsMenu
              triggerRef={actionsTriggerRef}
              onCloseAutoFocus={event => {
                const action = menuHandoff.current;
                if (!action) return;
                event.preventDefault();
                menuHandoff.current = null;
                requestAnimationFrame(() => {
                  if (action === "publication") publicationTriggerRef.current?.click();
                  else if (action === "reading") { actionsTriggerRef.current?.focus({ preventScroll: true }); readerTools?.setSettingsOpen(true); }
                  else {
                    actionsTriggerRef.current?.focus({ preventScroll: true });
                    (action === "copy" ? copyActionRef : linkCopyActionRef).current?.copy();
                  }
                });
              }}
              resourceName={doc.title || fileName}
              onRename={canEdit && !isGuideDocument ? () => setRenameOpen(true) : undefined}
              archiveAction={doc.status === "archived" ? "restore" : "archive"}
              archiveDisabledReason={archiveDisabledReason}
              onArchiveAction={() => setArchiveOpen(true)}
              moveLabel="Move document"
              onMove={moveDisabledReason ? undefined : () => setMoveOpen(true)}
              moveDisabledReason={moveDisabledReason || undefined}
              deleteLabel={canDelete ? "Delete document" : undefined}
              onDelete={canDelete ? () => setDeleteOpen(true) : undefined}
              readerControl
            >
              {readerTools && !isDiffMode && <>
                <DropdownMenu.Item className="document-reader-menu-item" onSelect={() => { menuHandoff.current = "reading"; }}><SlidersHorizontal className="h-4 w-4" aria-hidden />Reading settings</DropdownMenu.Item>
                <DropdownMenu.Separator className="my-1 h-px bg-border" />
              </>}
              <DropdownMenu.Item className="document-reader-menu-item" onSelect={() => { menuHandoff.current = "link"; }}><Link2 className="h-4 w-4" aria-hidden />Copy document link</DropdownMenu.Item>
              <DropdownMenu.Item className="document-reader-menu-item" onSelect={() => { menuHandoff.current = "copy"; }}><Copy className="h-4 w-4" aria-hidden />Copy markdown</DropdownMenu.Item>
              <DropdownMenu.Separator className="my-1 h-px bg-border" />
              <DropdownMenu.Item className="document-reader-menu-item" aria-label={doc.is_public && !isHistorical && !isDiffMode ? "Publication" : "Publish"}
                aria-describedby={(!doc.is_public || isHistorical || isDiffMode) && publishDisabledReason ? `${viewId}-publish-disabled` : undefined}
                aria-disabled={(!doc.is_public || isHistorical || isDiffMode) && !!publishDisabledReason || undefined}
                onSelect={event => {
                  if ((!doc.is_public || isHistorical || isDiffMode) && publishDisabledReason) { event.preventDefault(); return; }
                  menuHandoff.current = "publication";
                }}>
                <Globe2 className="h-4 w-4 shrink-0" aria-hidden /><span>{doc.is_public && !isHistorical && !isDiffMode ? "Publication" : "Publish"}
                  {(!doc.is_public || isHistorical || isDiffMode) && publishDisabledReason && <span id={`${viewId}-publish-disabled`} className="mt-0.5 block max-w-64 text-xs leading-snug text-foreground-muted">{publishDisabledReason}</span>}
                </span>
              </DropdownMenu.Item>
              {!isHistorical && !isDiffMode && <DocumentWatch key={docUri(name!, doc.path)} uri={docUri(name!, doc.path)} presentation="menu" />}
              {!isHistorical && !isDiffMode && <WorkspacePin item={{ kind: "document", vault: name!, path: doc.path, title: doc.title || doc.path }} presentation="menu" />}
            </ResourceActionsMenu>
          </>}
        </ResourceCommandRow>
        </div>
  );

  return (
    <>
      <section
        aria-label="Document workspace"
        aria-busy={docQuery.isFetching}
        className="@container/reader relative flex h-full min-h-0 flex-col overflow-hidden bg-surface"
        data-presentation={presentation}
      >
        {docQuery.isFetching && <InlineLoadingState label="Updating document" className="shrink-0 px-4 py-2" />}
        {docQuery.isError && <Alert variant="destructive" className="shrink-0 mx-4 my-2">Document could not be updated. Previous content shown. <Button size="sm" variant="outline" loading={docQuery.isFetching} onClick={() => void docQuery.refetch()}>Retry document</Button></Alert>}
        {(inEditMode || isDiffMode) && <h1 className="sr-only">{doc.title || "Untitled document"}</h1>}
        {presentation === "preview" && (
          <div className="flex min-h-14 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-border bg-surface py-1 pl-4 pr-12 sm:pr-14">
            {resolvedLocation ? <ResourceBreadcrumb className="flex-1" location={resolvedLocation} /> : <span className="flex-1 text-sm text-foreground-muted">Document</span>}
            <Button type="button" variant="ghost" size="sm" className="h-11 shrink-0 gap-2 text-link sm:h-9"
              onClick={() => openFullPage(view)} aria-label="Open document in vault">
              <span>Open in vault</span><Maximize2 className="h-4 w-4" aria-hidden />
            </Button>
          </div>
        )}
        <div data-slot="document-viewer-frame" className="flex min-h-0 flex-1 flex-col overflow-hidden bg-surface">
        {readingChrome?.toolbarHost ? createPortal(commandToolbar, readingChrome.toolbarHost) : commandToolbar}
        {publication}
        <DocumentCopyButton key={`link-${resourceScope}`} content={docUri(name!, doc.path)} kind="link" actionRef={linkCopyActionRef} returnFocusRef={actionsTriggerRef} onCopied={label => setCopyNotice({ label })} hidden />

        {archiveNotice && <Alert variant="success" className="shrink-0">{archiveNotice}<Button variant="ghost" size="sm" onClick={() => setArchiveNotice("")}>Dismiss</Button></Alert>}
        {doc.status === "archived" && !isHistorical && !isDiffMode && view !== "edit" && (
          <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border bg-surface-2 px-4 py-2 text-xs text-foreground-muted">
            <span>Archived · Hidden from current documents. Existing links and access remain unchanged.</span>
            <Button variant="outline" size="sm" disabled={!!archiveDisabledReason} title={archiveDisabledReason} onClick={() => setArchiveOpen(true)}>Restore document</Button>
            {archiveDisabledReason && <span>{archiveDisabledReason}</span>}
          </div>
        )}

        {!isDiffMode && isHistorical && (
          <div
            role="status"
            aria-live="polite"
            className="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-warning/30 bg-warning-soft px-4 py-2 text-sm text-warning-soft-foreground sm:px-6"
          >
            <div className="flex min-w-0 items-center gap-2">
              <History className="h-4 w-4 shrink-0" aria-hidden />
              <span>
                Viewing commit <code className="font-mono font-medium">{commitHash.slice(0, 7)}</code>. Editing is disabled for historical versions.
              </span>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => openVersion()}
            >
              Back to latest
            </Button>
          </div>
        )}

        {docQuery.isRefetchError && (
          <div className="shrink-0 border-b border-border bg-surface px-4 py-3 sm:px-6">
            <Alert variant="warning" title="Couldn’t refresh the document">
              {isDirty
                ? "Your local draft is still open. The latest server version will be loaded before any conflict resolution."
                : "The current document remains visible. Try again when the server is available."}
            </Alert>
          </div>
        )}

        {!readingChrome && !inEditMode && !isDiffMode && <DocumentFindBar />}
        <div className="document-reading-layout relative flex min-h-0 flex-1 overflow-hidden">
          {!inEditMode && !isDiffMode && <DocumentContents identity={resourceScope} locked={detailsOpen} referencesRequest={readingChrome?.referencesRequest}
            references={readingChrome?.references ?? <DocumentReferences key={resourceScope} vault={name!} title={doc.title || ""}
              mode={referenceMode} onModeChange={setReferenceMode}
              relations={relations.filter(row => relationIsInVault(row, name!))} loading={relationsQuery.isPending} error={relationsError} historical={isHistorical}
              onRetry={reloadRelations} onOpen={target => navigate(target.href, { state: routeLocation.state })}
              onManage={opener => { detailsTriggerRef.current = opener; setHistoryReturnFocus(null); setDetailsTab("relations"); setDetailsOpen(true); }} />}>
            {view === "raw" ? <div className="space-y-3"><p className="text-xs leading-relaxed text-foreground-muted">Switch to Preview to navigate the document’s headings.</p><Button variant="outline" size="sm" onClick={() => setView("rendered")}>Show rendered document</Button></div> :
              <DocumentOutline markdown={doc.content || ""} articleEl={articleEl} documentHref={readingDocumentHref(name!, doc.path || docId, commitHash ? `?commit=${encodeURIComponent(commitHash)}` : "")} />}
          </DocumentContents>}
          {/* The app shell's <main id="main"> is the page's only main landmark;
              this scrolling canvas stays a focusable region inside it. */}
          <div
            ref={navigationFocusRef}
            id="document-reading-canvas"
            tabIndex={-1}
            className={cn(
              "h-full min-w-0 flex-1 bg-surface rail-scroll rail-scroll-auto",
              isDiffMode || inEditMode ? "overflow-hidden" : "overflow-y-auto",
            )}
          >
            <article
              ref={setArticleEl}
              aria-label={doc.title || "Untitled document"}
              className={cn(
                "w-full",
                inEditMode
                  ? "flex h-full min-h-0 flex-col"
                  : isDiffMode
                    ? "flex h-full min-h-0 flex-col"
                    : "min-h-full",
              )}
            >

              {inEditMode ? (
                <DocumentAuthoringLayout
                  detailsId="document-edit-details"
                  detailsHeadingId="document-edit-details-heading"
                  writingProps={isGuideDocument ? { className: "mx-auto w-full max-w-5xl" } : undefined}
                  details={!isGuideDocument && <div className="space-y-5 p-4 sm:p-5">
                    <h2 id="document-edit-details-heading" className="text-sm font-semibold">Document details</h2>
                    <div className="space-y-1.5 text-sm">
                      <p className="text-xs font-medium text-foreground-muted">Collection</p>
                      <p className="break-words">{documentCollection(doc.path) || "Vault root"}</p>
                      <p className="text-xs leading-relaxed text-foreground-muted">Use Move in the document menu to change its location.</p>
                    </div>
                    <DocumentDetailsFields
                      idPrefix="document-edit"
                      value={editingDetails}
                      onChange={(next) => { setEditingDetails(next); draftRevisionRef.current += 1; }}
                      disabled={savingBody || rebasing || !canEdit}
                      showStatus
                      firstFieldRef={(node) => {
                        summaryFieldRef.current = node;
                        if (node && focusDetailsRef.current) {
                          focusDetailsRef.current = false;
                          window.requestAnimationFrame(() => node.focus());
                        }
                      }}
                    />
                  </div>}
                >
                  <div>
                    <div className="border-b border-border">
                      <div className="space-y-1.5 px-4 py-4 sm:px-6">
                        {isGuideDocument ? <h2 ref={mountEditTitle} tabIndex={-1} className="font-display text-xl font-semibold outline-none">{doc.title || "Vault guide"}</h2> : <>
                        <Button type="button" variant="ghost" size="sm" className="float-right @[52rem]/authoring:hidden" onClick={() => summaryFieldRef.current?.focus()}>Document details</Button>
                        <Label htmlFor="document-edit-title" className="text-xs text-foreground-muted">Document title</Label>
                        <Input
                          ref={mountEditTitle}
                          id="document-edit-title"
                          value={editingTitle}
                          onChange={(event) => {
                            setEditingTitle(event.currentTarget.value);
                            draftRevisionRef.current += 1;
                            setServerTitleConflict(null);
                            setBodyError("");
                          }}
                          onBlur={() => setTitleTouched(true)}
                          disabled={savingBody || rebasing}
                          aria-invalid={Boolean(titleError || titleConflict) || undefined}
                          aria-describedby={titleDescriptionIds || undefined}
                          className="h-11 rounded-[var(--radius-sm)] border-0 bg-transparent px-0 font-display text-xl font-semibold shadow-none sm:text-2xl"
                        />
                        {titleError && (
                          <p
                            id="document-edit-title-error"
                            role="alert"
                            className="text-xs font-medium text-destructive"
                          >
                            {titleError}
                          </p>
                        )}
                        {titleConflict && (
                          <div
                            id="document-edit-title-conflict"
                            ref={titleConflictRef}
                            tabIndex={-1}
                            className="pt-1 focus:outline-none"
                          >
                            <DocumentTitleConflictNotice
                              conflict={titleConflict}
                              onOpenExisting={() =>
                                setPendingExistingPath(titleConflict.existingPath)
                              }
                              onChooseAlternative={() => editTitleRef.current?.focus()}
                              chooseAlternativeLabel="Choose another title"
                              onKeepBoth={() => void handleSaveDocument("allow")}
                              keepBothLabel="Save duplicate title"
                              keepingBoth={savingBody}
                            />
                          </div>
                        )}
                        </>}
                      </div>
                    </div>
                    <Suspense fallback={<MarkdownEditorFallback />}>
                      <MarkdownEditor
                        key={editorKey}
                        value={editorInitialContent}
                        onChange={(markdown, assetIds) => {
                          const nextAssetIds = assetIds || [];
                          draftRevisionRef.current += 1;
                          setBodyError((current) =>
                            current === unavailableImageErrorRef.current ? "" : current,
                          );
                          editingSnapshotRef.current = {
                            title: editingTitle,
                            content: markdown,
                            details: editingDetails,
                            assetIds: nextAssetIds,
                            assetExpirations: editingAssetExpirations,
                          };
                          setEditingAssetIds(nextAssetIds);
                          setServerTitleConflict((current) =>
                            current ? { ...current, exactContent: false } : null,
                          );
                          if (hydratedKey.current !== editorKey) {
                            hydratedKey.current = editorKey;
                            if (editorHydrationModeRef.current === "server") {
                              setOriginalContent(markdown);
                            }
                            setEditingContent(markdown);
                            return;
                          }
                          setEditingContent(markdown);
                        }}
                        onAssetExpirationsChange={(expirations) => {
                          setEditingAssetExpirations(expirations);
                        }}
                        onUnclaimedAssetIdsChange={setUnclaimedAssetIds}
                        isUploadKeptElsewhere={(assetId) =>
                          identityChangingRef.current ||
                          protectedDraftAssetIds(draftSessionRef.current?.draftId).has(assetId)}
                        ariaLabel={isGuideDocument ? "Vault guide body" : "Document body (markdown)"}
                        readOnly={savingBody || rebasing || !canEdit}
                        vault={name!}
                        document={doc?.path}
                        commit={editBaseCommit ?? undefined}
                        appearance="workspace"
                        className="!max-w-none !px-4 !text-base sm:!px-6"
                        sourceClassName="block !max-w-none !px-4 sm:!px-6"
                        onUploadingChange={(uploading) => {
                          setUploadingImage(uploading);
                          if (uploading) setClaimedAssetIds(null);
                        }}
                        onSlashOpenChange={handleEditorMenuChange}
                        preserveUploadsOnUnmount={
                          pendingNavigation !== null ||
                          savingBody ||
                          draftStatus === "saving" ||
                          draftStatus === "saved" ||
                          draftStatus === "restored" ||
                          draftStatus === "expired"
                        }
                        claimedAssetIds={claimedAssetIds}
                        initialUnclaimedAssetIds={editingAssetIds}
                        initialUnclaimedAssetExpirations={editingAssetExpirations}
                      />
                    </Suspense>
                    {draftNotice && (draftStatus === "restored" || draftStatus === "saved" || draftStatus === "error" || draftStatus === "unavailable") && (
                      <p className="border-t border-border px-4 py-3 text-xs leading-relaxed text-foreground-muted sm:px-6" role="status" aria-live="polite">
                        {draftNotice}
                      </p>
                    )}
                    {draftRecovery?.status === "expired" && (
                      <Alert variant="warning" title="This draft has expired" className="mt-4">
                        <p>{draftRecovery.draft.body ? "The preserved text can still be copied, but attached images are not guaranteed to be recoverable." : "The draft record is expired."}</p>
                        <div className="mt-2 flex flex-wrap gap-2">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="shrink-0 focus-ring-instant"
                            onClick={() => void copyDraftText(draftRecovery.draft.body, "Expired draft Markdown copied")}
                          >
                            Copy expired Markdown
                          </Button>
                        </div>
                      </Alert>
                    )}
                    {draftRecovery?.status === "incompatible" && (
                      <Alert variant="warning" title="Draft editor profile is not supported here" className="mt-4">
                        <p>The original draft was kept without conversion or deletion. Copy its text before choosing a new draft.</p>
                        <div className="mt-2 flex flex-wrap gap-2">
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="shrink-0 focus-ring-instant"
                            onClick={() => void copyDraftText(draftRecovery.draft.copyBody, "Incompatible draft Markdown copied")}
                          >
                            Copy preserved Markdown
                          </Button>
                        </div>
                      </Alert>
                    )}
                    {saveConflict && (
                      <DocumentConflictNotice
                        latestHref={readingDocumentHref(name!, docId)}
                        replacesBody={contentChanged}
                        rebasing={rebasing}
                        disabled={savingBody || uploadingImage}
                        onRebase={() => void applyDraftToLatest()}
                      />
                    )}
                    {bodyError && <Alert variant="destructive" className="mt-4">{bodyError}</Alert>}
                  </div>
                </DocumentAuthoringLayout>
              ) : isDiffMode && commitHash ? (
                <Suspense fallback={<DocumentDiffModuleLoading />}>
                  <DocumentDiffView
                    vault={name!}
                    docId={doc.path || docId}
                    revision={commitHash}
                    baseRevision={baseHistoryEntry?.hash}
                    targetEntry={selectedHistoryEntry}
                    onBackToVersion={() => openVersion(commitHash, { replace: true })}
                    onBackToLatest={() => openVersion(undefined, { replace: true })}
                    onOpenBase={baseHistoryEntry ? () => openVersion(baseHistoryEntry.hash, { replace: true }) : undefined}
                  />
                </Suspense>
              ) : (
                <DocumentView
                  vault={name!}
                  docId={docId}
                  version={commitHash}
                  view={view === "raw" ? "raw" : "rendered"}
                  onViewChange={(next) => setView(next)}
                  appearance="file"
                  bodyOnly
                  searchable
                  idPrefix={viewId}
                  titleLevel={1}
                  leadingMetadata={readingChrome ? metadata : undefined}
                />
              )}
            </article>
          </div>

          {!inEditMode && (
            <DocumentContextPanel id={`${viewId}-details`} open={detailsOpen}
              onOpenChange={open => { setDetailsOpen(open); if (!open) setHistoryReturnFocus(null); }}
              view={detailsTab} onViewChange={next => { setDetailsTab(next); setHistoryReturnFocus(null); }}
              triggerRef={detailsTab === "relations" && readingChrome?.connectionManagerOpener ? readingChrome.connectionManagerOpener : detailsTriggerRef} focusRequest={contextFocusRequest}
              focusTargetRef={historyReturnFocus ? historyReturnFocusRef : undefined} onFocusTarget={finishHistoryReturnFocus}
              info={<>
              <section aria-labelledby="document-properties-heading">
                <h3 id="document-properties-heading" className="sr-only">Document properties</h3>
                  {canEdit && !isGuideDocument && (
                    <Button type="button" variant="ghost" size="sm" className="mb-3" onClick={() => requestEdit(true)}>
                      <Pencil className="h-3.5 w-3.5" aria-hidden />
                      Edit properties
                    </Button>
                  )}
                <dl className="space-y-2.5 text-xs">
                  <PropertyRow label="Title">
                    <span className="block break-words text-foreground">{doc.title}</span>
                  </PropertyRow>
                  <PropertyRow label="Collection">
                    <span className="break-words text-foreground [overflow-wrap:anywhere]">{collectionPath}</span>
                  </PropertyRow>
                  {authorName && <PropertyRow label="Author">
                    <span className="min-w-0 break-words text-foreground [overflow-wrap:anywhere]">{authorName}</span>
                  </PropertyRow>}
                  <PropertyRow label="Created"><DocumentTimestamp value={doc.created_at} /></PropertyRow>
                  <PropertyRow label={isHistorical || isDiffMode ? "Latest edit" : "Last edited"}>
                    <DocumentTimestamp value={lastEditedAt} />
                  </PropertyRow>
                  {(isHistorical || isDiffMode) && <PropertyRow label="Version saved">
                    <DocumentTimestamp value={selectedHistoryEntry?.date} />
                  </PropertyRow>}
                  <PropertyRow label="Type">
                    <span className="text-foreground">{doc.type || "document"}</span>
                  </PropertyRow>
                  <PropertyRow label="Status">
                    <Badge variant={doc.status === "archived" ? "archived" : doc.status === "draft" ? "draft" : "active"}>
                      {doc.status || "active"}
                    </Badge>
                  </PropertyRow>
                  {doc.domain && (
                    <PropertyRow label="Domain">
                      <span className="text-foreground">{doc.domain}</span>
                    </PropertyRow>
                  )}
                  {doc.tags?.length > 0 && (
                    <PropertyRow label="Tags">
                      <span className="flex min-w-0 flex-wrap justify-end gap-1">
                        {doc.tags.map((tag: string) => (
                          <Badge key={tag} variant="outline">{tag}</Badge>
                        ))}
                      </span>
                    </PropertyRow>
                  )}
                  <PropertyRow label="Size"><DocumentStatistics content={doc.content || ""} labelled={false} /></PropertyRow>
                  <PropertyRow label="Commit">
                    <code className="font-mono text-foreground">{commitShort || "—"}</code>
                  </PropertyRow>
                </dl>

              </section>

                </>}
              relations={<>
                  <RelationsPanel
                    vault={name!}
                    sourceUri={doc.path ? docUri(name!, doc.path) : ""}
                    relations={relations}
                    relationsError={relationsError}
                    initialLoading={relationsQuery.isPending}
                    refreshing={relationsQuery.isFetching}
                    hasSnapshot={Boolean(relationsQuery.data) && !relationsDenied}
                    canWrite={canEdit && !isGuideDocument}
                    graphHref={`/vault/${name}/graph${doc.path ? `?entry=${encodeURIComponent(doc.path)}` : ""}`}
                    onReload={reloadRelations}
                  />
                </>}
              history={<div aria-busy={historyQuery.isFetching}>
                  {historyQuery.isFetching && historyQuery.data && <InlineLoadingState label="Updating version history" />}
                  {historyQuery.isError && <Alert variant="destructive" title="Couldn't load version history">
                    <Button type="button" variant="outline" size="sm" loading={historyQuery.isFetching} onClick={() => void historyQuery.refetch()}>Try again</Button>
                  </Alert>}
                  {historyQuery.isPending ? (
                    <LoadingState label="Loading version history" className="space-y-2">
                      <Skeleton className="h-16 w-full rounded-[var(--radius-md)]" />
                      <Skeleton className="h-16 w-full rounded-[var(--radius-md)]" />
                      <Skeleton className="h-16 w-full rounded-[var(--radius-md)]" />
                    </LoadingState>
                  ) : !historyQuery.data || historyDenied ? null : (
                    <div className="space-y-3">
                      {historyQuery.data?.source === "activity" && (
                        <Alert variant="info" title="Limited history from an older server">
                          Version browsing remains available. Exact document lineage and change comparison require a newer backend.
                        </Alert>
                      )}
                      <HistoryList
                        entries={provenance}
                        selectedHash={commitHash}
                        diffHash={isDiffMode ? commitHash : undefined}
                        onSelect={(hash) => openVersion(hash)}
                        onCompare={openDiff}
                        compareFocusHash={historyReturnFocus ?? undefined}
                        compareFocusRef={historyReturnFocusRef}
                      />
                    </div>
                  )}
                </div>}
            />
          )}
        </div>
        </div>
        <div role="status" aria-live="polite" className="pointer-events-none absolute inset-x-4 bottom-4 z-[var(--z-toast)] flex justify-end">
          {copyNotice && <span className="inline-flex items-center gap-2 rounded-[var(--radius-md)] border border-border bg-surface px-3 py-2 text-sm text-foreground shadow-sm"><CheckCircle2 className="h-4 w-4 text-success" aria-hidden />{copyNotice.label}</span>}
        </div>
      </section>

      {renameOpen && canEdit && !accessChecking && <DocumentRenameDialog
        key={resourceScope} vault={name!} path={doc.path || docId}
        returnFocusRef={actionsTriggerRef}
        onOpenChange={setRenameOpen}
        onRenamed={() => { setDocOverride(null); refetchTree(); setCopyNotice({ label: "Document title updated." }); }} />}

      <DocumentMoveDialog
        open={moveOpen}
        onOpenChange={setMoveOpen}
        vault={name!}
        path={doc.path}
        title={doc.title || fileName}
        onOpenDocument={openExistingDocument}
        onMoved={(result) => {
          const nextDoc = {
            ...doc,
            uri: result.uri,
            path: result.path,
            current_commit: result.current_commit ?? result.commit_hash,
            updated_at: undefined,
          };
          queryClient.setQueryData(
            ["document", name, result.path, undefined, currentUser?.user_id, accessRevision],
            nextDoc,
          );
          setDocOverride(nextDoc);
          // Sidebar refresh is best-effort after the server has committed the
          // move. A stale tree must not turn a successful move into a retryable
          // dialog error (which could cause a second, conflicting request).
          try {
            refetchTree();
          } catch {
            // intentionally swallowed
          }
          const nextCollection = result.path.includes("/")
            ? result.path.slice(0, result.path.lastIndexOf("/"))
            : "Vault root";
          setMoveNotice({ collection: nextCollection });

          const nextSearch = new URLSearchParams(searchParams);
          nextSearch.delete("commit");
          const encodedPath = encodeURIComponent(result.path);
          const search = nextSearch.toString();
          navigate(
            {
              pathname: `/vault/${name}/doc/${encodedPath}`,
              search: search ? `?${search}` : "",
            },
            { replace: true, state: routeLocation.state },
          );
        }}
      />

      <ResourceDeleteDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        kind="document"
        name={doc.title || doc.path}
        onConfirm={async () => {
          await deleteDocument(name!, docId);
          refetchTree();
          navigate(`/vault/${name}`);
        }}
      />

      <ConfirmDialog
        open={archiveOpen}
        onOpenChange={setArchiveOpen}
        title={pendingArchiveCheck ? "Check document state" : doc.status === "archived" ? "Restore this document?" : "Archive this document?"}
        description={pendingArchiveCheck ? "The change was accepted. Only the current document will be fetched; the change will not be sent again." : doc.status === "archived"
          ? `Restore as an active document in ${collectionPath || "Vault root"}. Its identity, links, and history stay unchanged. Search may take a moment to catch up.`
          : "Hide this document from current documents and default search. You can find it with the Archived documents filter and restore it later. This does not delete it, revoke access, or disable public links."}
        confirmLabel={pendingArchiveCheck ? "Check current state" : doc.status === "archived" ? "Restore document" : "Archive document"}
        onConfirm={async () => {
          if (!pendingArchiveCheck && archiveDisabledReason) throw new Error(archiveDisabledReason);
          const status = pendingArchiveCheck?.status ?? (doc.status === "archived" ? "active" : "archived");
          let next;
          try {
            next = pendingArchiveCheck
              ? await checkDocumentArchiveState(name!, docId)
              : await changeDocumentArchiveState(name!, docId, status, doc.current_commit);
          } catch (error) {
            if (error instanceof ArchiveVerificationError) setArchivePending({ vault: name!, ref: docId, status });
            throw error;
          }
          setArchivePending(null);
          setDocOverride(next);
          await queryClient.invalidateQueries({ queryKey: ["document", name] });
          void queryClient.invalidateQueries({ queryKey: ["document-history", name] });
          refetchTree();
          setArchiveNotice(next.status !== status
            ? "Current state loaded. The requested state is not present; review the document before making another change."
            : status === "active" ? `Restored to ${collectionPath || "Vault root"}.` : "Document archived. Find it using the Archived documents filter.");
          if (commitHash) openVersion(undefined, { replace: true });
        }}
      />

      {navigationDialog}

      <ConfirmDialog
        open={pendingExistingPath !== null}
        onOpenChange={(open) => !open && setPendingExistingPath(null)}
        title="Discard changes and open the existing document?"
        description="Your unsaved title or body changes will be lost."
        confirmLabel="Discard and open"
        confirmDisabled={rebasing}
        cancelLabel="Keep editing"
        variant="destructive"
        returnFocusRef={editTitleRef}
        onConfirm={async () => {
          const existingPath = pendingExistingPath;
          await discardEditDraft();
          setEditingContent(originalContent);
          setEditingTitle(originalTitle);
          setEditingAssetIds([]);
          setUnclaimedAssetIds([]);
          setTitleTouched(false);
          setServerTitleConflict(null);
          if (existingPath) continueNavigation(() => openExistingDocument(existingPath));
        }}
      />

      <ConfirmDialog
        open={pendingView !== null}
        onOpenChange={(o) => !o && setPendingView(null)}
        title="Discard unsaved changes?"
        description={
          uploadingImage
            ? "The image upload will be cancelled and your unsaved document changes will be lost."
            : "Your unsaved title, body and detail changes will be lost."
        }
        confirmLabel="Discard changes"
        variant="destructive"
        returnFocusRef={cancelEditButtonRef}
        onConfirm={async () => {
          const next = pendingView;
          await discardEditDraft();
          setEditingContent(originalContent);
          setEditorInitialContent(originalContent);
          setEditingTitle(originalTitle);
          setEditingDetails(originalDetails);
          setEditingAssetIds([]);
          setUnclaimedAssetIds([]);
          setEditorKey((k) => k + 1);
          setBodyError("");
          setTitleTouched(false);
          setServerTitleConflict(null);
          setPendingView(null);
          if (next) {
            restoreEditFocusRef.current = true;
            continueNavigation(() => applyView(next));
          }
        }}
      />

      {moveNotice && (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-4 right-4 z-[var(--z-toast)] flex max-w-sm items-start gap-3 rounded-[var(--radius-lg)] border border-success/30 bg-surface px-4 py-3 text-sm text-foreground shadow-lg"
        >
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" aria-hidden />
          <div className="min-w-0">
            <p className="font-semibold">Moved to {moveNotice.collection}</p>
            <p className="mt-0.5 text-xs text-foreground-muted">
              The document title, links, and version history were preserved.
            </p>
          </div>
        </div>
      )}

    </>
  );
}

interface DocumentMovePermissionState {
  path: string;
  vaultRole: string | null;
  vaultKind: "normal" | "mirror" | "error" | null;
  vaultReadOnly: boolean;
  isHistorical: boolean;
}

function documentWriteDisabledReason({
  vaultRole,
  vaultKind,
  vaultReadOnly,
  isHistorical,
}: Omit<DocumentMovePermissionState, "path">) {
  if (isHistorical) {
    return "Return to the latest version before changing this document.";
  }
  if (vaultKind === "error") {
    return "Permissions could not be verified. Refresh the page and try again.";
  }
  if (vaultKind === null || vaultRole === null) {
    return "Permissions are still loading.";
  }
  if (vaultReadOnly || vaultKind === "mirror") {
    return "This Vault is read-only.";
  }
  if (!(["writer", "admin", "owner"] as const).includes(vaultRole as "writer" | "admin" | "owner")) {
    return "Writer access or higher is required.";
  }
  return null;
}

function documentMoveDisabledReason({
  path,
  vaultRole,
  vaultKind,
  vaultReadOnly,
  isHistorical,
}: DocumentMovePermissionState) {
  if (path === VAULT_SKILL_PATH) {
    return "The Vault guide has a reserved location and cannot be moved.";
  }
  const reason = documentWriteDisabledReason({
    vaultRole,
    vaultKind,
    vaultReadOnly,
    isHistorical,
  });
  return reason?.replace("renaming", "moving") ?? null;
}

function DocumentDiffModuleLoading() {
  return (
    <LoadingState
      label="Opening document changes"
      className="min-h-0 flex-1 overflow-hidden rounded-[var(--radius-lg)] border border-border bg-surface shadow-sm"
    >
      <div className="flex h-full min-h-[28rem] flex-col">
        <div className="flex min-h-16 items-center gap-3 border-b border-border px-4">
          <Skeleton className="h-8 w-8 rounded-[var(--radius-md)]" />
          <div className="flex-1 space-y-2">
            <Skeleton className="h-4 w-40 rounded-[var(--radius-sm)]" />
            <Skeleton className="h-3 w-64 rounded-[var(--radius-sm)]" />
          </div>
        </div>
        <div className="flex min-h-11 items-center gap-2 border-b border-border bg-surface-2 px-3">
          <Skeleton className="h-3 w-24 rounded-[var(--radius-sm)]" />
          <Skeleton className="h-3 w-24 rounded-[var(--radius-sm)]" />
        </div>
        <div className="flex-1 space-y-2 p-4">
          {Array.from({ length: 10 }, (_, index) => (
            <Skeleton key={index} className="h-5 w-full rounded-[var(--radius-sm)]" />
          ))}
        </div>
      </div>
    </LoadingState>
  );
}

function DocumentPageLoading({ presentation }: { presentation: "page" | "preview" }) {
  const chrome = useReadingChrome();
  const toolbar = <ResourceCommandRow appearance="reader" className="document-unified-toolbar" meta={!chrome ?
    <div className="document-reader-status"><Skeleton className="h-3 w-32" /></div> : undefined}>
    <div className="document-reader-controls"><Skeleton data-reader-control className="w-16 rounded-[var(--radius-md)]" /></div>
    {Array.from({ length: 4 }, (_, index) => <Skeleton key={index} data-reader-control data-reader-icon />)}
  </ResourceCommandRow>;
  return (
    <LoadingState delayMs={200} label="Loading document" className="@container/reader flex h-full min-h-0 flex-col overflow-hidden bg-surface [&>div]:contents">
      {presentation === "preview" && <div className="flex h-14 items-center gap-3 border-b border-border px-4"><Skeleton className="h-4 w-2/3" /></div>}
      <div data-slot="document-viewer-frame" className="flex min-h-0 flex-1 flex-col overflow-hidden bg-surface">
        {chrome?.toolbarHost ? createPortal(<LoadingState delayMs={200} label="Loading document tools">{toolbar}</LoadingState>, chrome.toolbarHost) : toolbar}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="mx-auto min-w-0 flex-1 max-w-5xl space-y-4 px-4 py-5 sm:px-6">
            <Skeleton className="h-8 w-3/5" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-11/12" />
            <Skeleton className="h-4 w-4/5" />
          </div>
        </div>
      </div>
    </LoadingState>
  );
}

function PropertyRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div data-slot="property-row" className="grid grid-cols-[5rem_minmax(0,1fr)] items-start gap-3">
      <dt className="text-foreground-muted">{label}</dt>
      <dd className="min-w-0 text-right">{children}</dd>
    </div>
  );
}
