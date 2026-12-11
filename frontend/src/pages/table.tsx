import { readWithAccessBoundary } from "@/lib/query-access-boundary";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Asterisk,
  Braces,
  CalendarClock,
  Columns3,
  Fingerprint,
  Hash,
  KeyRound,
  MoreHorizontal,
  PanelRightClose,
  PanelRightOpen,
  Pencil,
  Plus,
  Rows3,
  Table2,
  ToggleLeft,
  Trash2,
  Type,
  X,
} from "lucide-react";
import {
  ResourceCanvas,
  ResourceWorkspace,
} from "@/components/resource-workspace";
import { ResourceCommandRow } from "@/components/resource-command-row";
import { Alert } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/confirm-dialog";
import { InlineLoadingState, LoadingState } from "@/components/ui/loading-state";
import { Skeleton } from "@/components/ui/skeleton";
import { TooltipText } from "@/components/ui/tooltip-text";
import { ResourceActionsMenu } from "@/components/resource-actions-menu";
import { ResourceDeleteDialog } from "@/components/resource-delete-dialog";
import { PublicationSuccessBanner } from "@/components/publication-success-banner";
import { TableCellExpanded } from "@/components/table-cell-expanded";
import {
  TableColumnResize,
  TableColumnResizeGuide,
  TableColumnResizeHandle,
  TableColumnResizeSeparator,
} from "@/components/table-column-resize";
import { TablePublishDialog } from "@/components/table-publish-dialog";
import { TableRowDialog } from "@/components/table-row-dialog";
import { TableSchemaOverlay } from "@/components/table-schema-overlay";
import { DialogDescription, DialogTitle } from "@/components/ui/dialog";
import {
  TableFilterBar,
  TableFilterDialog,
  TablePagination,
} from "@/components/table-query-controls";
import { useVaultRefresh } from "@/contexts/vault-refresh-context";
import { useAccessVerification, useCurrentUser } from "@/contexts/current-user-context";
import { usePublishResourceLocation } from "@/contexts/resource-location-context";
import { useTableColumnWidths } from "@/hooks/use-table-column-widths";
import {
  ApiError,
  deleteVaultTable,
  deleteVaultTableRow,
  getVaultTableRow,
  getVaultInfo,
  insertVaultTableRow,
  listVaultTableRows,
  listVaultTables,
  updateVaultTableRow,
  TableRowConflictError,
  type Publication,
  type VaultTableColumnInput,
  type VaultTableInfo,
} from "@/lib/api";
import { ROLE_RANK, type Role } from "@/lib/roles";
import {
  DEFAULT_TABLE_SORT,
  compileTableFilter,
  parseTableQueryState,
  tableOrder,
  writeTableQueryState,
  type TablePageSize,
  type TableQueryState,
  type TableSort,
} from "@/lib/table-query-state";
import { cn } from "@/lib/utils";

type Column = VaultTableColumnInput;

const SYSTEM_COLUMN_TYPES: Record<string, string> = {
  id: "uuid",
  created_by: "text",
  created_at: "timestamp",
  updated_at: "timestamp",
};

export default function TablePage() {
  const { name: vault, table } = useParams<{ name: string; table: string }>();
  const user = useCurrentUser();
  const { checking, revision } = useAccessVerification();
  const accountScope = user?.user_id ?? "";
  return <TablePageContent key={`${accountScope}:${vault}:${table}`} accountScope={accountScope} accessChecking={checking} accessRevision={revision} />;
}

function TablePageContent({ accountScope, accessChecking, accessRevision }: {
  accountScope: string;
  accessChecking: boolean;
  accessRevision: number;
}) {
  const { name: vault, table } = useParams<{ name: string; table: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const { refetchTree } = useVaultRefresh();
  const [schemaOpen, setSchemaOpen] = useState(false);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [publishOpen, setPublishOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [published, setPublished] = useState<Publication | null>(null);
  const [rowDialogMode, setRowDialogMode] = useState<"create" | "edit" | null>(null);
  const [selectedRow, setSelectedRow] = useState<Record<string, unknown> | null>(null);
  const [rowToDelete, setRowToDelete] = useState<Record<string, unknown> | null>(null);
  const [rowNotice, setRowNotice] = useState("");
  const [wrapText, setWrapText] = useState(readWrapTextPreference);
  // A view preference, like Wrap text: readers resize columns too.
  const {
    widths: columnWidths,
    setWidth: setColumnWidth,
    resetWidth: resetColumnWidth,
  } = useTableColumnWidths(vault, table);
  // The grid's one tab stop: arrow keys move it from cell to cell.
  const [activeCell, setActiveCell] = useState({ row: 0, column: 0 });
  const recordsRef = useRef<HTMLDivElement | null>(null);
  const schemaToggleRef = useRef<HTMLButtonElement | null>(null);
  const schemaCloseRef = useRef<HTMLButtonElement | null>(null);
  const schemaAnchorRef = useRef<HTMLDivElement | null>(null);
  const rowDialogReturnFocusRef = useRef<HTMLElement | null>(null);
  const loadedAccessRevision = useRef(accessRevision);
  const queryState = useMemo(() => parseTableQueryState(searchParams), [searchParams]);

  // Cells showing their full value in place, keyed by tableCellKey(). Several
  // can be open at once. They belong to the records on screen: another page,
  // page size, sort or filter set collapses them all, while a refresh, a row
  // edit or an access check of the same view keeps them open, as it keeps
  // those records on screen.
  const recordView = JSON.stringify([
    queryState.pageIndex,
    queryState.pageSize,
    queryState.sort,
    queryState.filters,
  ]);
  const [expandedCells, setExpandedCells] = useState<ReadonlySet<string>>(NO_EXPANDED_CELLS);
  const [expandedCellsView, setExpandedCellsView] = useState(recordView);
  if (expandedCellsView !== recordView) {
    setExpandedCellsView(recordView);
    setExpandedCells(NO_EXPANDED_CELLS);
  }

  const setQueryState = useCallback(
    (next: TableQueryState, replace = false) => {
      const params = writeTableQueryState(searchParams, next);
      if (params.toString() !== searchParams.toString()) setSearchParams(params, { replace });
      setActiveCell({ row: 0, column: 0 });
    },
    [searchParams, setSearchParams],
  );

  const vaultInfoQuery = useQuery({
    queryKey: ["vault-info", vault, accountScope],
    queryFn: async () => ({ ...await getVaultInfo(vault!), queryAccessRevision: accessRevision }),
    enabled: Boolean(vault) && !accessChecking,
    staleTime: 0,
  });
  const catalogQuery = useQuery({
    queryKey: ["vault-tables", vault, accountScope, "schema-only"],
    queryFn: ({ queryKey, signal }) => readWithAccessBoundary(queryClient, queryKey, async () => ({ ...await listVaultTables(vault!, { includeRowCounts: false }), queryAccessRevision: accessRevision }), signal),
    enabled: Boolean(vault) && !accessChecking,
    staleTime: 0,
  });
  const rowsQuery = useQuery({
    queryKey: [
      "vault-table-rows",
      vault,
      table,
      accountScope,
      accessRevision,
      queryState.pageIndex,
      queryState.pageSize,
      queryState.sort,
      queryState.filters,
    ],
    queryFn: async ({ signal }) => {
      const result = await listVaultTableRows(vault!, table!, {
        limit: queryState.pageSize + 1,
        offset: queryState.pageIndex * queryState.pageSize,
        order: tableOrder(queryState.sort),
        filters: queryState.filters.map(compileTableFilter),
        countExact: false,
        signal,
      });
      return {
        ...result,
        queryPageIndex: queryState.pageIndex,
        queryPageSize: queryState.pageSize,
      };
    },
    enabled: Boolean(vault && table) && !accessChecking,
    placeholderData: keepPreviousData,
  });

  // Counting is an explicit operation, independent of page navigation. Never
  // treat the no-count response's page-length `total` as a corpus count.
  const countQueryKey = ["vault-table-count", vault, table, accountScope, accessRevision, queryState.filters];
  const countQuery = useQuery({
    queryKey: countQueryKey,
    queryFn: ({ queryKey, signal }) => readWithAccessBoundary(queryClient, queryKey, async () => (await listVaultTableRows(vault!, table!, {
      limit: 0,
      filters: queryState.filters.map(compileTableFilter),
      countExact: true,
      signal,
    })).total, signal),
    enabled: false,
    gcTime: 0,
    retry: false,
  });

  const catalogDenied = catalogQuery.error instanceof ApiError && [401, 403, 404].includes(catalogQuery.error.status);
  const info: VaultTableInfo | null = catalogDenied ? null :
    catalogQuery.data?.items.find((item) => item.name === table) || null;
  const displayPageSize = rowsQuery.data?.queryPageSize ?? queryState.pageSize;
  const rows = rowsQuery.data?.items.slice(0, displayPageSize) || [];
  const cols = rowsQuery.data?.columns || [];
  const total = countQuery.data ?? null;
  const hasNext = (rowsQuery.data?.items.length ?? 0) > displayPageSize;
  const roleRank = ROLE_RANK[vaultInfoQuery.data?.role as Role] ?? 0;
  const accessRefreshing = accessChecking || (
    !vaultInfoQuery.isError && vaultInfoQuery.data?.queryAccessRevision !== accessRevision
  );
  // Failed refetches retain cached data. Never reactivate writes using that
  // previous role when the current access proof could not be obtained.
  const accessFailed = !accessChecking && vaultInfoQuery.isError;
  const writeRestriction = accessFailed
    ? "Permissions could not be verified. Retry before making changes."
    : accessRefreshing
      ? "Permissions are being refreshed. Row changes will be available once access is verified."
      : rowWriteRestriction(vaultInfoQuery.data, roleRank);
  const schemaReady = Boolean(info?.columns?.length) && !catalogQuery.isError;
  const canManageRows = writeRestriction === null && schemaReady;
  const canPublish = roleRank >= ROLE_RANK.writer && !writeRestriction;
  const canDelete = roleRank >= ROLE_RANK.admin && !writeRestriction;

  useEffect(() => {
    if (accessChecking || loadedAccessRevision.current === accessRevision) return;
    loadedAccessRevision.current = accessRevision;
    void queryClient.invalidateQueries({ queryKey: ["vault-info", vault, accountScope] });
    void queryClient.invalidateQueries({ queryKey: ["vault-tables", vault, accountScope] });
    void queryClient.invalidateQueries({ queryKey: ["vault-table-rows", vault, table, accountScope] });
  }, [accessChecking, accessRevision, accountScope, queryClient, table, vault]);

  const closeSchema = useCallback(() => {
    setSchemaOpen(false);
  }, []);

  useEffect(() => {
    if (!rowNotice) return;
    const timeout = window.setTimeout(() => setRowNotice(""), 4000);
    return () => window.clearTimeout(timeout);
  }, [rowNotice]);

  useEffect(() => {
    // A previously counted total can be stale after concurrent writes. Only
    // correct an actually empty current page, never discard observed rows or
    // turn the sentinel response's page length into a corpus count.
    if (total === null || !rowsQuery.data || rowsQuery.isPlaceholderData
      || rowsQuery.data.queryPageIndex !== queryState.pageIndex || rowsQuery.data.items.length > 0) return;
    const pageCount = Math.max(1, Math.ceil(total / queryState.pageSize));
    if (queryState.pageIndex < pageCount) return;
    setQueryState({ ...queryState, pageIndex: pageCount - 1 }, true);
  }, [queryState, rowsQuery.data, rowsQuery.isPlaceholderData, setQueryState, total]);

  const columnByName = useMemo(
    () =>
      new Map<string, Column>([
        ...Object.entries(SYSTEM_COLUMN_TYPES).map(
          ([name, type]) => [name, { name, type }] as const,
        ),
        ...(info?.columns || []).map((column) => [column.name, column] as const),
      ]),
    [info?.columns],
  );

  // A filtered count is not the number of rows destroyed by deleting a table.
  const rowCount = queryState.filters.length === 0 ? total ?? undefined : undefined;
  const schemaColumnCount = info?.columns?.length || Math.max(0, cols.length - 4);
  const visibleColumnCount = cols.length || schemaColumnCount;
  const primaryKeyCount = info?.columns?.filter((column) => column.primary_key).length || 0;
  const requiredCount =
    info?.columns?.filter((column) => column.required || column.primary_key).length || 0;
  const displayPageIndex = rowsQuery.data?.queryPageIndex ?? queryState.pageIndex;
  const activeSort = queryState.sort || DEFAULT_TABLE_SORT;
  const availableColumns = Array.from(columnByName.values());
  const queryError = tableRowsError(rowsQuery.error, Boolean(info));
  const resolvedLocation = vault && info && !accessRefreshing && catalogQuery.data?.queryAccessRevision === accessRevision
      && !vaultInfoQuery.isError && !catalogQuery.isError && !rowsQuery.isError && !rowsQuery.isPending
      ? { vault, title: info.name, kind: "Table" as const, collectionPath: info.collection || undefined, resourceRef: info.name }
      : null;
  usePublishResourceLocation(resolvedLocation);

  if (vaultInfoQuery.isPending || rowsQuery.isPending) {
    return <TablePageLoading />;
  }

  async function refreshTableData() {
    await resetCount();
    await Promise.all([rowsQuery.refetch(), catalogQuery.refetch()]);
  }

  async function resetCount() {
    await queryClient.cancelQueries({ queryKey: ["vault-table-count", vault, table] });
    await queryClient.resetQueries({ queryKey: ["vault-table-count", vault, table] });
  }

  function updatePage(pageIndex: number) {
    setQueryState({ ...queryState, pageIndex });
  }

  function updatePageSize(pageSize: TablePageSize) {
    setQueryState({ ...queryState, pageIndex: 0, pageSize });
  }

  function updateSort(column: string) {
    const next: TableSort = {
      column,
      direction:
        activeSort.column === column && activeSort.direction === "asc" ? "desc" : "asc",
    };
    setQueryState({ ...queryState, pageIndex: 0, sort: next });
  }

  function updateWrapText(next: boolean) {
    setWrapText(next);
    writeWrapTextPreference(next);
  }

  // The cell holding the grid's one tab stop, kept on the records on screen.
  const activeRow = Math.min(activeCell.row, rows.length - 1);
  const activeColumn = Math.min(activeCell.column, cols.length - 1);

  // Focus inside an expanded cell (its value, Copy value, Collapse) also
  // lands here, so the tab stop follows the person into that cell.
  function focusCell(row: number, column: number) {
    setActiveCell((current) =>
      current.row === row && current.column === column ? current : { row, column },
    );
  }

  /** Arrow keys and Home/End (with Ctrl, also the first and last row) move between cells. */
  function moveCellFocus(event: ReactKeyboardEvent<HTMLTableCellElement>, rowIndex: number, columnIndex: number) {
    let nextRow = rowIndex, nextColumn = columnIndex;
    if (event.key === "ArrowDown") nextRow++;
    else if (event.key === "ArrowUp") nextRow--;
    else if (event.key === "ArrowRight") nextColumn++;
    else if (event.key === "ArrowLeft") nextColumn--;
    else if (event.key === "Home") { nextColumn = 0; if (event.ctrlKey) nextRow = 0; }
    else if (event.key === "End") { nextColumn = cols.length - 1; if (event.ctrlKey) nextRow = rows.length - 1; }
    else return;
    event.preventDefault();
    nextRow = Math.max(0, Math.min(rows.length - 1, nextRow));
    nextColumn = Math.max(0, Math.min(cols.length - 1, nextColumn));
    recordsRef.current?.querySelector<HTMLElement>(`[data-cell-row="${nextRow}"][data-cell-column="${nextColumn}"]`)?.focus();
  }

  return (
    <ResourceWorkspace label="Table workspace" variant="reading">
      <h1 className="sr-only">{info?.name || "Table"}</h1>
      <ResourceCommandRow
        meta={
          <>
            <Badge variant={canManageRows ? "success" : "outline"}>
              {canManageRows ? "Editable" : "Read only"}
            </Badge>
            <div className="hidden shrink-0 items-center gap-3 text-xs text-foreground-muted xl:flex">
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap tabular-nums">
                <Rows3 className="h-3.5 w-3.5" aria-hidden />
                {rowCount === undefined ? "Row total not counted" : `${rowCount.toLocaleString()} ${rowCount === 1 ? "row" : "rows"} counted`}
              </span>
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap tabular-nums">
                <Columns3 className="h-3.5 w-3.5" aria-hidden />
                {visibleColumnCount || catalogQuery.isSuccess ? `${visibleColumnCount} columns` : "Columns unavailable"}
              </span>
            </div>
            {info?.description && (
              <TooltipText tip={info.description} className="hidden min-w-0 truncate 2xl:block">
                {info.description}
              </TooltipText>
            )}
          </>
        }
      >
            <Button
              type="button"
              variant="accent"
              size="sm"
              className="min-h-11 sm:min-h-0"
              aria-label="Add row"
              onClick={(event) => {
                rowDialogReturnFocusRef.current = event.currentTarget;
                setSelectedRow(null);
                setRowDialogMode("create");
              }}
              disabled={!canManageRows || !info?.columns?.length}
              title={
                writeRestriction ||
                (!info?.columns?.length ? "Schema metadata is required to add rows" : undefined)
              }
            >
              <Plus className="h-4 w-4" aria-hidden />
              Add row
            </Button>
            <Button
              ref={schemaToggleRef}
              type="button"
              variant="outline"
              size="sm"
              className="min-h-11 sm:min-h-0"
              aria-label="Schema"
              aria-controls="table-schema-panel"
              aria-expanded={schemaOpen}
              onClick={() => (schemaOpen ? closeSchema() : setSchemaOpen(true))}
            >
              {schemaOpen ? (
                <PanelRightClose className="h-4 w-4" aria-hidden />
              ) : (
                <PanelRightOpen className="h-4 w-4" aria-hidden />
              )}
              Schema
            </Button>
            {(canPublish || canDelete) && (
              <ResourceActionsMenu
                resourceName={table || "Table"}
                publishLabel={canPublish && info?.columns?.length ? "Publish table" : undefined}
                onPublish={canPublish && info?.columns?.length ? () => setPublishOpen(true) : undefined}
                deleteLabel={canDelete ? "Delete table" : undefined}
                onDelete={canDelete ? () => setDeleteOpen(true) : undefined}
              />
            )}
      </ResourceCommandRow>

      {published && (
        <PublicationSuccessBanner
          vault={vault!}
          publication={published}
          resourceLabel="Table"
          onDismiss={() => setPublished(null)}
        />
      )}

      <div ref={schemaAnchorRef} data-testid="table-workspace-canvas" className="relative min-h-0 flex-1 overflow-hidden">
        <ResourceCanvas variant="reading">
          {writeRestriction && (
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-2 text-xs text-foreground-muted">
              <p role={accessFailed ? "status" : undefined}>{writeRestriction}</p>
              {accessFailed && <Button type="button" variant="outline" size="sm"
                loading={vaultInfoQuery.isFetching} onClick={() => void vaultInfoQuery.refetch()}>
                Retry permissions
              </Button>}
            </div>
          )}
          {rowNotice && (
            <p role="status" className="shrink-0 border-b border-border px-4 py-2 text-xs font-medium text-success">
              {rowNotice}
            </p>
          )}
          <section aria-label="Records" className="min-h-0 flex-1 overflow-hidden">
            <div className="flex h-full min-h-0 flex-col">
              <TableFilterBar
                filters={queryState.filters}
                onOpen={() => setFiltersOpen(true)}
                onRemove={(index) =>
                  setQueryState({
                    ...queryState,
                    pageIndex: 0,
                    filters: queryState.filters.filter((_, filterIndex) => filterIndex !== index),
                  })
                }
                onClear={() => setQueryState({ ...queryState, pageIndex: 0, filters: [] })}
                onRefresh={() => void refreshTableData()}
                refreshing={rowsQuery.isFetching || catalogQuery.isFetching}
                wrapText={wrapText}
                onWrapTextChange={updateWrapText}
              />
              {queryError && rowsQuery.data && (
                <div className="shrink-0 border-b border-border p-3">
                  <Alert variant="destructive" title="Records could not be refreshed">
                    {queryError}
                  </Alert>
                </div>
              )}
              {queryError && !rowsQuery.data ? (
                <div className="p-4 sm:p-6">
                  <Alert variant="destructive" title="Records could not be loaded">
                    {queryError}
                  </Alert>
                </div>
              ) : rows.length === 0 ? (
                <div className="flex min-h-64 flex-1 flex-col items-center justify-center px-6 py-12 text-center">
                  <Table2 className="h-9 w-9 text-foreground-muted" aria-hidden />
                  <h2 className="mt-4 text-sm font-semibold text-foreground">
                    {queryState.filters.length > 0 ? "No records match these filters" : "No rows yet"}
                  </h2>
                  <p className="mt-1 max-w-sm text-sm text-foreground-muted">
                    {queryState.filters.length > 0
                      ? "Remove a filter or change its value to broaden the result."
                      : canManageRows
                        ? "The schema is ready. Add the first record to start using this table."
                        : "The schema is ready, but this table does not contain any records."}
                  </p>
                  {queryState.filters.length > 0 ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="mt-5"
                      onClick={() => setQueryState({ ...queryState, pageIndex: 0, filters: [] })}
                    >
                      Clear filters
                    </Button>
                  ) : canManageRows && info?.columns?.length ? (
                    <Button
                      type="button"
                      variant="accent"
                      size="sm"
                      className="mt-5"
                      onClick={(event) => {
                        rowDialogReturnFocusRef.current = event.currentTarget;
                        setSelectedRow(null);
                        setRowDialogMode("create");
                      }}
                    >
                      <Plus className="h-4 w-4" aria-hidden />
                      Add first row
                    </Button>
                  ) : null}
                </div>
              ) : (
                <TableColumnResize onResize={setColumnWidth} onReset={resetColumnWidth}>
                <div
                  ref={recordsRef}
                  role="region"
                  aria-label={`Records for ${table}`}
                  aria-describedby="table-cell-keyboard-help"
                  aria-busy={rowsQuery.isFetching || undefined}
                  tabIndex={0}
                  className="relative min-h-0 flex-1 overflow-auto focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                >
                  <p id="table-cell-keyboard-help" className="sr-only">Focus a cell, use arrow keys to move, and press Enter or Space to read and copy its full value in place. Escape collapses it again.</p>
                  <table className="min-w-full border-separate border-spacing-0 text-sm">
                    <thead>
                      <tr>
                        <th
                          scope="col"
                          className="sticky left-0 top-0 z-[var(--z-sticky)] w-12 border-b border-r border-border bg-surface-2 px-3 py-2.5 text-left text-xs font-medium text-foreground-muted"
                        >
                          #
                        </th>
                        {cols.map((columnName, columnIndex) => {
                          const sorted = activeSort.column === columnName;
                          const SortIcon = sorted
                            ? activeSort.direction === "asc"
                              ? ArrowUp
                              : ArrowDown
                            : ArrowUpDown;
                          const width = columnWidths.get(columnName);
                          return (
                            // Named after the column alone. Named from its
                            // content, the header would also read out its sort
                            // button and resize separator, which have their own names.
                            <th
                              key={columnName}
                              scope="col"
                              aria-label={columnName}
                              aria-sort={
                                sorted
                                  ? activeSort.direction === "asc"
                                    ? "ascending"
                                    : "descending"
                                  : "none"
                              }
                              style={columnWidthStyle(width)}
                              className="sticky top-0 z-[var(--z-raised)] min-w-36 border-b border-r border-border bg-surface-2 p-0 text-left last:border-r-0"
                            >
                              <button
                                type="button"
                                className="flex min-h-11 w-full cursor-pointer items-center justify-between gap-3 px-3 py-2 text-left hover:bg-surface-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                                onClick={() => updateSort(columnName)}
                                title={`${columnName}${columnByName.get(columnName)?.type ? ` · ${columnByName.get(columnName)?.type}` : ""}. View Schema for constraints.`}
                                aria-label={`Sort by ${columnName}, ${
                                  sorted ? activeSort.direction : "not currently sorted"
                                }`}
                              >
                                {/* A narrowed column truncates the name; the sort icon stays,
                                    and the button's title still shows the name in full. */}
                                <span className="min-w-0">
                                  <span className="block truncate whitespace-nowrap font-mono text-xs font-medium text-foreground">
                                    {columnName}
                                  </span>
                                </span>
                                <SortIcon
                                  className={cn(
                                    "h-3.5 w-3.5 shrink-0",
                                    sorted ? "text-link" : "text-foreground-muted",
                                  )}
                                  aria-hidden
                                />
                              </button>
                              {/* Siblings of the sort button, so a press on a border never sorts. */}
                              <TableColumnResizeSeparator
                                column={columnName}
                                width={width}
                                rowEnd={columnIndex === cols.length - 1 && !canManageRows}
                              />
                              {columnIndex > 0 && (
                                <TableColumnResizeHandle column={cols[columnIndex - 1]} edge="start" />
                              )}
                            </th>
                          );
                        })}
                        {canManageRows && (
                          <th
                            scope="col"
                            className="sticky right-0 top-0 z-[var(--z-sticky)] w-12 border-b border-l border-border bg-surface-2 px-2 py-2.5 text-center text-xs font-medium text-foreground-muted"
                          >
                            <span className="sr-only">Row actions</span>
                          </th>
                        )}
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row, rowIndex) => {
                        const rowNumber = displayPageIndex * displayPageSize + rowIndex + 1;
                        const rowKey = typeof row.id === "string" ? row.id : `#${rowIndex}`;
                        const rowExpanded =
                          expandedCells.size > 0 &&
                          cols.some((columnName) => expandedCells.has(tableCellKey(rowKey, columnName)));
                        // Wrapped rows, and rows holding an expanded cell, grow.
                        const alignTop = wrapText || rowExpanded;
                        return (
                          <tr
                            key={typeof row.id === "string" ? row.id : rowIndex}
                            className="group transition-colors hover:bg-surface-hover"
                          >
                            {/* A row that grows moves the row number and the actions to
                                the top, centered on the values' first line, a 20px line
                                box 8px down: leading-5 gives the number that box. */}
                            <td
                              className={cn(
                                "sticky left-0 z-[var(--z-raised)] border-b border-r border-border bg-surface px-3 py-2 text-xs text-foreground-muted tabular-nums group-hover:bg-surface-hover",
                                alignTop && "align-top leading-5",
                              )}
                            >
                              {rowNumber}
                            </td>
                            {cols.map((columnName, columnIndex) => {
                              const value = row[columnName];
                              const columnType = columnByName.get(columnName)?.type;
                              const cellKey = tableCellKey(rowKey, columnName);
                              return (
                                <TableDataCell
                                  key={columnName}
                                  value={value}
                                  columnName={columnName}
                                  columnType={columnType}
                                  rowNumber={rowNumber}
                                  gridRow={rowIndex}
                                  gridColumn={columnIndex}
                                  tabStop={activeRow === rowIndex && activeColumn === columnIndex}
                                  onFocusCell={() => focusCell(rowIndex, columnIndex)}
                                  onNavigate={(event) => moveCellFocus(event, rowIndex, columnIndex)}
                                  numeric={typeof value === "number" || isNumericColumnType(columnType)}
                                  width={columnWidths.get(columnName)}
                                  resizeHandle={
                                    <TableColumnResizeHandle
                                      column={columnName}
                                      edge="end"
                                      rowEnd={columnIndex === cols.length - 1 && !canManageRows}
                                    />
                                  }
                                  wrap={wrapText}
                                  alignTop={alignTop}
                                  expanded={expandedCells.has(cellKey)}
                                  onExpand={() =>
                                    setExpandedCells((current) => new Set(current).add(cellKey))
                                  }
                                  onCollapse={() =>
                                    setExpandedCells((current) => {
                                      const next = new Set(current);
                                      next.delete(cellKey);
                                      return next;
                                    })
                                  }
                                />
                              );
                            })}
                            {canManageRows && (
                              <td
                                className={cn(
                                  "sticky right-0 z-[var(--z-raised)] border-b border-l border-border bg-surface px-1 text-center group-hover:bg-surface-hover",
                                  // The 32px menu button centers on that line; the cell
                                  // keeps its single-line height.
                                  alignTop ? "pb-1.5 pt-0.5 align-top" : "py-1",
                                )}
                              >
                                <RowActionsMenu
                                  rowNumber={rowNumber}
                                  onEdit={(trigger) => {
                                    rowDialogReturnFocusRef.current = trigger;
                                    setSelectedRow(row);
                                    setRowDialogMode("edit");
                                  }}
                                  onDelete={() => setRowToDelete(row)}
                                />
                              </td>
                            )}
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <TableColumnResizeGuide />
                </div>
                </TableColumnResize>
              )}
              {countQuery.isError && (
                <Alert variant="destructive">Could not count rows. Use Count rows to retry; record browsing is still available.</Alert>
              )}
              {rowsQuery.data && (
                <TablePagination
                  pageIndex={displayPageIndex}
                  pageSize={displayPageSize}
                  total={total}
                  itemCount={rows.length}
                  hasNext={hasNext}
                  busy={rowsQuery.isFetching}
                  counting={countQuery.isFetching}
                  onCountRows={() => void countQuery.refetch()}
                  onPageChange={updatePage}
                  onPageSizeChange={updatePageSize}
                />
              )}
            </div>
          </section>
        </ResourceCanvas>

        <TableSchemaOverlay
          open={schemaOpen}
          onOpenChange={setSchemaOpen}
          anchorRef={schemaAnchorRef}
          returnFocusRef={schemaToggleRef}
          closeFocusRef={schemaCloseRef}
        >
        <aside
          id="table-schema-panel"
          aria-label="Table schema"
          aria-busy={catalogQuery.isFetching}
          className="flex min-h-0 flex-1 flex-col overflow-hidden bg-surface"
        >
          <div className="flex h-14 shrink-0 items-center justify-between border-b border-border px-4">
            <div>
              <DialogTitle className="text-sm">Table schema</DialogTitle>
              <DialogDescription className="text-xs">Columns and constraints</DialogDescription>
            </div>
            <Button
              ref={schemaCloseRef}
              type="button"
              variant="ghost"
              size="icon"
              aria-label="Close table schema"
              onClick={closeSchema}
            >
              <X className="h-4 w-4" aria-hidden />
            </Button>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto p-4 rail-scroll">
            {catalogQuery.isFetching && catalogQuery.data && <InlineLoadingState label="Updating table schema" />}
            {catalogQuery.isError && <Alert variant="destructive" title="Schema could not be loaded">
              <Button size="sm" variant="outline" loading={catalogQuery.isFetching} onClick={() => void catalogQuery.refetch()}>Retry schema</Button>
            </Alert>}
            {info?.description && <p className="mb-4 text-sm text-foreground-muted">{info.description}</p>}
            {catalogQuery.isPending ? <LoadingState label="Loading table schema" className="space-y-3">
              <Skeleton className="h-10 w-full" /><Skeleton className="h-10 w-full" /><Skeleton className="h-10 w-full" />
            </LoadingState> : info?.columns?.length ? (
              <>
                <section aria-labelledby="schema-overview-title">
                  <div className="mb-2 flex items-center justify-between gap-3">
                    <h3 id="schema-overview-title" className="text-xs font-semibold text-foreground">
                      At a glance
                    </h3>
                    <span className="max-w-48 truncate font-mono text-xs text-foreground-muted">
                      {table}
                    </span>
                  </div>
                  <dl className="grid grid-cols-3 overflow-hidden rounded-[var(--radius-md)] border border-border bg-surface-2/60">
                    <SchemaStat value={schemaColumnCount} label="Columns" icon={Columns3} />
                    <SchemaStat value={primaryKeyCount} label="Primary keys" icon={KeyRound} />
                    <SchemaStat value={requiredCount} label="Required" icon={Asterisk} />
                  </dl>
                </section>

                <section className="mt-5" aria-labelledby="schema-columns-title">
                  <div className="mb-2 flex items-end justify-between gap-3">
                    <div>
                      <h3 id="schema-columns-title" className="text-xs font-semibold text-foreground">
                        Column dictionary
                      </h3>
                      <p className="mt-0.5 text-xs text-foreground-muted">Stored order and constraints</p>
                    </div>
                    <span className="text-xs text-foreground-muted tabular-nums">
                      {schemaColumnCount} total
                    </span>
                  </div>

                  <div className="overflow-x-auto rounded-[var(--radius-md)] border border-border">
                    <table className="w-full min-w-[26rem] table-fixed border-separate border-spacing-0 text-xs">
                      <colgroup>
                        <col className="w-10" />
                        <col />
                        <col className="w-28" />
                        <col className="w-32" />
                      </colgroup>
                      <thead>
                        <tr className="bg-surface-2 text-left text-foreground-muted">
                          <th scope="col" className="border-b border-r border-border px-2 py-2 font-medium">
                            #
                          </th>
                          <th scope="col" className="border-b border-r border-border px-3 py-2 font-medium">
                            Column
                          </th>
                          <th scope="col" className="border-b border-r border-border px-3 py-2 font-medium">
                            Data type
                          </th>
                          <th scope="col" className="border-b border-border px-3 py-2 font-medium">
                            Constraints
                          </th>
                        </tr>
                      </thead>
                      <tbody className="[&>tr:last-child>*]:border-b-0">
                        {info.columns.map((column, index) => (
                          <SchemaColumn key={column.name} column={column} index={index} />
                        ))}
                      </tbody>
                    </table>
                  </div>
                </section>
              </>
            ) : catalogQuery.isError ? null : (
              <Alert variant="info" title="Schema unavailable">
                Column metadata was not included in the table catalog response.
              </Alert>
            )}
          </div>
        </aside>
        </TableSchemaOverlay>
      </div>
      <ResourceDeleteDialog
        open={deleteOpen}
        onOpenChange={setDeleteOpen}
        kind="table"
        name={table || "Table"}
        rowCount={rowCount}
        onConfirm={async () => {
          if (!canDelete) throw new Error(writeRestriction || "Admin access is required to delete tables.");
          await deleteVaultTable(vault!, table!);
          refetchTree();
          navigate(`/vault/${vault}`);
        }}
      />
      <TablePublishDialog
        open={publishOpen}
        onOpenChange={setPublishOpen}
        vault={vault!}
        table={table!}
        columns={info?.columns || []}
        restriction={writeRestriction ?? (catalogQuery.isError || !info ? "Table columns could not be verified. Retry before publishing." : null)}
        onPublished={setPublished}
      />
      <TableFilterDialog
        open={filtersOpen}
        onOpenChange={setFiltersOpen}
        columns={availableColumns}
        onAdd={(filter) =>
          setQueryState({
            ...queryState,
            pageIndex: 0,
            filters: [...queryState.filters, filter],
          })
        }
      />
      <TableRowDialog
        returnFocusRef={rowDialogReturnFocusRef}
        open={rowDialogMode !== null}
        onOpenChange={(open) => {
          if (open) return;
          setRowDialogMode(null);
          setSelectedRow(null);
        }}
        mode={rowDialogMode || "create"}
        table={table || "Table"}
        columns={info?.columns || []}
        row={selectedRow}
        onSave={async (values, options) => {
          if (!vault || !table) return;
          if (writeRestriction) throw new Error(writeRestriction);
          if (rowDialogMode === "edit") {
            const rowId = selectedRow?.id;
            if (typeof rowId !== "string") throw new Error("This row does not have a valid id.");
            await updateVaultTableRow(vault, table, rowId, values, {
              expectedUpdatedAt:
                typeof selectedRow?.updated_at === "string" ? selectedRow.updated_at : undefined,
              force: options?.force,
            });
            setRowNotice("Row updated");
          } else {
            await insertVaultTableRow(vault, table, values);
            setRowNotice(
              queryState.filters.length > 0
                ? "Row added · current filters may hide it"
                : "Row added",
            );
            if (queryState.filters.length === 0 && queryState.pageIndex !== 0) {
              setQueryState({ ...queryState, pageIndex: 0 }, true);
            }
          }
          await resetCount();
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ["vault-table-rows", vault, table] }),
            queryClient.invalidateQueries({ queryKey: ["vault-tables", vault] }),
          ]);
          refetchTree();
        }}
        onReloadConflict={async () => {
          if (!vault || !table || typeof selectedRow?.id !== "string") return null;
          const latest = await getVaultTableRow(vault, table, selectedRow.id);
          if (latest) setSelectedRow(latest);
          await queryClient.invalidateQueries({ queryKey: ["vault-table-rows", vault, table] });
          return latest;
        }}
      />
      <ConfirmDialog
        open={rowToDelete !== null}
        onOpenChange={(open) => !open && setRowToDelete(null)}
        title="Delete row?"
        description={`This permanently removes ${rowLabel(rowToDelete)} from ${table}. This action cannot be undone.`}
        confirmLabel="Delete row"
        variant="destructive"
        onConfirm={async () => {
          if (writeRestriction) throw new Error(writeRestriction);
          if (!vault || !table || typeof rowToDelete?.id !== "string") {
            throw new Error("This row does not have a valid id.");
          }
          try {
            await deleteVaultTableRow(vault, table, rowToDelete.id, {
              expectedUpdatedAt:
                typeof rowToDelete.updated_at === "string" ? rowToDelete.updated_at : undefined,
            });
          } catch (caught: unknown) {
            if (!(caught instanceof TableRowConflictError)) throw caught;
            const latest = await getVaultTableRow(vault, table, rowToDelete.id);
            if (!latest) {
              setRowNotice("Row was already deleted");
              setRowToDelete(null);
              await resetCount();
              await queryClient.invalidateQueries({
                queryKey: ["vault-table-rows", vault, table],
              });
              return;
            }
            setRowToDelete(latest);
            throw new Error(
              "This row changed after you opened it. The latest version is now loaded; review it and choose Delete row again.",
              { cause: caught },
            );
          }
          await resetCount();
          await Promise.all([
            queryClient.invalidateQueries({ queryKey: ["vault-table-rows", vault, table] }),
            queryClient.invalidateQueries({ queryKey: ["vault-tables", vault] }),
          ]);
          refetchTree();
          setRowNotice("Row deleted");
          setRowToDelete(null);
        }}
      />
    </ResourceWorkspace>
  );
}

function rowWriteRestriction(
  vaultInfo: { role?: string; is_archived?: boolean; is_external_git?: boolean } | undefined,
  roleRank: number,
): string | null {
  if (!vaultInfo) return "Permissions could not be verified, so rows are read only.";
  if (vaultInfo.is_archived) return "Archived Vaults are read only.";
  if (vaultInfo.is_external_git) {
    return "This Vault is managed from an external Git source, so rows are read only here.";
  }
  if (roleRank < ROLE_RANK.writer) return "Writer role required to add, edit, or delete rows.";
  return null;
}

function tableRowsError(error: Error | null, tableExists: boolean): string | null {
  if (!error) return null;
  if (tableExists && error instanceof ApiError && [404, 405].includes(error.status)) {
    return "Structured row browsing is not supported by the connected AKB server yet. The table schema is still available.";
  }
  return error.message || "The table records could not be loaded.";
}

function RowActionsMenu({
  rowNumber,
  onEdit,
  onDelete,
}: {
  rowNumber: number;
  onEdit: (trigger: HTMLButtonElement | null) => void;
  onDelete: () => void;
}) {
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const itemClass =
    "flex cursor-pointer select-none items-center gap-2 rounded-[var(--radius-sm)] px-3 py-2 text-sm text-foreground outline-none data-[highlighted]:bg-surface-hover";
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <Button
          ref={triggerRef}
          type="button"
          variant="ghost"
          size="icon"
          className="h-8 w-8 text-foreground-muted"
          aria-label={`Actions for row ${rowNumber}`}
        >
          <MoreHorizontal className="h-4 w-4" aria-hidden />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          align="end"
          sideOffset={6}
          className="z-[var(--z-popover)] min-w-40 overflow-hidden rounded-[var(--radius-md)] border border-border bg-surface p-1 shadow-md"
        >
          <DropdownMenu.Item onSelect={() => onEdit(triggerRef.current)} className={itemClass}>
            <Pencil className="h-4 w-4 text-foreground-muted" aria-hidden />
            Edit row
          </DropdownMenu.Item>
          <DropdownMenu.Separator className="my-1 h-px bg-border" />
          <DropdownMenu.Item
            onSelect={onDelete}
            className={`${itemClass} text-destructive data-[highlighted]:bg-destructive-soft`}
          >
            <Trash2 className="h-4 w-4" aria-hidden />
            Delete row
          </DropdownMenu.Item>
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

function rowLabel(row: Record<string, unknown> | null): string {
  if (!row) return "this row";
  const identity = ["title", "name", "label", "id"]
    .map((key) => row[key])
    .find((value) => typeof value === "string" && value.trim());
  if (typeof identity !== "string") return "this row";
  const compact = identity.length > 48 ? `${identity.slice(0, 48)}…` : identity;
  return `“${compact}”`;
}

function SchemaStat({
  value,
  label,
  icon: Icon,
}: {
  value: number;
  label: string;
  icon: typeof Columns3;
}) {
  return (
    <div className="border-r border-border px-3 py-3 last:border-r-0">
      <dt className="flex items-center gap-1.5 text-xs text-foreground-muted">
        <Icon className="h-3.5 w-3.5" aria-hidden />
        <span className="truncate">{label}</span>
      </dt>
      <dd className="mt-1 text-lg font-semibold leading-none text-foreground tabular-nums">{value}</dd>
    </div>
  );
}

function SchemaColumn({ column, index }: { column: Column; index: number }) {
  const dataType = column.type || "text";
  const TypeIcon = columnTypeIcon(dataType);
  const isRequired = column.required || column.primary_key;

  return (
    <tr
      className={cn(
        "align-top text-foreground",
        column.primary_key && "bg-surface-selected",
      )}
    >
      <td className="border-b border-r border-border px-2 py-3 text-right text-foreground-muted tabular-nums">
        {index + 1}
      </td>
      <th
        scope="row"
        className="border-b border-r border-border px-3 py-3 text-left font-normal"
      >
        <code className="block break-all font-mono text-xs font-semibold text-foreground">
          {column.name}
        </code>
      </th>
      <td className="border-b border-r border-border px-3 py-2.5">
        <span className="inline-flex h-7 max-w-full items-center gap-1.5 rounded-[var(--radius-sm)] border border-border bg-surface px-2 text-foreground">
          <TypeIcon className="h-3.5 w-3.5 shrink-0 text-foreground-muted" aria-hidden />
          <span className="truncate font-mono" title={dataType}>
            {dataType}
          </span>
        </span>
      </td>
      <td className="border-b border-border px-3 py-2.5">
        <div className="flex flex-col items-start gap-1.5 text-foreground-muted">
          {column.primary_key && (
            <span className="inline-flex items-center gap-1 font-medium text-link">
              <KeyRound className="h-3 w-3" aria-hidden />
              Primary key
            </span>
          )}
          <span className="inline-flex items-center gap-1">
            {isRequired ? (
              <Asterisk className="h-3 w-3" aria-hidden />
            ) : (
              <span className="h-2 w-2 rounded-full border border-border-strong" aria-hidden />
            )}
            {isRequired ? "Required" : "Nullable"}
          </span>
        </div>
      </td>
    </tr>
  );
}

function columnTypeIcon(type: string) {
  const normalized = type.toLowerCase();
  if (/bool/.test(normalized)) return ToggleLeft;
  if (/date|time/.test(normalized)) return CalendarClock;
  if (/int|decimal|numeric|float|double|real|serial/.test(normalized)) return Hash;
  if (/json|array|map|struct/.test(normalized)) return Braces;
  if (/uuid/.test(normalized)) return Fingerprint;
  return Type;
}

function isNumericColumnType(type: string | undefined): boolean {
  return /^(int|float|numeric|number)$/.test((type || "").toLowerCase());
}

function TablePageLoading() {
  return (
    <LoadingState
      label="Loading rows"
      className="flex h-full min-h-0 flex-col overflow-hidden bg-surface"
    >
      <div className="flex h-full min-h-0 flex-col overflow-hidden">
        <header className="flex min-h-14 shrink-0 items-center gap-3 border-b border-border px-3 sm:h-10 sm:min-h-10 sm:px-4 lg:px-5">
          <Skeleton className="h-6 w-24 rounded-[var(--radius-sm)]" />
          <Skeleton className="hidden h-4 w-24 rounded-[var(--radius-sm)] sm:block" />
          <Skeleton className="ml-auto h-8 w-20 rounded-[var(--radius-md)]" />
          <Skeleton className="h-8 w-20 rounded-[var(--radius-md)]" />
        </header>
        <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
            <div className="flex h-11 shrink-0 items-center gap-3 border-b border-border bg-surface-2/60 px-3">
              <Skeleton className="h-4 w-28 rounded-[var(--radius-sm)]" />
              <Skeleton className="ml-auto h-3 w-24 rounded-[var(--radius-sm)]" />
            </div>
            <div className="min-h-0 flex-1 space-y-2 p-3">
              <Skeleton className="h-11 w-full rounded-[var(--radius-sm)]" />
              <Skeleton className="h-10 w-full rounded-[var(--radius-sm)]" />
              <Skeleton className="h-10 w-full rounded-[var(--radius-sm)]" />
              <Skeleton className="h-10 w-full rounded-[var(--radius-sm)]" />
              <Skeleton className="h-10 w-full rounded-[var(--radius-sm)]" />
            </div>
          </div>
        </div>
      </div>
    </LoadingState>
  );
}

const WRAP_TEXT_STORAGE_KEY = "akb.tableWrapText";

/** The saved Wrap text choice for this browser; off when storage is unavailable. */
function readWrapTextPreference(): boolean {
  try {
    return localStorage.getItem(WRAP_TEXT_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

function writeWrapTextPreference(next: boolean) {
  try {
    localStorage.setItem(WRAP_TEXT_STORAGE_KEY, String(next));
  } catch {
    /* Storage is optional: the choice then lasts until the page unmounts. */
  }
}

const NO_EXPANDED_CELLS: ReadonlySet<string> = new Set();

/** Identifies a cell of the records on screen; rows without a string id use their position. */
function tableCellKey(rowKey: string, columnName: string): string {
  return `${rowKey}\u0000${columnName}`;
}

const CELL_DISPLAY_LIMIT = 120;
/**
 * Wrapped cells show up to six lines. The cap sits above what six lines of the
 * widest column hold for ordinary text, so the line clamp, not the cap,
 * decides what shows.
 */
const CELL_WRAP_DISPLAY_LIMIT = 600;
const LINE_BREAK = /[\r\n]/;

/**
 * One data cell, and one stop of the grid's single roving tab stop: arrow
 * keys move between cells, and Enter or Space expands the focused cell in
 * place. The full value, Copy value and Collapse then appear inside the cell
 * and the row grows; nothing covers the grid. A press expands a cell only
 * while part of its value is hidden, so a fully visible value stays plain,
 * selectable text. Hidden means cut by the display limit, or by the column as
 * TooltipText measures it: its width on a single line, and also the six-line
 * clamp when wrapped. A single line also collapses line breaks, so a
 * multi-line string never shows in full there. The tooltip is portaled so it
 * never lands inside the cell. The column's resize handle sits on the cell's
 * right border, expanded or not.
 */
function TableDataCell({
  value,
  columnName,
  columnType,
  rowNumber,
  gridRow,
  gridColumn,
  tabStop,
  onFocusCell,
  onNavigate,
  numeric,
  width,
  resizeHandle,
  wrap,
  alignTop,
  expanded,
  onExpand,
  onCollapse,
}: {
  value: unknown;
  columnName: string;
  /** The column's schema type, when the schema names one. */
  columnType: string | undefined;
  /** 1-based row number as shown in the grid's `#` column. */
  rowNumber: number;
  /** The cell's place among the records on screen, for keyboard movement. */
  gridRow: number;
  gridColumn: number;
  /** This cell holds the grid's one tab stop. */
  tabStop: boolean;
  /** Focus reached the cell or something inside it. */
  onFocusCell: () => void;
  /** A key the cell itself does not use, pressed on the cell. */
  onNavigate: (event: ReactKeyboardEvent<HTMLTableCellElement>) => void;
  numeric: boolean;
  /** The width chosen for the column; undefined keeps the automatic width. */
  width: number | undefined;
  /** The column's resize handle. It comes last, after the cell's content. */
  resizeHandle: ReactNode;
  /** Wrap the value onto up to six lines instead of truncating one line. */
  wrap: boolean;
  /** The row grows (wrapped, or it holds an expanded cell): align to the top. */
  alignTop: boolean;
  /** Show the full value inside the cell. */
  expanded: boolean;
  onExpand: () => void;
  onCollapse: () => void;
}) {
  const [overflow, setOverflow] = useState(false);
  const cellRef = useRef<HTMLTableCellElement | null>(null);
  const valueRef = useRef<HTMLDivElement | null>(null);
  // Where focus goes once this cell has expanded or collapsed. Set only by the
  // cell's own controls, so a sort or page change that collapses every cell
  // at once moves focus nowhere.
  const focusAfterToggle = useRef<"value" | "cell" | null>(null);
  const full = formatCellFull(value);
  const limit = wrap ? CELL_WRAP_DISPLAY_LIMIT : CELL_DISPLAY_LIMIT;
  const capped = full.length > limit;
  const display = capped ? `${full.slice(0, limit)}…` : full;
  const collapsedLines = !wrap && typeof value === "string" && LINE_BREAK.test(value);
  const truncated = capped || collapsedLines || overflow;
  const valueTypography = cn(
    numeric && "text-right tabular-nums",
    value !== null && typeof value === "object" && "font-mono text-xs",
    value === null && "italic text-foreground-muted",
  );

  // Expanding moves focus to the value. Collapsing removes the control the
  // person used, so focus would fall to the page: it returns to the cell,
  // which stays focusable whether or not its value is still cut.
  useLayoutEffect(() => {
    const target = focusAfterToggle.current;
    if (target === "value" && expanded) {
      focusAfterToggle.current = null;
      valueRef.current?.focus({ preventScroll: true });
    } else if (target === "cell" && !expanded) {
      focusAfterToggle.current = null;
      cellRef.current?.focus({ preventScroll: true });
    }
  }, [expanded]);

  function expand() {
    focusAfterToggle.current = "value";
    onExpand();
  }

  function collapse() {
    focusAfterToggle.current = "cell";
    onCollapse();
  }

  function handleKeyDown(event: ReactKeyboardEvent<HTMLTableCellElement>) {
    // Keys pressed inside an expanded cell belong to its value and buttons.
    if (event.target !== event.currentTarget) return;
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      // Any cell, not only a cut one: this is how the keyboard copies a value.
      if (expanded) valueRef.current?.focus({ preventScroll: true });
      else expand();
    } else if (event.key === "Escape" && expanded) {
      event.preventDefault();
      collapse();
    } else {
      onNavigate(event);
    }
  }

  return (
    // h-px gives the cell a specified height, so the min-h-full box can fill a
    // row made taller by another cell; without it the box keeps its own height.
    // Firefox resolves the percentage against that 1px instead: there the box
    // keeps its own height (h-full would shrink it below its text), so a press
    // on a cut cell is taken on the <td> itself, wherever it lands.
    <td
      ref={cellRef}
      data-wrap={wrap ? "true" : "false"}
      data-cell-row={gridRow}
      data-cell-column={gridColumn}
      tabIndex={tabStop ? 0 : -1}
      // Named by its value, as any table cell, so moving with the arrow keys
      // reads values. Its place and what Enter does are its description; as
      // its label they replaced the value until Enter expanded the cell.
      aria-description={`Row ${rowNumber}, ${columnName}. Press Enter to inspect full value.`}
      style={columnWidthStyle(width)}
      onFocus={onFocusCell}
      onKeyDown={handleKeyDown}
      onClick={() => {
        // A press inside an expanded cell selects or copies; it never collapses.
        if (truncated && !expanded) expand();
      }}
      className={cn(
        "relative h-px max-w-md border-b border-r border-border p-0 last:border-r-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        // In a row that grows, Firefox's box keeps its own height (see above),
        // so the cell itself must sit at the top, level with the row number.
        (alignTop || expanded) && "align-top",
        truncated && !expanded && "cursor-pointer",
      )}
    >
      {expanded ? (
        <>
          <TableCellExpanded
            ref={valueRef}
            value={value}
            columnName={columnName}
            columnType={columnType}
            rowNumber={rowNumber}
            onCollapse={collapse}
          />
          {/* Holds the column at the width of the collapsed text, so showing a
              value in a narrower shape (indented JSON, the lines of a note)
              never narrows its column. Never painted or announced. */}
          <div
            aria-hidden
            className={cn(
              "invisible h-0 overflow-hidden px-3",
              wrap ? "whitespace-pre" : "whitespace-nowrap",
              valueTypography,
            )}
          >
            {display}
          </div>
        </>
      ) : (
        // A growing row aligns to the top, and the vertical padding moves to
        // the box so a clamped text box ends at its last shown line: padding
        // inside it would expose the top of the next, hidden line.
        <div className={cn("flex min-h-full w-full text-start", alignTop ? "items-start py-2" : "items-center")}>
          <TooltipText
            tip={full}
            onOverflowChange={setOverflow}
            overflowAxis={wrap ? "both" : "x"}
            portal
            className={cn(
              "min-w-0 flex-1 px-3 text-foreground",
              // Wrapped: w-max still sizes the column from the value's single-line
              // width, as truncation does, and max-w-full wraps it inside that
              // column. Wrapping alone would let every column shrink to its minimum.
              wrap
                ? "w-max max-w-full line-clamp-6 whitespace-pre-wrap [overflow-wrap:anywhere]"
                : cn("block truncate whitespace-nowrap", !alignTop && "py-2"),
              valueTypography,
            )}
          >
            {display}
          </TooltipText>
          {display === "" && <span className="sr-only">Empty</span>}
        </div>
      )}
      {resizeHandle}
    </td>
  );
}

/**
 * A chosen width fixes the column at exactly that size: the inline styles
 * override the automatic sizing classes (the header's min-w-36, the cells'
 * max-w-md), and narrower content still truncates or wraps inside it.
 */
function columnWidthStyle(width: number | undefined): CSSProperties | undefined {
  return width === undefined ? undefined : { width, minWidth: width, maxWidth: width };
}

function formatCellFull(value: unknown): string {
  if (value === null || value === undefined) return "null";
  if (typeof value === "number" && !Number.isFinite(value)) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
