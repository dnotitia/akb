import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { VaultRefreshProvider } from "@/contexts/vault-refresh-context";
import { CurrentUserProvider } from "@/contexts/current-user-context";
import { ResourceLocationProvider } from "@/contexts/resource-location-context";
import { formatCellValue } from "@/lib/table-cell-value";
import TablePage from "@/pages/table";

vi.mock("@/lib/api", () => {
  class ApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  }
  class TableRowConflictError extends Error {}
  return {
    ApiError,
    TableRowConflictError,
    createPublication: vi.fn(),
    createPublicationSnapshot: vi.fn(),
    deletePublication: vi.fn(),
    deleteVaultTable: vi.fn(),
    deleteVaultTableRow: vi.fn(),
    getVaultInfo: vi.fn(),
    getVaultTableRow: vi.fn(),
    insertVaultTableRow: vi.fn(),
    listPublications: vi.fn(),
    listVaultTableRows: vi.fn(),
    listVaultTables: vi.fn(),
    previewTablePublicationQuery: vi.fn(),
    updateVaultTableRow: vi.fn(),
  };
});

import { getVaultInfo, listVaultTableRows, listVaultTables } from "@/lib/api";

const vaultInfoMock = getVaultInfo as unknown as ReturnType<typeof vi.fn>;
const listTablesMock = listVaultTables as unknown as ReturnType<typeof vi.fn>;
const listRowsMock = listVaultTableRows as unknown as ReturnType<typeof vi.fn>;

const rowId = "6ab163e8-6ea4-4d20-8765-bf912716384c";
const secondRowId = "7bc274f9-7fb5-4e31-9876-c0a23827495d";
// Longer than the grid's 120-character display limit.
const notes =
  "Root cause: the gateway retried every failed request until the connection pool was exhausted, " +
  "so new sessions queued behind stale ones and the health check timed out before failover began.";
const CAPPED = `${notes.slice(0, 120)}…`;
// Longer than the 600-character display limit of wrapped cells.
const longNotes = [notes, notes, notes, notes].join(" ");
const steps = "Drain the gateway\nRotate the pool\n\nConfirm recovery";
// Its one-line JSON is longer than the 120-character display limit.
const metadata = {
  service: "gateway",
  regions: ["ap-northeast-2", "us-east-1"],
  runbook: "https://example.com/runbooks/gateway-certificate-rotation",
};
const reader = { role: "reader", is_archived: false, is_external_git: false };
const writer = { role: "writer", is_archived: false, is_external_git: false };
const WRAP_TEXT_KEY = "akb.tableWrapText";

function firstRow(overrides: Record<string, unknown> = {}) {
  return {
    id: rowId,
    title: "API outage",
    notes,
    steps,
    metadata,
    owner: null,
    created_at: "2026-08-31T04:45:00Z",
    updated_at: "2026-09-01T04:45:00Z",
    ...overrides,
  };
}

function rowsResponse(overrides: Record<string, unknown> = {}, extraRows: Record<string, unknown>[] = []) {
  return {
    kind: "table_query",
    columns: ["id", "title", "notes", "steps", "metadata", "owner", "created_at"],
    items: [firstRow(overrides), ...extraRows],
    total: 1 + extraRows.length,
  };
}

function renderTable() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: 0 } },
  });
  const content = (revision = 0, checking = false) => (
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={["/vault/ops/table/incidents"]}>
        <VaultRefreshProvider refetchVaults={vi.fn()} refetchTree={vi.fn()}>
          <CurrentUserProvider user={null} revision={revision} checking={checking}>
            <ResourceLocationProvider identity="test-account" revision={revision} checking={checking}>
              <Routes>
                <Route path="/vault/:name/table/:table" element={<TablePage />} />
              </Routes>
            </ResourceLocationProvider>
          </CurrentUserProvider>
        </VaultRefreshProvider>
      </MemoryRouter>
    </QueryClientProvider>
  );
  const view = render(content());
  return {
    ...view,
    beginAccessCheck: () => view.rerender(content(0, true)),
    reverifyAccess: () => view.rerender(content(1)),
  };
}

/** The grid has rendered its first row. */
async function gridReady() {
  await screen.findByText("API outage");
}

/** How the grid describes a data cell, by its column and 1-based row number. Its name is its value. */
function cellDescription(columnName: string, rowNumber = 1) {
  return `Row ${rowNumber}, ${columnName}. Press Enter to inspect full value.`;
}

/**
 * A data cell: the <td> that holds the grid's roving tab stop when focused,
 * found by its description. ByRole's `description` option does not read
 * `aria-description` in this version of Testing Library, so the attribute is
 * matched; the jest-dom matchers do read it.
 */
function cell(columnName: string, rowNumber = 1) {
  const description = cellDescription(columnName, rowNumber);
  const found = dataCells().filter((candidate) => candidate.getAttribute("aria-description") === description);
  if (found.length !== 1) throw new Error(`${found.length} data cells are described as "${description}"`);
  return found[0];
}

function findCell(columnName: string, rowNumber = 1) {
  return waitFor(() => cell(columnName, rowNumber));
}

/** The expanded value region of a cell. */
function valueRegion(columnName: string, rowNumber = 1) {
  return screen.getByRole("region", { name: `${columnName}, row ${rowNumber}` });
}

function queryValueRegion(columnName: string, rowNumber = 1) {
  return screen.queryByRole("region", { name: `${columnName}, row ${rowNumber}` });
}

/** The grid's data cells; the row number and row actions cells have no data-wrap. */
function dataCells(row?: HTMLElement) {
  return (row ? within(row) : screen)
    .getAllByRole("cell")
    .filter((candidate) => candidate.hasAttribute("data-wrap"));
}

/** A collapsed cell's content box, the plain container around its text. */
function cellBox(td: HTMLElement) {
  return td.firstElementChild as HTMLElement;
}

/** The data cell whose text starts with `text`. */
function cellWithText(text: string) {
  const found = dataCells().find((candidate) => candidate.textContent?.startsWith(text));
  if (!found) throw new Error(`No data cell starts with ${text}`);
  return found;
}

/** Row `n` of the grid body (1-based). */
function bodyRow(n: number) {
  return screen.getAllByRole("row")[n];
}

/**
 * jsdom has no layout, so every element measures 0×0. Report the element
 * whose text is `text` with the given sizes; everything else keeps 0.
 */
function stubMeasuredText(text: string, sizes: Record<string, number>) {
  const originals = Object.keys(sizes).map(
    (name) => [name, Object.getOwnPropertyDescriptor(HTMLElement.prototype, name)] as const,
  );
  for (const [name, size] of Object.entries(sizes)) {
    Object.defineProperty(HTMLElement.prototype, name, {
      configurable: true,
      get(this: HTMLElement) {
        return this.textContent === text ? size : 0;
      },
    });
  }
  return () => {
    for (const [name, descriptor] of originals) {
      if (descriptor) Object.defineProperty(HTMLElement.prototype, name, descriptor);
      else Reflect.deleteProperty(HTMLElement.prototype, name);
    }
  };
}

/** Text wider than its box, as a single truncated line leaves it. */
function stubOverflowingText(text: string) {
  return stubMeasuredText(text, { scrollWidth: 320, clientWidth: 120 });
}

/** Text taller than its box, as a line clamp leaves it. */
function stubClampedText(text: string) {
  return stubMeasuredText(text, { scrollHeight: 120, clientHeight: 40 });
}

function stubClipboard() {
  const writeText = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
  return writeText;
}

/** Every element that takes the focus while `action` runs, in order. */
async function focusedDuring(action: () => Promise<void>) {
  const focused: Element[] = [];
  const record = (event: FocusEvent) => focused.push(event.target as Element);
  document.addEventListener("focusin", record);
  try {
    await action();
  } finally {
    document.removeEventListener("focusin", record);
  }
  return focused;
}

/** The two ways a person collapses an expanded cell, with the value region focused. */
const COLLAPSE_WITH: [string, (user: ReturnType<typeof userEvent.setup>) => Promise<void>][] = [
  ["Escape", (user) => user.keyboard("{Escape}")],
  ["the Collapse button", (user) => user.click(screen.getByRole("button", { name: "Collapse" }))],
];

const clipboardDescriptor = Object.getOwnPropertyDescriptor(navigator, "clipboard");

beforeEach(() => {
  localStorage.removeItem(WRAP_TEXT_KEY);
  vaultInfoMock.mockReset();
  listTablesMock.mockReset();
  listRowsMock.mockReset();
  vaultInfoMock.mockResolvedValue(reader);
  listTablesMock.mockResolvedValue({
    items: [{
      name: "incidents",
      collection: "operations",
      description: "Operational incidents",
      row_count: 1,
      columns: [
        { name: "title", type: "text", required: true },
        { name: "notes", type: "text" },
        { name: "steps", type: "text" },
        { name: "metadata", type: "jsonb" },
        { name: "owner", type: "text" },
      ],
    }],
  });
  listRowsMock.mockResolvedValue(rowsResponse());
});

afterEach(() => {
  if (clipboardDescriptor) Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
  else Reflect.deleteProperty(navigator, "clipboard");
});

describe("table cell expansion", () => {
  it("expands a cell cut by the display limit in place, without a dialog", async () => {
    const user = userEvent.setup();
    renderTable();
    const td = await findCell("notes");
    expect(td).toHaveTextContent(CAPPED);
    expect(td).toHaveClass("cursor-pointer");
    expect(td).not.toHaveAttribute("aria-haspopup");
    expect(within(td).queryByRole("button")).not.toBeInTheDocument();
    const row = td.closest("tr")!;

    await user.click(within(td).getByText(CAPPED));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(within(td).getByRole("button", { name: "Collapse" })).toHaveAttribute("aria-expanded", "true");
    expect(td).not.toHaveClass("cursor-pointer");
    const region = within(row).getByRole("region", { name: "notes, row 1" });
    expect(td).toContainElement(region);
    expect(region.textContent).toBe(notes);
    expect(region).toHaveFocus();
    expect(td).toHaveClass("align-top");
  });

  it("shows an object as indented JSON and a string with its line breaks", async () => {
    const user = userEvent.setup();
    renderTable();
    await user.click(await findCell("metadata"));

    const json = valueRegion("metadata");
    expect(json.querySelector("pre")?.textContent).toBe(
      [
        "{",
        '  "service": "gateway",',
        '  "regions": [',
        '    "ap-northeast-2",',
        '    "us-east-1"',
        "  ],",
        '  "runbook": "https://example.com/runbooks/gateway-certificate-rotation"',
        "}",
      ].join("\n"),
    );
    expect(json.textContent).toBe(formatCellValue(metadata).text);

    await user.click(cell("steps"));
    const text = valueRegion("steps").firstElementChild;
    expect(text?.textContent).toBe(steps);
    expect(text).toHaveClass("whitespace-pre-wrap");
  });

  it("indents a jsonb value that the rows API returns as JSON text", async () => {
    // The rows endpoint serializes a json/jsonb column's value to its JSON text.
    listRowsMock.mockResolvedValue(rowsResponse({ metadata: JSON.stringify(metadata) }));
    const user = userEvent.setup();
    renderTable();
    await user.click(await findCell("metadata"));

    expect(valueRegion("metadata").querySelector("pre")?.textContent).toBe(formatCellValue(metadata).text);
  });

  it("keeps an expanded cell open across a refresh and shows its current value", async () => {
    const user = userEvent.setup();
    const writeText = stubClipboard();
    renderTable();
    await user.click(await findCell("notes"));
    const region = valueRegion("notes");

    listRowsMock.mockResolvedValue(rowsResponse({ notes: null }));
    await user.click(screen.getByRole("button", { name: "Refresh records" }));
    const marker = await within(region).findByText("null");
    expect(marker).toHaveClass("italic", "text-foreground-muted");
    expect(valueRegion("notes")).toBe(region);

    listRowsMock.mockResolvedValue(rowsResponse({ notes: "" }));
    await user.click(screen.getByRole("button", { name: "Refresh records" }));
    expect(await within(region).findByText("Empty string")).toHaveClass("italic", "text-foreground-muted");

    // The label is not the value: an empty string copies as "".
    await user.click(within(region.closest("td")!).getByRole("button", { name: "Copy value" }));
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith("");
  });

  it("copies the full value, not the truncated text", async () => {
    const user = userEvent.setup();
    // After setup(): user-event installs its own clipboard stub there.
    const writeText = stubClipboard();
    renderTable();

    await user.click(await findCell("notes"));
    const notesCell = valueRegion("notes").closest("td")!;
    await user.click(within(notesCell).getByRole("button", { name: "Copy value" }));
    expect(writeText).toHaveBeenLastCalledWith(notes);
    expect(await within(notesCell).findByRole("button", { name: "Copy value: copied" })).toBeInTheDocument();
    // Copying keeps the cell open.
    expect(valueRegion("notes")).toBeInTheDocument();

    await user.click(cell("metadata"));
    const metadataCell = valueRegion("metadata").closest("td")!;
    await user.click(within(metadataCell).getByRole("button", { name: "Copy value" }));
    expect(writeText).toHaveBeenLastCalledWith(JSON.stringify(metadata, null, 2));
  });

  it("lets a reader without row permissions expand a cell", async () => {
    const user = userEvent.setup();
    renderTable();
    await user.click(await findCell("notes"));

    expect(screen.queryByRole("button", { name: "Actions for row 1" })).not.toBeInTheDocument();
    expect(valueRegion("notes")).toHaveTextContent(notes);
  });

  it("gives the grid one roving tab stop, and expands and collapses from the keyboard", async () => {
    const user = userEvent.setup();
    const { container } = renderTable();
    await gridReady();
    const first = cell("id");
    const expectTabStop = (expected: HTMLElement) => {
      const stops = container.querySelectorAll('[data-cell-row][tabindex="0"]');
      expect(stops).toHaveLength(1);
      expect(stops[0]).toBe(expected);
    };
    expectTabStop(first);

    // From the last column header's last control, its resize separator, Tab
    // reaches that one cell and leaves the grid's other cells to the arrow keys.
    screen.getByRole("separator", { name: "Resize created_at column" }).focus();
    await user.tab();
    expect(first).toHaveFocus();
    await user.keyboard("{ArrowRight}{ArrowRight}");
    const notesCell = cell("notes");
    expect(notesCell).toHaveFocus();
    expectTabStop(notesCell);

    await user.keyboard("{Enter}");
    expect(valueRegion("notes")).toHaveFocus();
    expect(valueRegion("notes")).toHaveAttribute("tabindex", "0");
    // Arrow keys inside the value scroll it; they do not move between cells.
    await user.keyboard("{ArrowRight}{ArrowDown}");
    expect(valueRegion("notes")).toHaveFocus();
    expectTabStop(notesCell);

    await user.keyboard("{Escape}");
    expect(queryValueRegion("notes")).not.toBeInTheDocument();
    expect(notesCell).toHaveFocus();

    await user.keyboard(" ");
    expect(valueRegion("notes")).toHaveFocus();
  });

  it("expands a fully visible value from the keyboard too, so the keyboard can copy it", async () => {
    const user = userEvent.setup();
    const writeText = stubClipboard();
    renderTable();
    await gridReady();
    const title = cell("title");
    expect(title).not.toHaveClass("cursor-pointer");
    title.focus();

    await user.keyboard("{Enter}");
    expect(valueRegion("title")).toHaveFocus();
    expect(valueRegion("title")).toHaveTextContent("API outage");
    await user.tab();
    expect(within(title).getByRole("button", { name: "Copy value" })).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(writeText).toHaveBeenLastCalledWith("API outage");

    await user.keyboard("{Escape}");
    expect(queryValueRegion("title")).not.toBeInTheDocument();
    expect(title).toHaveFocus();
  });

  it("collapses an expanded cell from Escape on the cell itself, and Enter there returns to its value", async () => {
    const user = userEvent.setup();
    renderTable();
    const td = await findCell("notes");
    await user.click(td);
    td.focus();

    await user.keyboard("{Enter}");
    expect(valueRegion("notes")).toHaveFocus();
    td.focus();
    await user.keyboard("{Escape}");
    expect(queryValueRegion("notes")).not.toBeInTheDocument();
    expect(td).toHaveFocus();
  });

  it("collapses from the Collapse button and returns focus to the cell", async () => {
    const user = userEvent.setup();
    renderTable();
    const td = await findCell("notes");
    await user.click(td);

    await user.click(within(td).getByRole("button", { name: "Collapse" }));

    expect(queryValueRegion("notes")).not.toBeInTheDocument();
    expect(td).toHaveFocus();
    expect(td).toHaveTextContent(CAPPED);
  });

  it("returns focus to the cell even when its collapsed value no longer hides anything", async () => {
    const user = userEvent.setup();
    renderTable();
    const td = await findCell("notes");
    await user.click(td);
    const region = valueRegion("notes");
    listRowsMock.mockResolvedValue(rowsResponse({ notes: "Pool exhausted" }));
    await user.click(screen.getByRole("button", { name: "Refresh records" }));
    await waitFor(() => expect(region).toHaveTextContent("Pool exhausted"));

    await user.click(within(td).getByRole("button", { name: "Collapse" }));

    expect(td).toHaveFocus();
    expect(td).toHaveTextContent("Pool exhausted");
    expect(td).not.toHaveClass("cursor-pointer");
  });

  it("keeps several cells open and top-aligns only the rows that hold one", async () => {
    vaultInfoMock.mockResolvedValue(writer);
    listRowsMock.mockResolvedValue(rowsResponse({}, [
      firstRow({ id: secondRowId, title: "Disk pressure", steps: "Resize the volume", metadata: { service: "db" } }),
    ]));
    const user = userEvent.setup();
    renderTable();
    await screen.findByRole("button", { name: "Actions for row 2" });

    await user.click(cell("notes", 1));
    await user.click(cell("steps", 1));
    expect(valueRegion("notes")).toHaveTextContent(notes);
    expect(valueRegion("steps").textContent).toBe(steps);

    // Row 1 holds expanded cells: its other cells align to the top, as wrapped rows do.
    const [rowNumber] = within(bodyRow(1)).getAllByRole("cell");
    expect(rowNumber).toHaveClass("align-top", "leading-5");
    expect(screen.getByRole("button", { name: "Actions for row 1" }).closest("td"))
      .toHaveClass("align-top", "pt-0.5", "pb-1.5");
    const collapsed = dataCells(bodyRow(1)).filter((candidate) => !within(candidate).queryByRole("region"));
    expect(collapsed).toHaveLength(5);
    for (const candidate of collapsed) {
      // The cell too: Firefox does not stretch the box to a taller row.
      expect(candidate).toHaveClass("align-top");
      expect(cellBox(candidate)).toHaveClass("items-start", "py-2");
      expect(cellBox(candidate)).not.toHaveClass("items-center");
    }
    for (const columnName of ["notes", "steps"]) {
      expect(valueRegion(columnName).closest("td")).toHaveClass("align-top");
    }

    // Row 2 holds none and keeps its single-line, centered layout.
    const [secondRowNumber] = within(bodyRow(2)).getAllByRole("cell");
    expect(secondRowNumber).not.toHaveClass("align-top");
    expect(screen.getByRole("button", { name: "Actions for row 2" }).closest("td"))
      .toHaveClass("py-1");
    for (const candidate of dataCells(bodyRow(2))) {
      expect(candidate).not.toHaveClass("align-top");
      expect(cellBox(candidate)).toHaveClass("items-center");
      expect(cellBox(candidate)).not.toHaveClass("items-start");
    }

    // A third cell, in another row.
    await user.click(cell("notes", 2));
    expect(valueRegion("notes", 2)).toHaveTextContent(notes);
    expect(valueRegion("notes", 1)).toBeInTheDocument();
    expect(valueRegion("steps", 1)).toBeInTheDocument();
    expect(secondRowNumber).toHaveClass("align-top");
  });

  it("does not collapse when the expanded value is clicked or double-clicked", async () => {
    const user = userEvent.setup();
    renderTable();
    const td = await findCell("notes");
    await user.click(td);
    const region = valueRegion("notes");

    await user.click(region);
    await user.dblClick(region.firstElementChild!);

    expect(valueRegion("notes")).toBe(region);
    expect(td).toContainElement(region);
  });

  it("collapses every expanded cell when the sort changes, leaving the focus where it is", async () => {
    const user = userEvent.setup();
    renderTable();
    await user.click(await findCell("notes"));
    await user.click(cell("steps"));
    expect(valueRegion("notes")).toBeInTheDocument();

    const sortTitle = screen.getByRole("button", { name: /^Sort by title/ });
    await user.click(sortTitle);

    expect(queryValueRegion("notes")).not.toBeInTheDocument();
    expect(queryValueRegion("steps")).not.toBeInTheDocument();
    expect(cell("notes")).toHaveTextContent(CAPPED);
    expect(sortTitle).toHaveFocus();
    await waitFor(() => expect(listRowsMock).toHaveBeenLastCalledWith(
      "ops",
      "incidents",
      expect.objectContaining({ order: "title.asc,id.asc" }),
    ));
  });

  it("collapses every expanded cell when the page changes", async () => {
    // One more record than a page holds, so the next page exists.
    const more = Array.from({ length: 50 }, (_, index) => firstRow({
      id: `${secondRowId.slice(0, -2)}${String(index).padStart(2, "0")}`,
      title: `Incident ${index}`,
    }));
    listRowsMock.mockResolvedValue(rowsResponse({}, more));
    const user = userEvent.setup();
    renderTable();
    await user.click(await findCell("notes"));
    expect(valueRegion("notes")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Next page" }));

    expect(queryValueRegion("notes")).not.toBeInTheDocument();
    await waitFor(() => expect(listRowsMock.mock.lastCall?.[2]?.offset).toBe(50));
    expect(await findCell("notes", 51)).toHaveTextContent(CAPPED);
    expect(screen.queryByRole("region", { name: /^notes, row/ })).not.toBeInTheDocument();
  });

  it("keeps expanded cells open while access is verified again", async () => {
    const user = userEvent.setup();
    const { beginAccessCheck, reverifyAccess } = renderTable();
    await user.click(await findCell("notes"));
    const region = valueRegion("notes");

    // The records stay on screen while access is verified again, and so do
    // the cells opened among them.
    beginAccessCheck();
    expect(valueRegion("notes")).toBe(region);
    reverifyAccess();
    await waitFor(() => expect(listRowsMock.mock.calls.length).toBeGreaterThan(1));
    expect(valueRegion("notes")).toHaveTextContent(notes);
  });

  it("hides the expanded cell's width-holding copy from assistive technology", async () => {
    const user = userEvent.setup();
    renderTable();
    const td = await findCell("notes");
    await user.click(td);

    // The collapsed text stays in the cell only to hold the column's width.
    const holder = within(td).getByText(CAPPED);
    expect(holder).toHaveAttribute("aria-hidden", "true");
    expect(holder).toHaveClass("invisible");
    expect(valueRegion("notes")).not.toContainElement(holder);
    expect(valueRegion("notes").textContent).toBe(notes);
  });

  it("names a cell by its value and describes its place and what Enter does", async () => {
    renderTable();
    await gridReady();
    // A screen reader moving with the arrow keys reads the value first; the
    // cell used to be labelled with its place, which replaced the value.
    const title = cell("title");
    expect(title).not.toHaveAttribute("aria-label");
    expect(title).toHaveAccessibleName("API outage");
    expect(title).toHaveAccessibleDescription(cellDescription("title"));
    expect(cell("notes")).toHaveAccessibleName(CAPPED);
  });

  it("leaves a fully visible value as plain text that a press does not expand", async () => {
    const user = userEvent.setup();
    renderTable();
    await gridReady();
    const title = cellWithText("API outage");
    expect(within(title).queryByRole("button")).not.toBeInTheDocument();
    expect(cellBox(title).tagName).toBe("DIV");
    expect(title).not.toHaveClass("cursor-pointer");
    // Reached by the arrow keys, but not a tab stop of its own.
    expect(title).toHaveAttribute("tabindex", "-1");

    await user.click(within(title).getByText("API outage"));

    expect(screen.queryByRole("region", { name: /, row 1$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Collapse" })).not.toBeInTheDocument();
  });

  it("marks an empty cell for assistive technology without making a press expand it", async () => {
    listRowsMock.mockResolvedValue({
      kind: "table_query",
      columns: ["id", "title"],
      items: [{ id: rowId, title: "", updated_at: "2026-09-01T04:45:00Z" }],
      total: 1,
    });
    renderTable();
    await screen.findByText(rowId);
    const [, empty] = dataCells();
    expect(empty).toHaveTextContent("Empty");
    expect(empty).toHaveAccessibleName("Empty");
    expect(within(empty).getByText("Empty")).toHaveClass("sr-only");
    expect(within(empty).queryByRole("button")).not.toBeInTheDocument();
    expect(empty).not.toHaveClass("cursor-pointer");
  });

  it("does not expand anything from the row number column", async () => {
    vaultInfoMock.mockResolvedValue(writer);
    const user = userEvent.setup();
    renderTable();
    await screen.findByRole("button", { name: "Actions for row 1" });
    const [rowNumber] = within(bodyRow(1)).getAllByRole("cell");
    expect(rowNumber).toHaveTextContent("1");
    expect(within(rowNumber).queryByRole("button")).not.toBeInTheDocument();
    expect(rowNumber).not.toHaveAttribute("tabindex");

    await user.click(rowNumber);
    expect(screen.queryByRole("region", { name: /, row 1$/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("lets a press expand a cell once its text overflows the column", async () => {
    const restore = stubOverflowingText("API outage");
    try {
      const user = userEvent.setup();
      renderTable();
      await gridReady();
      const title = cell("title");
      await waitFor(() => expect(title).toHaveClass("cursor-pointer"));
      expect(cellWithText("6ab163e8")).not.toHaveClass("cursor-pointer");

      // The hover tooltip still appears, outside the cell, whose name stays
      // its value.
      await user.hover(within(title).getByText("API outage"));
      const tooltip = await screen.findByRole("tooltip");
      expect(tooltip).toHaveTextContent("API outage");
      expect(title).not.toContainElement(tooltip);
      expect(title).toHaveAccessibleName("API outage");

      await user.click(title);
      expect(valueRegion("title")).toHaveFocus();
    } finally {
      restore();
    }
  });

  // Nothing measures an expanded cell's text, so by the time it collapses the
  // last measurement can be out of date. Focus returns to the cell either way.
  it.each(COLLAPSE_WITH)(
    "after %s, returns focus to the cell and measures its collapsed text again",
    async (_how, collapse) => {
      let restore = stubOverflowingText("API outage");
      try {
        const user = userEvent.setup();
        renderTable();
        await gridReady();
        const title = cell("title");
        await waitFor(() => expect(title).toHaveClass("cursor-pointer"));

        // Still cut by its column.
        await user.click(title);
        expect(valueRegion("title")).toHaveFocus();
        await collapse(user);
        expect(title).toHaveFocus();
        await waitFor(() => expect(title).toHaveClass("cursor-pointer"));

        // The column was widened while the cell was open, so the title now
        // fits: focus still returns to the cell, never to the page, and a
        // press no longer expands it.
        await user.click(title);
        expect(valueRegion("title")).toHaveFocus();
        restore();
        restore = () => {};
        const focused = await focusedDuring(() => collapse(user));
        expect(title).toHaveFocus();
        expect(focused.at(-1)).toBe(title);
        expect(document.activeElement).not.toBe(document.body);
        await waitFor(() => expect(title).not.toHaveClass("cursor-pointer"));
        await user.click(title);
        expect(queryValueRegion("title")).not.toBeInTheDocument();
      } finally {
        restore();
      }
    },
  );

  it("expands a cut cell from a press anywhere in it, also where its box does not reach", async () => {
    const user = userEvent.setup();
    renderTable();
    const td = await findCell("notes");
    // The box fills the cell through min-height; Firefox resolves a height of
    // 100% against the cell's 1px instead, and would shrink it below its text.
    for (const candidate of dataCells()) {
      expect(candidate).toHaveClass("h-px");
      expect(cellBox(candidate)).toHaveClass("min-h-full");
      expect(cellBox(candidate)).not.toHaveClass("h-full");
    }

    // Where the box ends short of the cell, the press lands on the <td> itself.
    expect(td).toHaveClass("cursor-pointer");
    await user.click(td);
    expect(valueRegion("notes")).toHaveFocus();
    expect(td).toContainElement(valueRegion("notes"));
    // An expanded cell's own <td> does not collapse it.
    await user.click(td);
    expect(valueRegion("notes")).toBeInTheDocument();

    // A press on a cut cell's resize handle never expands it.
    const stepsTd = cell("steps");
    await user.click(stepsTd.querySelector<HTMLElement>('[data-slot="table-column-resize-handle"]')!);
    expect(queryValueRegion("steps")).not.toBeInTheDocument();

    // A fully visible cell's own <td> stays plain.
    const title = cellWithText("API outage");
    expect(title).not.toHaveClass("cursor-pointer");
    await user.click(title);
    expect(queryValueRegion("title")).not.toBeInTheDocument();
  });

  it("treats a short multi-line string as partly hidden, since one line hides its breaks", async () => {
    const user = userEvent.setup();
    renderTable();
    const multiLine = await findCell("steps");
    expect(steps.length).toBeLessThan(120);
    expect(multiLine).toHaveTextContent("Drain the gateway Rotate the pool Confirm recovery");
    expect(multiLine).toHaveClass("cursor-pointer");

    await user.click(multiLine);
    expect(valueRegion("steps").firstElementChild?.textContent).toBe(steps);
  });
});

describe("table wrap text", () => {
  function wrapToggle() {
    return screen.getByRole("button", { name: "Wrap text" });
  }

  // The classes that produce each mode, beyond the data-wrap marker: wrapped
  // values keep their line breaks and stop at six top-aligned lines; single
  // lines are truncated and vertically centered.
  const WRAPPED = { value: ["whitespace-pre-wrap", "line-clamp-6"], box: ["items-start"] };
  const SINGLE_LINE = { value: ["truncate", "whitespace-nowrap"], box: ["items-center"] };

  function expectCellWrapped(td: HTMLElement, wrapped: boolean) {
    expect(td).toHaveAttribute("data-wrap", String(wrapped));
    const box = cellBox(td);
    // The value span comes first; the sr-only labels follow it.
    const value = box.firstElementChild;
    const [mode, other] = wrapped ? [WRAPPED, SINGLE_LINE] : [SINGLE_LINE, WRAPPED];
    expect(value).toHaveClass(...mode.value);
    expect(box).toHaveClass(...mode.box);
    for (const name of other.value) expect(value).not.toHaveClass(name);
    for (const name of other.box) expect(box).not.toHaveClass(name);
  }

  function expectCellsWrapped(wrapped: boolean) {
    const cells = dataCells();
    expect(cells).toHaveLength(7);
    for (const candidate of cells) expectCellWrapped(candidate, wrapped);
  }

  /**
   * The header row, the row number and the row actions stay in place while
   * the grid scrolls, in either mode. Wrapped rows grow, so the row number
   * and the actions move to the top of the row.
   */
  function expectStickyFrame(wrapped: boolean) {
    const headers = screen.getAllByRole("columnheader");
    // #, the seven columns, and the row actions.
    expect(headers).toHaveLength(9);
    for (const header of headers) expect(header).toHaveClass("sticky", "top-0");
    const [rowNumber] = within(bodyRow(1)).getAllByRole("cell");
    const rowActions = screen.getByRole("button", { name: "Actions for row 1" }).closest("td");
    expect(rowNumber).toHaveClass("sticky", "left-0");
    expect(rowActions).toHaveClass("sticky", "right-0");
    for (const frameCell of [rowNumber, rowActions]) {
      if (wrapped) expect(frameCell).toHaveClass("align-top");
      else expect(frameCell).not.toHaveClass("align-top");
    }
  }

  it("is off by default, so cells keep a single line", async () => {
    renderTable();
    await gridReady();
    expect(wrapToggle()).toHaveAttribute("aria-pressed", "false");
    expectCellsWrapped(false);
  });

  it("wraps the cells when turned on, saves the choice, and restores single lines when off", async () => {
    const user = userEvent.setup();
    renderTable();
    await gridReady();

    await user.click(wrapToggle());
    expect(wrapToggle()).toHaveAttribute("aria-pressed", "true");
    expectCellsWrapped(true);
    expect(localStorage.getItem(WRAP_TEXT_KEY)).toBe("true");
    // The 600-character limit applies now, so the whole note shows, as plain text.
    const notesCell = cellWithText("Root cause:");
    expect(notesCell).toHaveTextContent(notes);
    expect(notesCell).not.toHaveClass("cursor-pointer");

    await user.click(wrapToggle());
    expect(wrapToggle()).toHaveAttribute("aria-pressed", "false");
    expectCellsWrapped(false);
    expect(localStorage.getItem(WRAP_TEXT_KEY)).toBe("false");
    expect(cell("notes")).toHaveTextContent(CAPPED);
    expect(cell("notes")).toHaveClass("cursor-pointer");
  });

  it("keeps the header, row number and row actions sticky in both modes", async () => {
    vaultInfoMock.mockResolvedValue(writer);
    const user = userEvent.setup();
    renderTable();
    await screen.findByRole("button", { name: "Actions for row 1" });
    expectStickyFrame(false);

    await user.click(wrapToggle());
    expectStickyFrame(true);

    await user.click(wrapToggle());
    expectStickyFrame(false);
  });

  it("restores the saved choice when the page mounts again", async () => {
    const user = userEvent.setup();
    const first = renderTable();
    await user.click(await screen.findByRole("button", { name: "Wrap text" }));
    first.unmount();

    renderTable();
    expect(await screen.findByRole("button", { name: "Wrap text" })).toHaveAttribute("aria-pressed", "true");
    expectCellsWrapped(true);
  });

  it("falls back to single lines without crashing when storage is unavailable", async () => {
    const getItem = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("Blocked");
    });
    const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("Blocked");
    });
    try {
      const user = userEvent.setup();
      renderTable();
      const toggle = await screen.findByRole("button", { name: "Wrap text" });
      expect(getItem).toHaveBeenCalledWith(WRAP_TEXT_KEY);
      expect(toggle).toHaveAttribute("aria-pressed", "false");
      expectCellsWrapped(false);

      // Saving fails quietly; the choice still applies to the open page.
      await user.click(toggle);
      expect(setItem).toHaveBeenCalledWith(WRAP_TEXT_KEY, "true");
      expect(toggle).toHaveAttribute("aria-pressed", "true");
      expectCellsWrapped(true);
    } finally {
      getItem.mockRestore();
      setItem.mockRestore();
    }
  });

  it("expands a wrapped cell with the full value, not clamped", async () => {
    listRowsMock.mockResolvedValue(rowsResponse({ notes: longNotes }));
    const user = userEvent.setup();
    renderTable();
    await gridReady();
    await user.click(wrapToggle());

    const td = cell("notes");
    expectCellWrapped(td, true);
    await user.click(td);

    const region = valueRegion("notes");
    expect(region.textContent).toBe(longNotes);
    expect(region.closest("td")).toHaveAttribute("data-wrap", "true");
    expect(region.querySelector(".line-clamp-6")).toBeNull();
    expect(region.firstElementChild).toHaveClass("whitespace-pre-wrap");
  });

  it("lets a press expand a wrapped cell only while part of its value is hidden", async () => {
    listRowsMock.mockResolvedValue(rowsResponse({ notes: longNotes }));
    const restore = stubClampedText("API outage");
    try {
      const user = userEvent.setup();
      renderTable();
      await gridReady();
      // A single line measures only the width, so the title still fits there.
      expect(cellWithText("API outage")).not.toHaveClass("cursor-pointer");

      await user.click(wrapToggle());
      // Cut by the 600-character limit.
      const capped = cell("notes");
      expect(capped).toHaveClass("cursor-pointer");
      expect(capped).toHaveTextContent(`${longNotes.slice(0, 600)}…`);
      // Taller than its six-line clamp.
      await waitFor(() => expect(cell("title")).toHaveClass("cursor-pointer"));
      // Short values show in full, line breaks included, as plain text.
      for (const text of ["Drain the gateway", "null"]) {
        expect(cellWithText(text)).not.toHaveClass("cursor-pointer");
      }
    } finally {
      restore();
    }
  });
});
