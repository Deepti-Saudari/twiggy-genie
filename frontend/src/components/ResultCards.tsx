"use client";

import { useEffect, useState } from "react";
import { cuisinePhoto, cuisineTone, dishPhoto, priceBandLabel } from "@/lib/foodArt";
import { formatINR, type ToolTrace } from "@/lib/types";
import { FoodImage } from "./FoodImage";

/**
 * Visual cards for restaurants and dishes Genie found, read from the existing
 * search_restaurants / get_menu tool results already in the message. Nothing
 * here calls the API: buttons only send an ordinary chat message through the
 * normal Genie flow, so every backend and agent safeguard still applies.
 */

interface ResultCardsProps {
  traces: ToolTrace[];
  busy: boolean;
  onAsk: (prompt: string) => void;
}

type Json = Record<string, unknown>;

const MAX_RESTAURANTS = 6;
const MAX_DISHES = 8;

function asObject(value: unknown): Json | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Json) : null;
}

function asArray(value: unknown): Json[] {
  return Array.isArray(value) ? value.map(asObject).filter((v): v is Json => v !== null) : [];
}

function str(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function latestData(traces: ToolTrace[], toolName: string): Json | null {
  for (let i = traces.length - 1; i >= 0; i -= 1) {
    const t = traces[i];
    if (t.tool_name !== toolName || t.is_error || t.status === "error" || t.status === "running") continue;
    const data = asObject(t.data);
    if (data && asArray(data.items).length > 0) return data;
  }
  return null;
}

/** Backend codes ("DIET_VIOLATION:not_veg", "JAIN_VIOLATION", "ALLERGEN_CONFLICT:dairy") -> short labels. */
function describeBlocks(blocks: string[]): string {
  const labels = blocks.map((block) => {
    const [kind, detail = ""] = block.split(":");
    const k = kind.toUpperCase();
    if (k.includes("ALLERGEN")) return detail ? `contains ${detail.replace(/_/g, " ")}` : "allergen";
    if (k.includes("JAIN")) return "not Jain";
    if (k.includes("DIET")) return "conflicts with your diet";
    return kind.toLowerCase().replace(/_/g, " ");
  });
  return Array.from(new Set(labels)).join(", ");
}

function VegMark({ vegType }: { vegType: string }) {
  const kind = vegType === "veg" ? "veg" : vegType === "egg" ? "egg" : vegType === "nonveg" ? "nonveg" : "";
  if (!kind) return null;
  const label = kind === "veg" ? "Vegetarian" : kind === "egg" ? "Contains egg" : "Non-vegetarian";
  return <span className={`veg-mark ${kind}`} title={label} aria-label={label} role="img" />;
}

function Star() {
  return (
    <svg viewBox="0 0 20 20" width="12" height="12" aria-hidden="true" focusable="false">
      <path d="m10 1.8 2.5 5.3 5.8.7-4.3 4 1.1 5.7L10 14.7l-5.1 2.8L6 11.8l-4.3-4 5.8-.7L10 1.8Z" fill="currentColor" />
    </svg>
  );
}

/** Spice level 0-5 as five small marks, with a text equivalent for assistive tech. */
function SpiceLevel({ level }: { level: number }) {
  const value = Math.max(0, Math.min(5, Math.round(level)));
  return (
    <span className="tag tag-spice" title={`Spice level ${value} of 5`}>
      <span className="sr-only">Spice level {value} of 5</span>
      <span className="spice-dots" aria-hidden="true">
        {Array.from({ length: 5 }, (_, i) => (
          <span key={i} className={i < value ? "on" : ""} />
        ))}
      </span>
      <span aria-hidden="true">Spice</span>
    </span>
  );
}

function RestaurantCard({ item, busy, onAsk, index }: { item: Json; busy: boolean; onAsk: (p: string) => void; index: number }) {
  const id = str(item.id);
  const name = str(item.name) || id;
  const cuisine = str(item.cuisine);
  const rating = num(item.rating);
  const band = priceBandLabel(num(item.price_band));
  const eta = num(asObject(item.delivery_eta)?.total_eta_minutes);
  const availability = asObject(item.availability);
  const orderable = availability ? availability.is_orderable_now !== false : true;
  const topDishes = asArray(item.top_matching_dishes)
    .map((d) => str(d.name))
    .filter(Boolean)
    .slice(0, 2);

  return (
    <article className="result-card" style={{ animationDelay: `${Math.min(index, 6) * 45}ms` }}>
      <FoodImage
        photo={cuisinePhoto(cuisine)}
        name={cuisine || name}
        tone={cuisineTone(cuisine)}
        caption={cuisine ? `${cuisine} · representative photo` : undefined}
      />
      <div className="result-body">
        <div className="result-title-row">
          <h4 className="result-title">{name}</h4>
          {rating !== null && (
            <span className="rating-chip" aria-label={`Rated ${rating.toFixed(1)} out of 5`}>
              <Star /> {rating.toFixed(1)}
            </span>
          )}
        </div>
        <div className="result-meta">
          {[cuisine, str(item.city), band].filter(Boolean).join(" · ")}
        </div>
        <div className="result-tags">
          {eta !== null && <span className="tag">{eta} min</span>}
          {item.has_veg_options === true && <span className="tag tag-veg">Veg options</span>}
          {!orderable && <span className="tag tag-closed">Closed now</span>}
        </div>
        {topDishes.length > 0 && <div className="result-note">Try: {topDishes.join(", ")}</div>}
        <button
          type="button"
          className="btn btn-secondary btn-sm result-action"
          disabled={busy || !id}
          onClick={() => onAsk(`Show me the menu of ${name} (${id})`)}
          aria-label={`View menu of ${name}`}
        >
          View menu
        </button>
      </div>
    </article>
  );
}

function DishCard({
  item,
  cuisine,
  busy,
  onAsk,
  index,
}: {
  item: Json;
  cuisine: string;
  busy: boolean;
  onAsk: (p: string) => void;
  index: number;
}) {
  const [requested, setRequested] = useState(false);
  useEffect(() => {
    if (!requested) return;
    const handle = window.setTimeout(() => setRequested(false), 1800);
    return () => window.clearTimeout(handle);
  }, [requested]);

  const id = str(item.id);
  const name = str(item.name) || id;
  const price = num(item.price);
  const spice = num(item.spice_level) ?? 0;
  const allergens = Array.isArray(item.allergens) ? item.allergens.filter((a): a is string => typeof a === "string") : [];
  const unsafe = item.is_safe_for_user === false;
  const blocks = Array.isArray(item.safety_blocks) ? item.safety_blocks.filter((b): b is string => typeof b === "string") : [];

  return (
    <article className={`result-card dish ${unsafe ? "is-unsafe" : ""}`} style={{ animationDelay: `${Math.min(index, 8) * 40}ms` }}>
      <FoodImage photo={dishPhoto(name)} name={name} tone={cuisineTone(cuisine)} />
      <div className="result-body">
        <div className="result-title-row">
          <h4 className="result-title">
            <VegMark vegType={str(item.veg_type)} /> {name}
          </h4>
          {price !== null && <span className="price-chip">{formatINR(price)}</span>}
        </div>
        <div className="result-tags">
          {item.jain_friendly === true && <span className="tag tag-veg">Jain</span>}
          {spice > 0 && <SpiceLevel level={spice} />}
          {num(item.prep_minutes) !== null && <span className="tag">{num(item.prep_minutes)} min prep</span>}
        </div>
        <div className="result-note">
          {allergens.length > 0 ? `Contains: ${allergens.join(", ")}` : "No listed allergens"}
        </div>
        {unsafe ? (
          <div className="tag tag-closed result-action" role="note">
            Not for your profile{blocks.length > 0 ? ` · ${describeBlocks(blocks)}` : ""}
          </div>
        ) : (
          <button
            type="button"
            className={`btn btn-primary btn-sm result-action ${requested ? "is-requested" : ""}`}
            disabled={busy || !id || requested}
            onClick={() => {
              setRequested(true);
              onAsk(`Add ${name} (${id}) to my cart`);
            }}
            aria-label={`Ask Genie to add ${name}`}
          >
            {requested ? "Asked Genie" : "Add"}
          </button>
        )}
      </div>
    </article>
  );
}

export function ResultCards({ traces, busy, onAsk }: ResultCardsProps) {
  const search = latestData(traces, "search_restaurants");
  const menu = latestData(traces, "get_menu");
  if (!search && !menu) return null;

  const restaurants = search ? asArray(search.items) : [];
  const menuRestaurant = menu ? asObject(menu.restaurant) : null;
  const dishes = menu ? asArray(menu.items) : [];
  const menuCuisine = str(menuRestaurant?.cuisine);

  return (
    <div className="result-cards">
      {restaurants.length > 0 && (
        <section aria-label="Restaurants Genie found">
          <div className="result-heading">
            <span>Restaurants</span>
            <span className="result-count">
              {restaurants.length > MAX_RESTAURANTS
                ? `Top ${MAX_RESTAURANTS} of ${restaurants.length}`
                : `${restaurants.length} found`}
            </span>
          </div>
          <div className="result-grid">
            {restaurants.slice(0, MAX_RESTAURANTS).map((item, index) => (
              <RestaurantCard key={str(item.id) || index} item={item} busy={busy} onAsk={onAsk} index={index} />
            ))}
          </div>
        </section>
      )}
      {dishes.length > 0 && (
        <section aria-label="Menu dishes">
          <div className="result-heading">
            <span>{menuRestaurant ? `Menu · ${str(menuRestaurant.name)}` : "Menu"}</span>
            <span className="result-count">
              {dishes.length > MAX_DISHES ? `Showing ${MAX_DISHES} of ${dishes.length}` : `${dishes.length} dishes`}
            </span>
          </div>
          <div className="result-grid">
            {dishes.slice(0, MAX_DISHES).map((item, index) => (
              <DishCard
                key={str(item.id) || index}
                item={item}
                cuisine={menuCuisine}
                busy={busy}
                onAsk={onAsk}
                index={index}
              />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
