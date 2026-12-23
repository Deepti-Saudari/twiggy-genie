"use client";

import { useEffect, useState } from "react";
import { formatINR, type OrderPreviewPayload } from "@/lib/types";

interface OrderPreviewCardProps {
  preview: OrderPreviewPayload;
  busy: boolean;
  onSendAction: (message: string) => void;
  onRequestChange: (draft: string) => void;
}

export function OrderPreviewCard({
  preview,
  busy,
  onSendAction,
  onRequestChange,
}: OrderPreviewCardProps) {
  const [highValueChecked, setHighValueChecked] = useState(false);

  // Reset high-value checkbox whenever a fresh preview arrives.
  useEffect(() => {
    setHighValueChecked(false);
  }, [preview.confirmation_id, preview.total]);

  const needsBudgetAck =
    preview.budget_acknowledgement_required || !preview.confirmation_id;
  const needsHighValue = preview.requires_high_value_confirm;

  return (
    <div className="preview-card" role="region" aria-label="Order preview and confirmation">
      <h4>
        <span>Order Preview</span>
        <span className="badge badge-neutral">{preview.restaurant.name}</span>
      </h4>

      <div className="preview-meta">
        Delivering to <strong>{preview.delivery_address}</strong>
        {preview.eta_minutes !== null && (
          <>
            {" "}
            &middot; Est. <strong>{preview.eta_minutes} min</strong>
          </>
        )}
        {preview.expires_at && (
          <>
            {" "}
            &middot; Expires{" "}
            <strong>
              {new Date(preview.expires_at).toLocaleTimeString([], {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </strong>
          </>
        )}
      </div>

      {preview.items.map((item) => (
        <div key={item.dish_id} className="cart-item-row">
          <div>
            <strong>
              {item.quantity} &times; {item.name}
            </strong>
            <div style={{ fontSize: "0.77rem", color: "var(--ink-muted)" }}>
              {formatINR(item.unit_price)} each
            </div>
          </div>
          <strong>{formatINR(item.item_subtotal)}</strong>
        </div>
      ))}

      <div className="totals-block">
        <div className="totals-row">
          <span>Subtotal</span>
          <span>{formatINR(preview.subtotal)}</span>
        </div>
        <div className="totals-row">
          <span>Delivery fee</span>
          <span>{formatINR(preview.delivery_fee)}</span>
        </div>
        <div className="totals-row">
          <span>Tax</span>
          <span>{formatINR(preview.tax)}</span>
        </div>
        <div className="totals-row grand">
          <span>Final Total</span>
          <span>{formatINR(preview.total)}</span>
        </div>
      </div>

      {preview.over_budget && (
        <div className="alert alert-warn" style={{ marginTop: 10, marginBottom: 0 }}>
          <strong>Budget warning:</strong> Total ({formatINR(preview.total)}) exceeds
          your saved budget
          {preview.budget_limit !== null ? ` of ${formatINR(preview.budget_limit)}` : ""}.
          {needsBudgetAck
            ? " Acknowledge the budget overage first to generate a confirmation ID."
            : " Budget overage acknowledged."}
        </div>
      )}

      {preview.warnings
        .filter((w) => !w.toLowerCase().includes("exceeds your saved budget"))
        .map((warning, idx) => (
          <div
            key={idx}
            className="alert alert-warn"
            style={{ marginTop: 8, marginBottom: 0 }}
          >
            {warning}
          </div>
        ))}

      {!needsBudgetAck && needsHighValue && (
        <label className="hv-checkbox">
          <input
            type="checkbox"
            checked={highValueChecked}
            onChange={(e) => setHighValueChecked(e.target.checked)}
            disabled={busy}
          />
          <span>
            This order exceeds {formatINR(preview.high_value_threshold_inr)}. I
            explicitly confirm the high-value total of{" "}
            <strong>{formatINR(preview.total)}</strong>.
          </span>
        </label>
      )}

      {preview.confirmation_id && (
        <div
          style={{
            marginTop: 8,
            fontSize: "0.74rem",
            color: "var(--ink-muted)",
            wordBreak: "break-all",
          }}
        >
          Confirmation ID: <code>{preview.confirmation_id}</code>
        </div>
      )}

      <div className="preview-actions">
        {needsBudgetAck ? (
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={busy}
            onClick={() =>
              onSendAction(
                `I acknowledge exceeding my budget${
                  preview.budget_limit !== null
                    ? ` of ${formatINR(preview.budget_limit)}`
                    : ""
                }. Please preview my order again.`,
              )
            }
          >
            Acknowledge Budget Overage &amp; Re-preview
          </button>
        ) : (
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={busy || (needsHighValue && !highValueChecked)}
            onClick={() =>
              onSendAction(
                needsHighValue
                  ? `Yes, I confirm the high-value order above ${preview.high_value_threshold_inr} with total ${formatINR(preview.total)}. Please place the order.`
                  : "Yes, place the order",
              )
            }
          >
            Confirm &amp; Place Order
          </button>
        )}

        <button
          type="button"
          className="btn btn-danger btn-sm"
          disabled={busy}
          onClick={() => onSendAction("No, do not place the order.")}
        >
          Reject
        </button>

        <button
          type="button"
          className="btn btn-secondary btn-sm"
          disabled={busy}
          onClick={() => onRequestChange("Please change my cart: ")}
        >
          Change Order
        </button>
      </div>
    </div>
  );
}
