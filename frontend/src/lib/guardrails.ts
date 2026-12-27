// Presentation-only: reads guardrail outcomes that the backend has ALREADY returned inside
// tool traces (error codes, per-dish safety flags, preview budget fields). Nothing here
// decides or enforces anything; the backend remains the only enforcement point.
import { formatINR, type ToolTrace } from "./types.ts";

export type GuardrailKind = "diet" | "allergen" | "budget";
export type GuardrailOutcome = "blocked" | "flagged" | "passed" | "warning";

export interface GuardrailNote {
  kind: GuardrailKind;
  outcome: GuardrailOutcome;
  text: string;
  /** Very short form for the CHECKS tile, e.g. "Flagged 2 peanut dishes". */
  short: string;
}

type Json = Record<string, unknown>;

function asObject(value: unknown): Json | null {
  return value !== null && typeof value === "object" && !Array.isArray(value) ? (value as Json) : null;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** Reason word for one backend safety code ("ALLERGEN_CONFLICT:tree_nut" -> "tree nut"). */
function reasonWord(block: string): string {
  const [kind, detail = ""] = block.split(":");
  const k = kind.toUpperCase();
  if (k.startsWith("ALLERGEN")) return detail ? detail.replace(/_/g, " ").toLowerCase() : "allergen";
  if (k.startsWith("JAIN")) return "non-Jain";
  if (k.startsWith("DIET") && /veg/i.test(detail)) return "non-veg";
  return "diet-conflicting";
}

const DIET_CODES = ["DIET_VIOLATION", "DIET_DATA_INVALID", "JAIN_VIOLATION"];
const ALLERGEN_CODES = ["ALLERGEN_CONFLICT", "ALLERGEN_DATA_MISSING", "ALLERGEN_DATA_INVALID"];

/** Guardrail decisions visible in one tool trace (empty when it carries none). */
export function guardrailNotes(trace: ToolTrace): GuardrailNote[] {
  if (trace.status === "running") return [];
  const data = asObject(trace.data);
  const isError = trace.is_error === true || trace.status === "error";

  if (isError) {
    const code = typeof data?.error_code === "string" ? data.error_code.toUpperCase() : "";
    const message = typeof data?.message === "string" && data.message ? `: ${data.message}` : "";
    if (DIET_CODES.some((c) => code.startsWith(c))) {
      return [{ kind: "diet", outcome: "blocked", text: `Diet rule blocked this${message}`, short: "Blocked by diet rule" }];
    }
    if (ALLERGEN_CODES.some((c) => code.startsWith(c))) {
      return [{ kind: "allergen", outcome: "blocked", text: `Allergen rule blocked this${message}`, short: "Blocked by allergen rule" }];
    }
    if (code === "BUDGET_ACK_REQUIRED") {
      return [{ kind: "budget", outcome: "warning", text: `Budget check: over your limit${message}`, short: "Over budget" }];
    }
    return [];
  }

  if (!data) return [];
  const notes: GuardrailNote[] = [];

  // Per-dish safety flags the backend attached to menu results.
  const items = Array.isArray(data.items) ? data.items.map(asObject).filter((v): v is Json => v !== null) : [];
  const unsafe = items.filter((item) => item.is_safe_for_user === false);
  if (unsafe.length > 0) {
    const blocks = unsafe.flatMap((item) =>
      Array.isArray(item.safety_blocks) ? item.safety_blocks.filter((b): b is string => typeof b === "string") : [],
    );
    const allergen = blocks.some((b) => b.toUpperCase().startsWith("ALLERGEN"));
    const diet = blocks.some((b) => !b.toUpperCase().startsWith("ALLERGEN"));
    const kind: GuardrailKind = allergen && !diet ? "allergen" : "diet";
    const what = allergen && diet ? "Diet & allergen" : allergen ? "Allergen" : "Diet";
    const n = unsafe.length;
    // One reason per flagged dish (its first safety code), so the count stays a dish count.
    const reasons = new Set(
      unsafe.map((item) => {
        const first = Array.isArray(item.safety_blocks) ? item.safety_blocks.find((b) => typeof b === "string") : undefined;
        return typeof first === "string" ? reasonWord(first) : "unsafe";
      }),
    );
    const reason = reasons.size === 1 ? [...reasons][0] : "unsafe";
    notes.push({
      kind,
      outcome: "flagged",
      text: `${what} check: ${n} of ${items.length} ${items.length === 1 ? "dish" : "dishes"} marked unsafe for your profile`,
      short: `Flagged ${n} ${reason} ${n === 1 ? "dish" : "dishes"}`,
    });
  }

  // Budget fields returned with an order preview.
  const limit = num(data.budget_limit);
  const total = num(data.total);
  if (trace.tool_name === "preview_order" && limit !== null && total !== null) {
    const over = data.over_budget === true;
    notes.push({
      kind: "budget",
      outcome: over ? "warning" : "passed",
      text: over
        ? `Budget check: ${formatINR(total)} is over your ${formatINR(limit)} limit`
        : `Budget check: ${formatINR(total)} is within your ${formatINR(limit)} limit`,
      short: over ? "Over budget" : "Within budget",
    });
  }

  return notes;
}

/** Number of guardrail decisions across a set of traces (for the right-panel tile). */
export function countGuardrailChecks(traces: ToolTrace[]): number {
  return traces.reduce((sum, trace) => sum + guardrailNotes(trace).length, 0);
}

const SECRET_KEY = /token|secret|password|confirmation_id/i;

/** Short "key=value" summary of tool arguments for compact trace rows. */
export function shortArgs(args: Record<string, unknown> | undefined, maxLength = 60): string {
  if (!args) return "";
  const parts = Object.entries(args)
    .filter(([, v]) => v !== null && v !== undefined && v !== "" && !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) =>
      // One-line summaries never echo token-like values; the Details view still shows full arguments.
      SECRET_KEY.test(k)
        ? `${k}=•••`
        : `${k}=${Array.isArray(v) ? v.join("|") : typeof v === "object" ? "{…}" : String(v)}`,
    );
  const text = parts.join(", ");
  return text.length > maxLength ? `${text.slice(0, maxLength - 1)}…` : text;
}
