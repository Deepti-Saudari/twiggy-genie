// Data helpers for the Discover screen. Everything shown there comes from the
// existing read-only GET /api/restaurants endpoint; nothing is invented.

import { baseDishName } from "./foodArt.ts";

export interface DiscoveryRestaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  price_band: number;
  has_veg_options: boolean;
  availability?: { is_orderable_now?: boolean | null } | null;
  delivery_eta?: { total_eta_minutes?: number | null } | null;
}

export interface RestaurantListResponse {
  items: DiscoveryRestaurant[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export interface CuisineSummary {
  cuisine: string;
  count: number;
}

/** Diets the backend's `diet` filter understands; anything else is not sent. */
const FILTERABLE_DIETS = new Set(["veg", "jain", "egg", "eggetarian"]);

/** Query for the user's city, narrowed to restaurants that suit their diet. */
export function discoveryQuery(city: string, diet: string | null | undefined, limit = 100): string {
  const params = new URLSearchParams();
  if (city.trim()) params.set("city", city.trim());
  const normalizedDiet = (diet ?? "").trim().toLowerCase();
  if (FILTERABLE_DIETS.has(normalizedDiet)) params.set("diet", normalizedDiet);
  params.set("limit", String(Math.min(100, Math.max(1, Math.round(limit)))));
  return params.toString();
}

export function isOrderableNow(item: DiscoveryRestaurant): boolean {
  return item.availability?.is_orderable_now !== false;
}

/** Highest-rated first, open restaurants before closed ones (stable for ties). */
export function featuredRestaurants(items: DiscoveryRestaurant[], count = 6): DiscoveryRestaurant[] {
  return items
    .map((item, index) => ({ item, index }))
    .sort((a, b) => {
      const open = Number(isOrderableNow(b.item)) - Number(isOrderableNow(a.item));
      if (open !== 0) return open;
      const rating = (b.item.rating ?? 0) - (a.item.rating ?? 0);
      return rating !== 0 ? rating : a.index - b.index;
    })
    .slice(0, Math.max(0, count))
    .map(({ item }) => item);
}

/** Cuisines actually available in the results, most restaurants first. */
export function cuisineSummary(items: DiscoveryRestaurant[]): CuisineSummary[] {
  const counts = new Map<string, number>();
  for (const item of items) {
    const cuisine = (item.cuisine ?? "").trim();
    if (cuisine) counts.set(cuisine, (counts.get(cuisine) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([cuisine, count]) => ({ cuisine, count }))
    .sort((a, b) => b.count - a.count || a.cuisine.localeCompare(b.cuisine));
}

/** Client-side narrowing of the already-fetched list (no new data, no extra request). */
export function filterRestaurants(
  items: DiscoveryRestaurant[],
  filter: { cuisine?: string | null; openOnly?: boolean },
): DiscoveryRestaurant[] {
  const cuisine = (filter.cuisine ?? "").trim().toLowerCase();
  return items.filter(
    (item) =>
      (!cuisine || (item.cuisine ?? "").trim().toLowerCase() === cuisine) &&
      (!filter.openOnly || isOrderableNow(item)),
  );
}

// ---------------------------------------------------------------------------
// "Dishes to try": one restaurant's real menu (existing read-only
// GET /api/restaurants/{id}/menu), asked for with safe_only=true so the
// backend itself drops anything that breaks the signed-in user's diet or
// allergen rules.

export interface DiscoveryDish {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  is_safe_for_user?: boolean | null;
  safety_blocks?: string[];
}

export interface RestaurantMenuResponse {
  restaurant: DiscoveryRestaurant;
  items: DiscoveryDish[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
}

export function dishesToTryQuery(limit = 40): string {
  const params = new URLSearchParams();
  params.set("safe_only", "true");
  params.set("limit", String(Math.min(100, Math.max(1, Math.round(limit)))));
  return params.toString();
}

/**
 * Highest-rated dishes first (cheaper first on ties); never anything flagged
 * unsafe, and only one size of each dish (e.g. "(Regular)" vs "(Large)").
 */
export function dishesToTry(items: DiscoveryDish[], count = 4): DiscoveryDish[] {
  const seen = new Set<string>();
  return items
    .filter((dish) => dish.is_safe_for_user !== false)
    .map((dish, index) => ({ dish, index }))
    .sort(
      (a, b) =>
        (b.dish.rating ?? 0) - (a.dish.rating ?? 0) ||
        (a.dish.price ?? 0) - (b.dish.price ?? 0) ||
        a.index - b.index,
    )
    .filter(({ dish }) => {
      const key = baseDishName(dish.name).toLowerCase();
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, Math.max(0, count))
    .map(({ dish }) => dish);
}
