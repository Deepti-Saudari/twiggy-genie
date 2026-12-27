"use client";

import { Fragment, useState } from "react";
import { TOOL_ACTIVITY_LABELS, type ToolTrace } from "@/lib/types";
import { guardrailNotes, shortArgs } from "@/lib/guardrails";
import { CheckIcon, CrossIcon, ShieldIcon } from "./Icons";

/** Client-observed timing of one live tool call: when its tool_call and tool_result events arrived. */
export interface ToolTiming {
  start: number;
  end?: number;
}

interface ToolActivityListProps {
  traces: ToolTrace[];
  compact?: boolean;
  /** Per-trace timings, by trace index; only present for calls seen live in this session. */
  timings?: ReadonlyArray<ToolTiming | undefined>;
}

export function ToolActivityList({ traces, compact = false, timings }: ToolActivityListProps) {
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});

  if (traces.length === 0) {
    return null;
  }

  return (
    <div className="tool-list" aria-label="Tool activity">
      {traces.map((trace, index) => {
        const status = trace.status ?? (trace.is_error ? "error" : "success");
        const label = TOOL_ACTIVITY_LABELS[trace.tool_name] ?? trace.tool_name;
        const isOpen = Boolean(expanded[index]);
        const args = shortArgs(trace.arguments, compact ? 34 : 60);
        // Guardrail decisions the backend already returned in this trace (display only).
        const notes = guardrailNotes(trace);
        const timing = timings?.[index];
        const durationMs =
          timing && timing.end !== undefined ? Math.max(0, Math.round(timing.end - timing.start)) : null;
        return (
          <Fragment key={`${trace.step}-${trace.tool_name}-${index}`}>
            <div className={`tool-item ${status}${timing ? " is-live" : ""}`}>
              <div className="tool-head">
                <span className={`tool-status ${status}`} aria-hidden="true">
                  {status === "running" ? null : status === "error" ? <CrossIcon size={11} /> : <CheckIcon size={11} />}
                </span>
                <span className="sr-only">
                  {status === "running" ? "In progress:" : status === "error" ? "Failed:" : "Done:"} {label}
                </span>
                <code className="tool-code" title={label}>
                  {trace.tool_name}
                </code>
                {args && (
                  <span className="tool-args" title={args}>
                    {args}
                  </span>
                )}
                {status === "running" ? (
                  <span className="tool-time is-running">running…</span>
                ) : durationMs !== null ? (
                  <span className="tool-time" title="Time between this call starting and its result arriving">
                    {durationMs === 0 ? "<1 ms" : `${durationMs} ms`}
                  </span>
                ) : null}
                <button
                  type="button"
                  className="btn btn-ghost btn-sm tool-toggle"
                  onClick={() =>
                    setExpanded((prev) => ({ ...prev, [index]: !prev[index] }))
                  }
                >
                  {isOpen ? "Hide" : "Details"}
                </button>
              </div>
              {trace.summary && <div className="tool-summary">{trace.summary}</div>}
              {!compact && isOpen && (
                <div className="tool-details">
                  {trace.arguments && Object.keys(trace.arguments).length > 0 && (
                    <pre>{JSON.stringify(trace.arguments, null, 2)}</pre>
                  )}
                  {trace.data && <pre>{JSON.stringify(trace.data, null, 2)}</pre>}
                </div>
              )}
              {compact && isOpen && trace.arguments && (
                <div className="tool-details">
                  <pre>{JSON.stringify(trace.arguments, null, 2)}</pre>
                </div>
              )}
            </div>
            {notes.map((note, i) => (
              <div key={`g-${index}-${i}`} className={`guard-row ${note.outcome}${timing ? " is-live" : ""}`}>
                <span className="guard-icon" aria-hidden="true">
                  <ShieldIcon size={14} />
                </span>
                <span className="sr-only">Guardrail:</span>
                <span className="guard-text">{note.text}</span>
              </div>
            ))}
          </Fragment>
        );
      })}
    </div>
  );
}
