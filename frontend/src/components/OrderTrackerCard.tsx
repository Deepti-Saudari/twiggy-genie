"use client";

import { ORDER_STAGES, formatINR, type TrackedOrder } from "@/lib/types";

interface OrderTrackerCardProps {
  order: TrackedOrder | null;
  busy: boolean;
  onAskGenie: (prompt: string) => void;
}

const STAGE_LABELS: Record<string, string> = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

const CANCELLABLE_STATES = new Set(["PLACED", "ACCEPTED", "PREPARING"]);

export function OrderTrackerCard({
  order,
  busy,
  onAskGenie,
}: OrderTrackerCardProps) {
  if (!order) {
    return (
      <div className="panel-card" aria-label="Order tracking">
        <h3>
          <span>Order Tracking</span>
        </h3>
        <div style={{ fontSize: "0.84rem", color: "var(--ink-muted)" }}>
          No active order in this session yet. Once an order is placed or tracked
          through Genie, its live backend lifecycle appears here.
        </div>
      </div>
    );
  }

  const isCancelled = order.status === "CANCELLED";
  const canCancel = CANCELLABLE_STATES.has(order.status);
  const timelineByStage = new Map(order.timeline.map((evt) => [evt.stage, evt]));

  return (
    <div className="panel-card" aria-label="Order tracking">
      <h3>
        <span>Order Tracking</span>
        <span
          className={`badge ${
            isCancelled
              ? "badge-error"
              : order.status === "DELIVERED"
                ? "badge-veg"
                : "badge-warn"
          }`}
        >
          {STAGE_LABELS[order.status] ?? order.status}
        </span>
      </h3>

      <div style={{ fontSize: "0.82rem", color: "var(--ink-muted)" }}>
        <div>
          Order <code>{order.order_id}</code> &middot; {order.restaurant_name}
        </div>
        <div>
          Total: <strong>{formatINR(order.total)}</strong> &middot; Est.{" "}
          {order.eta_minutes} min
        </div>
      </div>

      <ul className="stage-list">
        {ORDER_STAGES.map((stage) => {
          const entry = timelineByStage.get(stage);
          const completed = Boolean(entry?.completed);
          const isCurrent = !isCancelled && order.status === stage;
          const classes = [
            "stage-item",
            completed ? "completed" : "",
            isCurrent ? "current" : "",
          ]
            .filter(Boolean)
            .join(" ");
          return (
            <li
              key={stage}
              className={classes}
              aria-current={isCurrent ? "step" : undefined}
            >
              <span>
                {isCurrent ? "◉" : completed ? "●" : "○"} {STAGE_LABELS[stage]}
              </span>
              {entry?.timestamp && (
                <span style={{ fontSize: "0.73rem" }}>
                  {new Date(entry.timestamp).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                    second: "2-digit",
                  })}
                </span>
              )}
            </li>
          );
        })}
        {isCancelled && (
          <li className="stage-item cancelled">
            <span>✕ Cancelled</span>
            {order.cancelled_at && (
              <span style={{ fontSize: "0.73rem" }}>
                {new Date(order.cancelled_at).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                  second: "2-digit",
                })}
              </span>
            )}
          </li>
        )}
      </ul>

      {order.cancel_reason && (
        <div style={{ fontSize: "0.78rem", color: "var(--ink-muted)", marginTop: 8 }}>
          Reason: {order.cancel_reason}
        </div>
      )}

      <div style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          style={{ flex: 1 }}
          disabled={busy}
          onClick={() => onAskGenie(`Track my order ${order.order_id}`)}
        >
          Refresh Status
        </button>
        {canCancel && (
          <button
            type="button"
            className="btn btn-danger btn-sm"
            disabled={busy}
            onClick={() => onAskGenie(`Cancel my order ${order.order_id}`)}
          >
            Cancel Order
          </button>
        )}
      </div>
    </div>
  );
}
