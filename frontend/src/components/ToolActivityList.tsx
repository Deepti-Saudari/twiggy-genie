"use client";

import { useState } from "react";
import { TOOL_ACTIVITY_LABELS, type ToolTrace } from "@/lib/types";

interface ToolActivityListProps {
  traces: ToolTrace[];
  compact?: boolean;
}

export function ToolActivityList({ traces, compact = false }: ToolActivityListProps) {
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
        return (
          <div key={`${trace.step}-${trace.tool_name}-${index}`} className={`tool-item ${status}`}>
            <div className="tool-head">
              <span className="tool-name">
                <span>
                  {status === "running" ? "⏳" : status === "error" ? "✕" : "✓"}
                </span>
                <span>{label}</span>
                <span className="badge badge-neutral" style={{ fontWeight: 500 }}>
                  {trace.tool_name}
                </span>
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                style={{ padding: "2px 6px", fontSize: "0.72rem" }}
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
        );
      })}
    </div>
  );
}
