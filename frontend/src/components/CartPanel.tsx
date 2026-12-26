"use client";

import { useState } from "react";
import { formatINR, type CartSnapshot, type UserProfile } from "@/lib/types";

interface CartPanelProps {
  cart: CartSnapshot | null;
  user: UserProfile;
  busy: boolean;
  onAskGenie: (prompt: string) => void;
  /** Direct cart edits; resolves when the backend confirms (guardrails still apply). */
  onSetQuantity?: (itemId: string, quantity: number) => Promise<void>;
  onRemoveItem?: (itemId: string) => Promise<void>;
  onClearCart?: () => Promise<void>;
  onRefresh?: () => Promise<void>;
}

const MAX_QTY = 50;

export function CartPanel({
  cart,
  user,
  busy,
  onAskGenie,
  onSetQuantity,
  onRemoveItem,
  onClearCart,
  onRefresh,
}: CartPanelProps) {
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const items = cart?.items ?? [];
  const hasItems = items.length > 0;
  const subtotal = cart?.subtotal ?? 0;
  const overBudget = user.budget !== null && subtotal > user.budget;
  const locked = busy || pendingId !== null;

  async function run(id: string, action: () => Promise<void>) {
    setPendingId(id);
    try {
      await action();
    } finally {
      setPendingId(null);
    }
  }

  return (
    <div className="panel-card" aria-label="Live cart">
      <h3>
        <span>Live Cart</span>
        <span className="badge badge-neutral">
          {cart?.item_count ?? 0} {(cart?.item_count ?? 0) === 1 ? "item" : "items"}
        </span>
      </h3>

      {!hasItems ? (
        <div style={{ fontSize: "0.86rem", color: "var(--ink-muted)" }}>
          Your cart is empty. Tell Genie what you&apos;re craving and it will add
          dishes that fit your diet and allergies.
        </div>
      ) : (
        <>
          {cart?.restaurant && (
            <div style={{ marginBottom: 8 }}>
              <div style={{ fontWeight: 700, fontSize: "0.9rem" }}>
                {cart.restaurant.name}
              </div>
              <div style={{ fontSize: "0.77rem", color: "var(--ink-muted)" }}>
                {cart.restaurant.cuisine} &middot; {cart.restaurant.city}
                {!cart.restaurant.is_open && (
                  <>
                    {" "}
                    <span className="badge badge-error">Closed</span>
                  </>
                )}
              </div>
            </div>
          )}

          {items.map((item) => {
            const allergenOverlap = (item.allergens ?? []).filter((code) =>
              user.allergens.includes(code),
            );
            return (
              <div key={item.dish_id} className="cart-item-row">
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontWeight: 600 }}>
                    {item.quantity} &times; {item.name}
                  </div>
                  <div
                    style={{
                      fontSize: "0.76rem",
                      color: "var(--ink-muted)",
                      display: "flex",
                      flexWrap: "wrap",
                      gap: 5,
                      marginTop: 2,
                    }}
                  >
                    <span>{formatINR(item.unit_price)} each</span>
                    {item.veg_type === "veg" && (
                      <span className="badge badge-veg">Veg</span>
                    )}
                    {item.jain_friendly && (
                      <span className="badge badge-veg">Jain</span>
                    )}
                  </div>
                  {allergenOverlap.length > 0 && (
                    <div className="badge badge-error" style={{ marginTop: 4 }}>
                      Allergen warning: {allergenOverlap.join(", ")}
                    </div>
                  )}
                </div>
                <div className="cart-line-side">
                  <strong>{formatINR(item.item_subtotal)}</strong>
                  {item.item_id && onSetQuantity && onRemoveItem && (
                    <div className="qty-stepper" role="group" aria-label={`Quantity for ${item.name}`}>
                      <button
                        type="button"
                        className="qty-btn"
                        aria-label={item.quantity <= 1 ? `Remove ${item.name}` : `Decrease ${item.name}`}
                        disabled={locked}
                        onClick={() =>
                          void run(item.item_id!, () =>
                            item.quantity <= 1
                              ? onRemoveItem(item.item_id!)
                              : onSetQuantity(item.item_id!, item.quantity - 1),
                          )
                        }
                      >
                        {item.quantity <= 1 ? "×" : "−"}
                      </button>
                      <span className="qty-value" aria-live="polite">
                        {pendingId === item.item_id ? "…" : item.quantity}
                      </span>
                      <button
                        type="button"
                        className="qty-btn"
                        aria-label={`Increase ${item.name}`}
                        disabled={locked || item.quantity >= MAX_QTY}
                        onClick={() =>
                          void run(item.item_id!, () => onSetQuantity(item.item_id!, item.quantity + 1))
                        }
                      >
                        +
                      </button>
                    </div>
                  )}
                </div>
              </div>
            );
          })}

          <div className="totals-block">
            <div className="totals-row grand">
              <span>Cart Subtotal</span>
              <span>{formatINR(subtotal)}</span>
            </div>
            <div style={{ fontSize: "0.74rem", color: "var(--ink-muted)" }}>
              Authoritative prices from backend. Delivery fee, tax, and final total
              appear in your order preview.
            </div>
          </div>

          {overBudget && (
            <div className="alert alert-warn" style={{ marginTop: 10, marginBottom: 0 }}>
              Subtotal ({formatINR(subtotal)}) exceeds your saved budget of{" "}
              {formatINR(user.budget!)}.
            </div>
          )}

          <div style={{ display: "flex", gap: 8, marginTop: 10, flexWrap: "wrap" }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              style={{ flex: 1 }}
              disabled={locked}
              onClick={() => onAskGenie("Please preview my order.")}
            >
              Review &amp; Checkout
            </button>
            {onRefresh && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={locked}
                onClick={() => void run("refresh", onRefresh)}
              >
                Refresh
              </button>
            )}
            {onClearCart &&
              (confirmClear ? (
                <span style={{ display: "flex", gap: 6, alignItems: "center", width: "100%" }}>
                  <span style={{ fontSize: "0.8rem", flex: 1 }}>Empty the cart?</span>
                  <button
                    type="button"
                    className="btn btn-danger btn-sm"
                    disabled={locked}
                    onClick={() =>
                      void run("clear", async () => {
                        await onClearCart();
                        setConfirmClear(false);
                      })
                    }
                  >
                    Yes, clear
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => setConfirmClear(false)}
                  >
                    Keep
                  </button>
                </span>
              ) : (
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  disabled={locked}
                  onClick={() => setConfirmClear(true)}
                >
                  Clear cart
                </button>
              ))}
          </div>
        </>
      )}
    </div>
  );
}
