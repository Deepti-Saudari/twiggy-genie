"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { APIError, updateProfile } from "@/lib/api";
import {
  ALLERGEN_OPTIONS,
  CITIES,
  DIET_OPTIONS,
  type DietValue,
  type UserProfile,
} from "@/lib/types";

interface ProfileModalProps {
  token: string;
  user: UserProfile;
  onClose: () => void;
  onUpdated: (updated: UserProfile) => void;
  onLogout: () => void;
}

export function ProfileModal({
  token,
  user,
  onClose,
  onUpdated,
  onLogout,
}: ProfileModalProps) {
  const [name, setName] = useState(user.name);
  const [city, setCity] = useState(user.city);
  const [diet, setDiet] = useState<DietValue>(
    user.diet === "egg" ? "eggetarian" : (user.diet as DietValue),
  );
  const [allergens, setAllergens] = useState<string[]>(user.allergens);
  const [budget, setBudget] = useState(user.budget !== null ? String(user.budget) : "");
  const [defaultAddress, setDefaultAddress] = useState(user.default_address ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);
  const closeRef = useRef<HTMLButtonElement | null>(null);
  // Latest onClose without re-running the mount effect on every parent render.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  // Dialog keyboard behaviour: focus moves in on open, Escape closes, focus returns on close.
  useEffect(() => {
    const previouslyFocused = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onCloseRef.current();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      previouslyFocused?.focus?.();
    };
  }, []);

  function toggleAllergen(code: string) {
    setAllergens((prev) =>
      prev.includes(code) ? prev.filter((item) => item !== code) : [...prev, code],
    );
  }

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSavedMsg(null);
    setSaving(true);
    try {
      const parsedBudget =
        budget.trim() === "" ? null : Number.parseInt(budget.trim(), 10);
      if (parsedBudget !== null && (!Number.isFinite(parsedBudget) || parsedBudget <= 0)) {
        throw new Error("Budget must be a positive whole number in INR.");
      }
      const updated = await updateProfile(token, {
        name: name.trim(),
        city,
        diet,
        allergens,
        budget: parsedBudget,
        default_address: defaultAddress.trim() || null,
      });
      onUpdated(updated);
      setSavedMsg("Profile updated.");
    } catch (err) {
      if (err instanceof APIError || err instanceof Error) {
        setError(err.message);
      } else {
        setError("Could not update profile.");
      }
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="User profile"
      onMouseDown={(e) => {
        // A press on the backdrop itself (not inside the card) closes the dialog.
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="modal-card">
        <div className="modal-header">
          <h2>Your Profile &amp; Safety Rules</h2>
          <button ref={closeRef} type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
            Close
          </button>
        </div>

        <p style={{ fontSize: "0.84rem", color: "var(--ink-muted)", marginTop: 0 }}>
          Signed in as <strong>{user.email}</strong>. These settings are enforced strictly
          by the backend on every cart and order request.
        </p>

        {error && (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        )}
        {savedMsg && <div className="alert alert-success">{savedMsg}</div>}

        <form onSubmit={handleSave}>
          <div className="field">
            <label htmlFor="prof-name">Name</label>
            <input
              id="prof-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              required
            />
          </div>

          <div className="field-row">
            <div className="field">
              <label htmlFor="prof-city">City</label>
              <select
                id="prof-city"
                value={city}
                onChange={(e) => setCity(e.target.value)}
              >
                {CITIES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="prof-diet">Diet</label>
              <select
                id="prof-diet"
                value={diet}
                onChange={(e) => setDiet(e.target.value as DietValue)}
              >
                {DIET_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="field">
            <label htmlFor="prof-budget">Budget Limit (INR, optional)</label>
            <input
              id="prof-budget"
              type="number"
              min={1}
              step={1}
              value={budget}
              onChange={(e) => setBudget(e.target.value)}
              placeholder="No limit"
            />
          </div>

          <div className="field">
            <label>Restricted Allergens</label>
            <div className="chip-group">
              {ALLERGEN_OPTIONS.map((item) => {
                const selected = allergens.includes(item.code);
                return (
                  <button
                    key={item.code}
                    type="button"
                    className={`chip ${selected ? "selected" : ""}`}
                    onClick={() => toggleAllergen(item.code)}
                    aria-pressed={selected}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="field">
            <label htmlFor="prof-address">Default Delivery Address</label>
            <input
              id="prof-address"
              type="text"
              value={defaultAddress}
              onChange={(e) => setDefaultAddress(e.target.value)}
              placeholder="Street address"
            />
          </div>

          <div style={{ display: "flex", justifyContent: "space-between", gap: 10, marginTop: 14 }}>
            <button type="button" className="btn btn-danger btn-sm" onClick={onLogout}>
              Log Out
            </button>
            <button type="submit" className="btn btn-primary btn-sm" disabled={saving}>
              {saving ? "Saving..." : "Save Profile"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
