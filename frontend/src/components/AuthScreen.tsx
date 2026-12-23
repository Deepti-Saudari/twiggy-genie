"use client";

import { useState, type FormEvent } from "react";
import { APIError, createDemoUser, loginUser, registerUser } from "@/lib/api";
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
        <div>
          <div className="brand-mark">
            <span className="brand-dot">T</span>
            <span>Twiggy Genie</span>
          </div>
          <h1>Order food by talking naturally — safely and transparently.</h1>
          <p>
            Genie searches restaurants, checks menus, respects your saved diet and
            allergies, prepares an authoritative order preview, and waits for your
            explicit confirmation before placing any order.
          </p>
          <ul className="auth-features">
            <li>
              <span>&#10003;</span>
              <span>Backend-enforced diet, Jain, and allergen guardrails.</span>
            </li>
            <li>
              <span>&#10003;</span>
              <span>Live MCP tool activity so every action is visible.</span>
            </li>
            <li>
              <span>&#10003;</span>
              <span>Single-use confirmation IDs and separate high-value (&gt; ₹2,000) approval.</span>
            </li>
            <li>
              <span>&#10003;</span>
              <span>Multi-turn conversations with real SSE event streaming.</span>
            </li>
          </ul>
        </div>
        <div style={{ fontSize: "0.8rem", opacity: 0.72 }}>
          Powered by FastAPI, Official Python MCP SDK (Streamable HTTP), and Next.js.
        </div>
      </section>

      <section className="auth-card-wrap">
        <div className="auth-card">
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
              Quick Demo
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
                  ? "Start Ordering with Demo Profile"
                  : mode === "login"
                    ? "Sign In"
                    : "Create Account"}
            </button>
          </form>

          <p className="auth-note">
            {mode === "demo"
              ? "Creates an isolated session user via POST /api/eval/token. Token stays in this browser tab only."
              : "Bearer token is stored in tab-scoped sessionStorage and cleared on logout."}
          </p>
        </div>
      </section>
    </div>
  );
}
