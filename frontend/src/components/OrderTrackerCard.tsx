"use client";

import { useEffect, useRef, useState } from "react";
import { ORDER_STAGES, formatINR, type TrackedOrder } from "@/lib/types";
import { CheckIcon, CrossIcon, RouteIcon } from "./Icons";

interface OrderTrackerCardProps {
  order: TrackedOrder | null;
  /** True while the G3 live status stream is connected. */
  live?: boolean;
  busy: boolean;
  lastCheckedAt: string | null;
  statusUnchanged: boolean | null;
  onRefreshStatus: (orderId: string) => void;
  /** Runs the server-side two-step cancellation handshake after on-screen confirmation. */
  onCancelOrder: (orderId: string) => Promise<void>;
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
  live = false,
  busy,
  lastCheckedAt,
  statusUnchanged,
  onRefreshStatus,
  onCancelOrder,
}: OrderTrackerCardProps) {
  const [refreshRequested, setRefreshRequested] = useState(false);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const refreshLockRef = useRef(false);

  useEffect(() => {
    if (!busy) {
      setRefreshRequested(false);
      refreshLockRef.current = false;
    }
  }, [busy]);

  useEffect(() => {
    setRefreshRequested(false);
    setConfirmCancel(false);
    refreshLockRef.current = false;
  }, [order?.order_id]);

  if (!order) {
    return (
      <div className="panel-card" aria-label="Order tracking">
        <h3>
          <span>Order Tracking</span>
        </h3>
        <div className="panel-empty">
          <span className="panel-empty-icon" aria-hidden="true"><RouteIcon size={22} /></span>
          <span>
            No active order yet. When you place an order, its progress from the
            kitchen to your door shows up here automatically.
          </span>
        </div>
      </div>
    );
  }

  const isCancelled = order.status === "CANCELLED";
  const isTerminal = isCancelled || order.status === "DELIVERED";
  const canCancel = CANCELLABLE_STATES.has(order.status);
  const isRefreshing = busy && refreshRequested;
  const timelineByStage = new Map(order.timeline.map((evt) => [evt.stage, evt]));
  const stageIndex = Math.max(0, (ORDER_STAGES as readonly string[]).indexOf(order.status));
  const formattedCheckedAt = lastCheckedAt
    ? new Date(lastCheckedAt).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      })
    : null;

  return (
    <div className={`panel-card tracker-card ${isCancelled ? "is-cancelled" : ""}`} aria-label="Order tracking">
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
        {formattedCheckedAt && (
          <div style={{ fontSize: "0.75rem", marginTop: 3 }}>
            Last updated: <strong>{formattedCheckedAt}</strong>
          </div>
        )}
        {live && !isTerminal && (
          <div className="live-indicator" role="status">
            <span className="live-dot" aria-hidden="true" /> Live updates on
          </div>
        )}
      </div>

      <div
        className={`track-progress ${isCancelled ? "is-cancelled" : ""}`}
        role="progressbar"
        aria-label="Delivery progress"
        aria-valuemin={0}
        aria-valuemax={ORDER_STAGES.length - 1}
        aria-valuenow={isCancelled ? 0 : stageIndex}
        aria-valuetext={STAGE_LABELS[order.status] ?? order.status}
      >
        {/* Five steps; a step fills (CSS transition) when the real order status reaches it. */}
        {ORDER_STAGES.map((stage, i) => (
          <span
            key={stage}
            className={`track-step${!isCancelled && i <= stageIndex ? " is-filled" : ""}${
              !isCancelled && i === stageIndex ? " is-current" : ""
            }`}
            title={STAGE_LABELS[stage]}
          />
        ))}
      </div>

      {statusUnchanged && formattedCheckedAt && !isTerminal && (
        <div
          role="status"
          style={{
            fontSize: "0.77rem",
            color: "var(--ink-muted)",
            background: "var(--surface-muted)",
            borderRadius: 8,
            padding: "6px 9px",
            marginTop: 8,
          }}
        >
          Checked at {formattedCheckedAt} &mdash; still{" "}
          <strong>{STAGE_LABELS[order.status] ?? order.status}</strong> (no change yet).
        </div>
      )}

      {isTerminal && (
        <div
          style={{
            fontSize: "0.77rem",
            color: isCancelled ? "var(--red)" : "var(--green)",
            marginTop: 8,
            fontWeight: 600,
          }}
        >
          {isCancelled ? "Order cancelled — no further updates." : "Order completed."}
        </div>
      )}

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
              <span className="stage-main">
                <span className="stage-dot" aria-hidden="true">
                  {completed && !isCurrent ? <CheckIcon size={11} /> : null}
                </span>
                <span>{STAGE_LABELS[stage]}</span>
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
            <span className="stage-main">
              <span className="stage-dot" aria-hidden="true"><CrossIcon size={11} /></span>
              <span>Cancelled</span>
            </span>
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

      <div className="tracker-actions">
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          style={{ flex: 1 }}
          disabled={busy || refreshRequested}
          aria-busy={isRefreshing}
          onClick={() => {
            if (busy || refreshLockRef.current) return;
            refreshLockRef.current = true;
            setRefreshRequested(true);
            onRefreshStatus(order.order_id);
          }}
        >
          {isRefreshing ? "Refreshing..." : "Refresh Status"}
        </button>
        {canCancel && !confirmCancel && (
          <button
            type="button"
            className="btn btn-danger btn-sm"
            disabled={busy}
            onClick={() => setConfirmCancel(true)}
          >
            Cancel Order
          </button>
        )}
      </div>
      {canCancel && confirmCancel && (
        <div className="alert alert-warn cancel-confirm" role="alertdialog" aria-label="Confirm cancellation" style={{ marginTop: 10, marginBottom: 0 }}>
          <div className="cancel-confirm-text">
            <strong>Cancel this order?</strong>
            <span>
              Order {order.order_id} from {order.restaurant_name} ({formatINR(order.total)}) will be
              cancelled. This can&apos;t be undone.
            </span>
          </div>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-danger btn-sm"
              disabled={busy || cancelling}
              aria-busy={cancelling}
              onClick={() => {
                if (cancelling) return;
                setCancelling(true);
                void onCancelOrder(order.order_id).finally(() => {
                  setCancelling(false);
                  setConfirmCancel(false);
                });
              }}
            >
              {cancelling ? "Cancelling..." : "Yes, cancel order"}
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              disabled={cancelling}
              onClick={() => setConfirmCancel(false)}
            >
              Keep order
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
