"use client";

import { useState, type FormEvent } from "react";
import { APIError, createDemoUser, loginUser, registerUser } from "@/lib/api";
import { heroPhoto } from "@/lib/foodArt";
import { GenieWordmark } from "./GenieMark";
import { FoodImage } from "./FoodImage";
import { CheckIcon } from "./Icons";
import {
  ALLERGEN_OPTIONS,
  CITIES,
  DIET_OPTIONS,
  type AuthResponse,
  type DietValue,
} from "@/lib/types";

type AuthMode = "demo" | "login" | "register";

interface AuthScreenProps {
  onAuthenticated: (auth: AuthResponse) => void;
}

export function AuthScreen({ onAuthenticated }: AuthScreenProps) {
  const [mode, setMode] = useState<AuthMode>("demo");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [city, setCity] = useState<string>("Hyderabad");
  const [diet, setDiet] = useState<DietValue>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState<string>("500");
  const [defaultAddress, setDefaultAddress] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function toggleAllergen(code: string) {
    setAllergens((prev) =>
      prev.includes(code) ? prev.filter((item) => item !== code) : [...prev, code],
    );
  }

  function parseOptionalBudget(): number | null {
    const trimmed = budget.trim();
    if (!trimmed) return null;
    const parsed = Number.parseInt(trimmed, 10);
    if (!Number.isFinite(parsed) || parsed <= 0) {
      throw new Error("Budget must be a positive whole number in INR.");
    }
    return parsed;
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      let auth: AuthResponse;
      if (mode === "login") {
        auth = await loginUser({ email: email.trim(), password });
      } else if (mode === "register") {
        auth = await registerUser({
          name: name.trim(),
          email: email.trim(),
          password,
          city,
          diet,
          allergens,
          budget: parseOptionalBudget(),
          default_address: defaultAddress.trim() || null,
        });
      } else {
        auth = await createDemoUser({
          profile: {
            name: name.trim() || null,
            city,
            diet,
            allergens,
            budget: parseOptionalBudget(),
            default_address: defaultAddress.trim() || null,
          },
        });
      }
      onAuthenticated(auth);
    } catch (err) {
      if (err instanceof APIError) {
        setError(err.message);
      } else if (err instanceof Error) {
        setError(err.message);
      } else {
        setError("Authentication failed. Please try again.");
      }
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="auth-page">
      <section className="auth-hero">
        <div className="auth-hero-content">
          <GenieWordmark size={36} />
          <span className="eyebrow">Your AI food concierge</span>
          <h1>
            Food discovery, <em>with a little magic.</em>
          </h1>
          <p>
            Ask in plain English or Hinglish, by typing or speaking. Genie finds
            dishes from 120 restaurants across six cities, respects your diet and
            allergies, shows you exactly what you&apos;ll pay, and never orders
            without your go-ahead.
          </p>
          <figure className="auth-hero-photo">
            <FoodImage photo={heroPhoto()} name="Thali" eager />
            <figcaption>A home-style vegetarian thali &middot; photo credits inside the app</figcaption>
          </figure>
          <ul className="auth-features">
            <li>
              <span className="auth-feature-icon" aria-hidden="true"><CheckIcon size={13} /></span>
              <span>Diet, Jain and allergy rules checked on every item, not just suggested.</span>
            </li>
            <li>
              <span className="auth-feature-icon" aria-hidden="true"><CheckIcon size={13} /></span>
              <span>See every step Genie takes: searches, menus, cart changes.</span>
            </li>
            <li>
              <span className="auth-feature-icon" aria-hidden="true"><CheckIcon size={13} /></span>
              <span>Clear order preview first; orders over ₹2,000 need a second confirmation.</span>
            </li>
            <li>
              <span className="auth-feature-icon" aria-hidden="true"><CheckIcon size={13} /></span>
              <span>Live order tracking from kitchen to doorstep.</span>
            </li>
          </ul>
        </div>
        <div className="auth-hero-foot">
          Also available in ChatGPT, Claude, Gemini and any MCP-compatible assistant.
        </div>
      </section>

      <section className="auth-card-wrap">
        <div className="auth-card">
          <div className="auth-card-head">
            <h2>Welcome to Twiggy Genie</h2>
            <p>Start as a guest in seconds, or sign in to keep your order history.</p>
          </div>
          <div className="auth-tabs" role="tablist" aria-label="Authentication mode">
            <button
              type="button"
              role="tab"
              aria-selected={mode === "demo"}
              className={`auth-tab ${mode === "demo" ? "active" : ""}`}
              onClick={() => {
                setMode("demo");
                setError(null);
              }}
            >
              Guest
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "login"}
              className={`auth-tab ${mode === "login" ? "active" : ""}`}
              onClick={() => {
                setMode("login");
                setError(null);
              }}
            >
              Sign In
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mode === "register"}
              className={`auth-tab ${mode === "register" ? "active" : ""}`}
              onClick={() => {
                setMode("register");
                setError(null);
              }}
            >
              Register
            </button>
          </div>

          {error && (
            <div className="alert alert-error" role="alert">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit}>
            {mode !== "login" && (
              <div className="field">
                <label htmlFor="auth-name">
                  Name {mode === "demo" ? "(optional)" : ""}
                </label>
                <input
                  id="auth-name"
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="e.g. Aarav Nair"
                  required={mode === "register"}
                />
              </div>
            )}

            {mode !== "demo" && (
              <>
                <div className="field">
                  <label htmlFor="auth-email">Email</label>
                  <input
                    id="auth-email"
                    type="email"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    placeholder="you@example.com"
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="auth-password">Password</label>
                  <input
                    id="auth-password"
                    type="password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder={mode === "register" ? "At least 8 characters" : "Your password"}
                    minLength={mode === "register" ? 8 : 1}
                    required
                  />
                </div>
              </>
            )}

            {mode !== "login" && (
              <>
                <div className="field-row">
                  <div className="field">
                    <label htmlFor="auth-city">City</label>
                    <select
                      id="auth-city"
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
                    <label htmlFor="auth-diet">Dietary Preference</label>
                    <select
                      id="auth-diet"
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
                  <label htmlFor="auth-budget">Budget Limit (INR, optional)</label>
                  <input
                    id="auth-budget"
                    type="number"
                    min={1}
                    step={1}
                    value={budget}
                    onChange={(e) => setBudget(e.target.value)}
                    placeholder="500"
                  />
                </div>

                <div className="field">
                  <label>Allergens to Avoid</label>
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
                  <label htmlFor="auth-address">Delivery Address (optional)</label>
                  <input
                    id="auth-address"
                    type="text"
                    value={defaultAddress}
                    onChange={(e) => setDefaultAddress(e.target.value)}
                    placeholder="e.g. 12 Banjara Hills Road"
                  />
                </div>
              </>
            )}

            <button
              type="submit"
              className="btn btn-primary"
              style={{ width: "100%", marginTop: 6 }}
              disabled={loading}
            >
              {loading
                ? "Please wait..."
                : mode === "demo"
                  ? "Start ordering as guest"
                  : mode === "login"
                    ? "Sign In"
                    : "Create Account"}
            </button>
          </form>

          <p className="auth-note">
            {mode === "demo"
              ? "Guest sessions are private to this browser tab and expire after an hour. Create an account to keep your order history."
              : "You stay signed in only in this browser tab. Signing out ends the session everywhere it was used."}
          </p>
        </div>
      </section>
    </div>
  );
}
