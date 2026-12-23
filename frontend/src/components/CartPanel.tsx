"use client";

import { formatINR, type CartSnapshot, type UserProfile } from "@/lib/types";

interface CartPanelProps {
  cart: CartSnapshot | null;
  user: UserProfile;
  busy: boolean;
  onAskGenie: (prompt: string) => void;
}

export function CartPanel({ cart, user, busy, onAskGenie }: CartPanelProps) {
  const items = cart?.items ?? [];
  const hasItems = items.length > 0;
  const subtotal = cart?.subtotal ?? 0;
  const overBudget = user.budget !== null && subtotal > user.budget;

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
          Your cart is empty. Ask Genie to search restaurants and add safe dishes.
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
                <strong>{formatINR(item.item_subtotal)}</strong>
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

          <div style={{ display: "flex", gap: 8, marginTop: 10 }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              style={{ flex: 1 }}
              disabled={busy}
              onClick={() => onAskGenie("Please preview my order.")}
            >
              Preview Order
            </button>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              disabled={busy}
              onClick={() => onAskGenie("Please show my current cart.")}
            >
              Refresh
            </button>
          </div>
        </>
      )}
    </div>
  );
}
