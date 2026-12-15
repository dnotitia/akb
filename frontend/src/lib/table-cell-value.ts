export type TableCellValueKind = "json" | "text" | "number" | "boolean" | "null";

export interface TableCellValueText {
  /** The complete value as text: what an expanded table cell shows and copies. */
  text: string;
  kind: TableCellValueKind;
}

/** Column types whose values the server stores as JSON. */
const JSON_COLUMN_TYPES = new Set(["json", "jsonb"]);

/**
 * The full, untruncated text of a table cell value. The grid keeps its own
 * compact single-line rendering; this is the long form for reading and
 * copying: objects and arrays as indented JSON, strings exactly as stored.
 *
 * The rows API returns a `json` / `jsonb` column's value as its JSON text, so
 * for such a column a string that holds an object or an array is indented as
 * well. Any other string, and a JSON scalar, is shown exactly as stored.
 */
export function formatCellValue(value: unknown, columnType?: string): TableCellValueText {
  if (value === null || value === undefined) return { text: "null", kind: "null" };
  if (typeof value === "object") return { text: JSON.stringify(value, null, 2), kind: "json" };
  if (typeof value === "string" && columnType !== undefined && JSON_COLUMN_TYPES.has(columnType.toLowerCase())) {
    const container = parseJsonContainer(value);
    if (container !== undefined) return { text: JSON.stringify(container, null, 2), kind: "json" };
  }
  if (typeof value === "number") {
    return { text: Number.isFinite(value) ? String(value) : "—", kind: "number" };
  }
  if (typeof value === "boolean") return { text: String(value), kind: "boolean" };
  return { text: String(value), kind: "text" };
}

/** The object or array a JSON text encodes, or undefined for anything else. */
function parseJsonContainer(text: string): object | undefined {
  const first = text.trimStart()[0];
  if (first !== "{" && first !== "[") return undefined;
  try {
    const parsed: unknown = JSON.parse(text);
    return typeof parsed === "object" && parsed !== null ? parsed : undefined;
  } catch {
    return undefined;
  }
}
