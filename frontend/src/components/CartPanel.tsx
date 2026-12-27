"use client";

import { useEffect, useRef, useState } from "react";
import { cuisineTone, dishPhoto } from "@/lib/foodArt";
import { formatINR, type CartItem, type CartSnapshot, type UserProfile } from "@/lib/types";
import { FoodImage } from "./FoodImage";
import { BagIcon } from "./Icons";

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
const LEAVE_MS = 240;

function prefersReducedMotion(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

/** Presentation only: counts the displayed number from its previous value to the real new one. */
function useCountUp(value: number, durationMs = 260): number {
  const [shown, setShown] = useState(value);
  const shownRef = useRef(value);
  useEffect(() => {
    const from = shownRef.current;
    if (from === value) return;
    if (prefersReducedMotion()) {
      shownRef.current = value;
      setShown(value);
      return;
    }
    const t0 = performance.now();
    let raf = 0;
    const tick = (now: number) => {
      const p = Math.min(1, (now - t0) / durationMs);
      const next = p >= 1 ? value : Math.round(from + (value - from) * (1 - Math.pow(1 - p, 3)));
      shownRef.current = next;
      setShown(next);
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value, durationMs]);
  return shown;
}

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
  const shownSubtotal = useCountUp(subtotal);

  // Items that just left the real cart fade out briefly (display copies only, not interactive).
  const prevItemsRef = useRef<CartItem[] | null>(null);
  const [leaving, setLeaving] = useState<CartItem[]>([]);
  useEffect(() => {
    if (!cart) return;
    const prev = prevItemsRef.current;
    prevItemsRef.current = cart.items;
    const removed = prev ? prev.filter((p) => !cart.items.some((i) => i.dish_id === p.dish_id)) : [];
    if (removed.length === 0 || prefersReducedMotion()) {
      setLeaving((l) => (l.length ? [] : l));
      return;
    }
    setLeaving(removed);
    const timer = window.setTimeout(() => setLeaving([]), LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [cart]);

  const leavingRows = leaving.map((item) => (
    <div key={`leaving-${item.dish_id}`} className="cart-item-row is-leaving" aria-hidden="true">
      <div style={{ minWidth: 0, flex: 1 }}>
        <div style={{ fontWeight: 600 }}>
          {item.quantity} &times; {item.name}
        </div>
      </div>
      <div className="cart-line-side">
        <strong>{formatINR(item.item_subtotal)}</strong>
      </div>
    </div>
  ));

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
        <span className="badge badge-neutral count-pop" key={cart?.item_count ?? 0}>
          {cart?.item_count ?? 0} {(cart?.item_count ?? 0) === 1 ? "item" : "items"}
        </span>
      </h3>

      {!hasItems ? (
        <>
        {leavingRows}
        <div className="panel-empty">
          <span className="panel-empty-icon" aria-hidden="true"><BagIcon size={22} /></span>
          <span>
            Your cart is empty. Tell Genie what you&apos;re craving and it will add
            dishes that fit your diet and allergies.
          </span>
        </div>
        </>
      ) : (
        <>
          {cart?.restaurant && (
            <div className="cart-restaurant">
              <FoodImage
                photo={null}
                name={cart.restaurant.name}
                tone={cuisineTone(cart.restaurant.cuisine)}
                className="thumb-sm"
              />
              <div style={{ minWidth: 0 }}>
              <div className="cart-restaurant-name">
                {cart.restaurant.name}
              </div>
              <div className="cart-restaurant-meta">
                {cart.restaurant.cuisine} &middot; {cart.restaurant.city}
                {!cart.restaurant.is_open && (
                  <>
                    {" "}
                    <span className="badge badge-error">Closed</span>
                  </>
                )}
              </div>
              </div>
            </div>
          )}

          {items.map((item) => {
            const allergenOverlap = (item.allergens ?? []).filter((code) =>
              user.allergens.includes(code),
            );
            return (
              <div key={item.dish_id} className="cart-item-row">
                <FoodImage
                  photo={dishPhoto(item.name)}
                  name={item.name}
                  tone={cuisineTone(cart?.restaurant?.cuisine)}
                  className="thumb-xs"
                />
                <div style={{ minWidth: 0, flex: 1 }}>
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
                        <span className="qty-num" key={pendingId === item.item_id ? "pending" : item.quantity}>
                          {pendingId === item.item_id ? "…" : item.quantity}
                        </span>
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

          {leavingRows}

          <div className="totals-block">
            <div className="totals-row grand">
              <span>Cart Subtotal</span>
              <span className="count-up">{formatINR(shownSubtotal)}</span>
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

          <div className="cart-actions">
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
