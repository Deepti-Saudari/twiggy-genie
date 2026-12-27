"use client";

import { useEffect, useRef, useState, type RefObject } from "react";
import { APIError, fetchRestaurantMenu, fetchRestaurants, type SuggestionsResponse } from "@/lib/api";
import {
  cuisineSummary,
  discoveryQuery,
  dishesToTry,
  dishesToTryQuery,
  featuredRestaurants,
  filterRestaurants,
  isOrderableNow,
  type DiscoveryDish,
  type DiscoveryRestaurant,
} from "@/lib/discovery";
import {
  cuisinePhoto,
  cuisineTone,
  dishPhoto,
  priceBandLabel,
} from "@/lib/foodArt";
import { formatDietLabel, formatINR, type UserProfile } from "@/lib/types";
import { FALLBACK_PROMPTS } from "@/lib/fallbackPrompts";
import { FoodImage } from "./FoodImage";
import { ArrowIcon } from "./Icons";
import { PhotoCredits } from "./PhotoCredits";

interface DiscoverHomeProps {
  token: string;
  user: UserProfile;
  suggestions: SuggestionsResponse | null;
  busy: boolean;
  /** Sends an ordinary chat message to Genie (every backend safeguard still applies). */
  onAsk: (prompt: string) => void;
  /** Kept for the parent's API; the hero no longer has its own ask box. */
  onFocusComposer?: () => void;
  onAuthError: () => void;
}

type LoadState =
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "ready"; items: DiscoveryRestaurant[]; total: number };

type DishState =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "ready"; restaurant: DiscoveryRestaurant; dishes: DiscoveryDish[] }
  | { kind: "unavailable" };

const FEATURED_COUNT = 6;
const DISHES_COUNT = 4;

function Star() {
  return (
    <svg viewBox="0 0 20 20" width="12" height="12" aria-hidden="true" focusable="false">
      <path d="m10 1.8 2.5 5.3 5.8.7-4.3 4 1.1 5.7L10 14.7l-5.1 2.8L6 11.8l-4.3-4 5.8-.7L10 1.8Z" fill="currentColor" />
    </svg>
  );
}

function vegLabel(vegType: string): string {
  const v = vegType.toLowerCase();
  if (v === "veg") return "Veg";
  if (v === "egg") return "Egg";
  return "Non-veg";
}

/**
 * Scroll-reveal: sections marked `.reveal` fade and rise in as they enter the
 * viewport. Purely presentational; content is never hidden without JS or when
 * the user prefers reduced motion.
 */
function useScrollReveal(rootRef: RefObject<HTMLDivElement | null>, deps: unknown[]) {
  useEffect(() => {
    const root = rootRef.current;
    if (!root || typeof IntersectionObserver === "undefined") return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    root.classList.add("reveal-on");
    const observer = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            observer.unobserve(entry.target);
          }
        }
      },
      { threshold: 0.08, rootMargin: "0px 0px -6% 0px" },
    );
    root.querySelectorAll(".reveal:not(.is-visible)").forEach((el) => observer.observe(el));
    return () => observer.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}

/** Hero greeting from the backend's meal period ("breakfast", "lunch", "evening snacks", ...). */
function greetingFor(mealPeriod: string | undefined): string {
  if (mealPeriod === "breakfast") return "Good morning";
  if (mealPeriod === "lunch") return "Good afternoon";
  if (mealPeriod === "evening snacks" || mealPeriod === "dinner") return "Good evening";
  return "Hello";
}

export function DiscoverHome({
  token,
  user,
  suggestions,
  busy,
  onAsk,
  onAuthError,
}: DiscoverHomeProps) {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [dishState, setDishState] = useState<DishState>({ kind: "idle" });
  const [attempt, setAttempt] = useState(0);
  const [cuisineFilter, setCuisineFilter] = useState<string | null>(null);
  const [openOnly, setOpenOnly] = useState(false);
  const rootRef = useRef<HTMLDivElement | null>(null);
  // Parents pass a fresh callback each render; keep it out of the fetch effect's dependencies.
  const onAuthErrorRef = useRef(onAuthError);
  onAuthErrorRef.current = onAuthError;

  useEffect(() => {
    const controller = new AbortController();
    setState({ kind: "loading" });
    setCuisineFilter(null);
    fetchRestaurants(token, discoveryQuery(user.city, user.diet), controller.signal)
      .then((res) => setState({ kind: "ready", items: res.items, total: res.total }))
      .catch((err) => {
        if (controller.signal.aborted) return;
        if (err instanceof APIError && err.status === 401) {
          onAuthErrorRef.current();
          return;
        }
        setState({
          kind: "error",
          message: err instanceof Error ? err.message : "Could not load restaurants.",
        });
      });
    return () => controller.abort();
  }, [token, user.city, user.diet, attempt]);

  // "Dishes to try": the real menu of the top-rated restaurant that is open now,
  // filtered server-side to dishes safe for this user.
  const topOpen =
    state.kind === "ready" ? featuredRestaurants(state.items, 1).find(isOrderableNow) ?? null : null;
  const topOpenId = topOpen?.id ?? null;
  const allergenKey = user.allergens.join(",");

  useEffect(() => {
    if (!topOpenId) {
      setDishState({ kind: "idle" });
      return;
    }
    const controller = new AbortController();
    setDishState({ kind: "loading" });
    fetchRestaurantMenu(token, topOpenId, dishesToTryQuery(), controller.signal)
      .then((res) => {
        const dishes = dishesToTry(res.items, DISHES_COUNT);
        // A single card looks unfinished; show the section only with real variety.
        setDishState(
          dishes.length >= 2 ? { kind: "ready", restaurant: res.restaurant, dishes } : { kind: "unavailable" },
        );
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        // Optional section: if it can't load, it simply isn't shown.
        setDishState({ kind: "unavailable" });
      });
    return () => controller.abort();
  }, [token, topOpenId, user.diet, allergenKey]);

  useScrollReveal(rootRef, [state.kind, dishState.kind]);

  const firstName = (user.name || "").trim().split(/\s+/)[0];
  const mealPeriod = suggestions?.meal_period;
  const prompts = suggestions?.prompts?.length ? suggestions.prompts : FALLBACK_PROMPTS;
  const dietFiltered = ["veg", "jain", "egg", "eggetarian"].includes(user.diet.toLowerCase());

  const cuisines = state.kind === "ready" ? cuisineSummary(state.items) : [];
  const visible =
    state.kind === "ready"
      ? featuredRestaurants(filterRestaurants(state.items, { cuisine: cuisineFilter, openOnly }), FEATURED_COUNT)
      : [];

  return (
    <div className="empty-state discover" ref={rootRef}>
      <section className="rose-hero" aria-labelledby="discover-title">
        <div className="rose-hero-text">
          <span className="eyebrow">
            {firstName ? `${greetingFor(mealPeriod)}, ${firstName}` : "Your AI food concierge"}
          </span>
          <h2 id="discover-title" className="display-title">
            A little magic. <em>A lot of flavour.</em>
          </h2>
          <p className="discover-lede">
            Real menus in {user.city}, checked against your {formatDietLabel(user.diet).toLowerCase()} profile
            {user.allergens.length > 0 ? ` and ${user.allergens.join(", ")} allergies` : ""}. Nothing is ordered
            until you confirm the preview.
          </p>
        </div>
      </section>

      <div className="discover-body">
        <section className="quick-ideas" aria-label="Quick ideas">
          <span className="section-kicker">Quick ideas</span>
          {suggestions && (
            <p className="context-line">
              {suggestions.meal_period.charAt(0).toUpperCase() + suggestions.meal_period.slice(1)} time in{" "}
              {user.city}
              {suggestions.weather
                ? ` · ${suggestions.weather.temperature_c}°C, ${suggestions.weather.condition}`
                : ""}
              {suggestions.has_order_history ? " · picks based on your past orders" : ""}
            </p>
          )}
          <div className="starter-grid">
            {prompts.map((prompt) => (
              <button
                key={prompt}
                type="button"
                className="starter-btn"
                disabled={busy}
                onClick={() => onAsk(prompt)}
              >
                {prompt}
              </button>
            ))}
          </div>
        </section>

        <section className="discover-section reveal" aria-labelledby="featured-title">
          <div className="section-head">
            <div>
              <span className="section-kicker">Featured</span>
              <h3 id="featured-title">
                Top rated in <em>{user.city}</em>
              </h3>
            </div>
            {state.kind === "ready" && state.total > 0 && (
              <span className="section-note">
                {state.total} {state.total === 1 ? "restaurant" : "restaurants"}
                {dietFiltered ? ` with ${formatDietLabel(user.diet).toLowerCase()} options` : ""}
              </span>
            )}
          </div>

          {state.kind === "ready" && state.items.length > 0 && (
            <div className="filter-bar" role="group" aria-label="Filter featured restaurants">
              <button
                type="button"
                className={`filter-chip ${cuisineFilter === null ? "is-active" : ""}`}
                aria-pressed={cuisineFilter === null}
                onClick={() => setCuisineFilter(null)}
              >
                All cuisines
              </button>
              {cuisines.map(({ cuisine }) => (
                <button
                  key={cuisine}
                  type="button"
                  className={`filter-chip ${cuisineFilter === cuisine ? "is-active" : ""}`}
                  aria-pressed={cuisineFilter === cuisine}
                  onClick={() => setCuisineFilter((prev) => (prev === cuisine ? null : cuisine))}
                >
                  {cuisine}
                </button>
              ))}
              <span className="filter-divider" aria-hidden="true" />
              <button
                type="button"
                className={`filter-chip ${openOnly ? "is-active" : ""}`}
                aria-pressed={openOnly}
                onClick={() => setOpenOnly((v) => !v)}
              >
                Open now
              </button>
            </div>
          )}

          {state.kind === "loading" && (
            <div className="featured-grid" role="status" aria-label="Loading restaurants">
              {Array.from({ length: 3 }, (_, i) => (
                <div key={i} className="skeleton-card" aria-hidden="true">
                  <span className="skeleton-photo" />
                  <span className="skeleton-line" />
                  <span className="skeleton-line short" />
                </div>
              ))}
            </div>
          )}

          {state.kind === "error" && (
            <div className="discover-message" role="status">
              <span>Restaurants couldn&apos;t be loaded right now. {state.message}</span>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => setAttempt((n) => n + 1)}>
                Try again
              </button>
            </div>
          )}

          {state.kind === "ready" && state.items.length === 0 && (
            <div className="discover-message" role="status">
              No restaurants in {user.city} match your profile yet. Ask Genie for ideas below.
            </div>
          )}

          {state.kind === "ready" && state.items.length > 0 && visible.length === 0 && (
            <div className="discover-message" role="status">
              Nothing matches these filters right now.
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  setCuisineFilter(null);
                  setOpenOnly(false);
                }}
              >
                Clear filters
              </button>
            </div>
          )}

          {visible.length > 0 && (
            <div className="featured-grid" key={`${cuisineFilter ?? "all"}-${openOnly}`}>
              {visible.map((r, index) => {
                const open = isOrderableNow(r);
                const eta = r.delivery_eta?.total_eta_minutes;
                return (
                  <article
                    key={r.id}
                    className={`featured-card ${open ? "" : "is-closed"}`}
                    style={{ animationDelay: `${index * 70}ms` }}
                  >
                    <FoodImage
                      photo={cuisinePhoto(r.cuisine)}
                      name={r.cuisine || r.name}
                      tone={cuisineTone(r.cuisine)}
                      caption={`${r.cuisine} · representative photo`}
                    />
                    <div className="featured-body">
                      <div className="featured-title-row">
                        <h4>{r.name}</h4>
                        <span className="rating-chip" aria-label={`Rated ${r.rating.toFixed(1)} out of 5`}>
                          <Star /> {r.rating.toFixed(1)}
                        </span>
                      </div>
                      <div className="featured-meta">
                        {[r.cuisine, priceBandLabel(r.price_band)].filter(Boolean).join(" · ")}
                      </div>
                      <div className="result-tags">
                        {typeof eta === "number" && <span className="tag">{eta} min</span>}
                        {r.has_veg_options && <span className="tag tag-veg">Veg options</span>}
                        {!open && <span className="tag tag-closed">Closed now</span>}
                      </div>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm featured-action"
                        disabled={busy}
                        onClick={() => onAsk(`Show me the menu of ${r.name} (${r.id})`)}
                        aria-label={`Ask Genie for the menu of ${r.name}`}
                      >
                        See the menu <ArrowIcon size={14} />
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        {dishState.kind === "ready" && (
          <section className="discover-section dishes-section reveal" aria-labelledby="dishes-title">
            <div className="section-head">
              <div>
                <span className="section-kicker">Dishes to try</span>
                <h3 id="dishes-title">
                  From the kitchen at <em>{dishState.restaurant.name}</em>
                </h3>
              </div>
              <span className="section-note">
                Its highest-rated dishes that fit your {formatDietLabel(user.diet).toLowerCase()} profile
              </span>
            </div>
            <div className="dish-strip">
              {dishState.dishes.map((dish, index) => (
                <article key={dish.id} className="dish-tile" style={{ animationDelay: `${index * 80}ms` }}>
                  <FoodImage photo={dishPhoto(dish.name)} name={dish.name} tone={cuisineTone(dishState.restaurant.cuisine)} />
                  <div className="dish-tile-body">
                    <div className="dish-tile-top">
                      <h4>{dish.name}</h4>
                      <span className="dish-price">{formatINR(dish.price)}</span>
                    </div>
                    <div className="result-tags">
                      <span className={`tag ${dish.veg_type.toLowerCase() === "veg" ? "tag-veg" : ""}`}>
                        {vegLabel(dish.veg_type)}
                      </span>
                      {dish.jain_friendly && <span className="tag tag-veg">Jain</span>}
                      <span className="tag" aria-label={`Dish rated ${dish.rating.toFixed(1)} out of 5`}>
                        <Star /> {dish.rating.toFixed(1)}
                      </span>
                    </div>
                    <p className="dish-tile-allergens">
                      {dish.allergens.length ? `Contains: ${dish.allergens.join(", ")}` : "No listed allergens"}
                    </p>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm dish-tile-add"
                      disabled={busy}
                      onClick={() => onAsk(`Add ${dish.name} (${dish.id}) to my cart`)}
                      aria-label={`Ask Genie to add ${dish.name}`}
                    >
                      Add with Genie
                    </button>
                  </div>
                </article>
              ))}
            </div>
          </section>
        )}

        {cuisines.length > 0 && (
          <section className="discover-section reveal" aria-labelledby="cuisines-title">
            <div className="section-head">
              <div>
                <span className="section-kicker">Explore</span>
                <h3 id="cuisines-title">
                  Cuisines in <em>{user.city}</em>
                </h3>
              </div>
            </div>
            <div className="cuisine-grid">
              {cuisines.map(({ cuisine, count }, index) => (
                <button
                  key={cuisine}
                  type="button"
                  className="cuisine-tile"
                  disabled={busy}
                  style={{ animationDelay: `${index * 60}ms` }}
                  onClick={() => onAsk(`Find ${cuisine} restaurants in ${user.city}`)}
                  aria-label={`Ask Genie for ${cuisine} restaurants (${count} in ${user.city})`}
                >
                  <FoodImage photo={cuisinePhoto(cuisine)} name={cuisine} tone={cuisineTone(cuisine)} />
                  <span className="cuisine-tile-text">
                    <span className="cuisine-name">{cuisine}</span>
                    <span className="cuisine-count">
                      {count} {count === 1 ? "place" : "places"}
                    </span>
                  </span>
                </button>
              ))}
            </div>
          </section>
        )}

        <PhotoCredits />
      </div>
    </div>
  );
}
