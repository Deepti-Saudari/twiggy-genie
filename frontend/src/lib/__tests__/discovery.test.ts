import { test } from "node:test";
import assert from "node:assert/strict";

import {
  cuisineSummary,
  discoveryQuery,
  featuredRestaurants,
  type DiscoveryRestaurant,
} from "../discovery.ts";

function r(id: string, rating: number, cuisine: string, open = true): DiscoveryRestaurant {
  return {
    id,
    name: id,
    city: "Hyderabad",
    cuisine,
    rating,
    price_band: 2,
    has_veg_options: true,
    availability: { is_orderable_now: open },
    delivery_eta: { total_eta_minutes: 30 },
  };
}

test("query uses the user's city and only diets the backend filter accepts", () => {
  assert.equal(discoveryQuery("Hyderabad", "veg"), "city=Hyderabad&diet=veg&limit=100");
  assert.equal(discoveryQuery(" Pune ", "jain", 12), "city=Pune&diet=jain&limit=12");
  // Non-vegetarians see everything; unknown diets are never sent.
  assert.equal(discoveryQuery("Delhi", "nonveg"), "city=Delhi&limit=100");
  assert.equal(discoveryQuery("Delhi", "keto"), "city=Delhi&limit=100");
  assert.equal(discoveryQuery("Delhi", null, 500), "city=Delhi&limit=100");
});

test("featured restaurants: open first, then by rating, stable on ties", () => {
  const items = [r("a", 4.2, "Chinese"), r("b", 4.9, "Biryani", false), r("c", 4.7, "Healthy"), r("d", 4.7, "Desserts")];
  assert.deepEqual(featuredRestaurants(items, 3).map((x) => x.id), ["c", "d", "a"]);
  assert.deepEqual(featuredRestaurants(items, 10).map((x) => x.id), ["c", "d", "a", "b"]);
  assert.deepEqual(featuredRestaurants([], 3), []);
});

test("cuisine summary counts only cuisines present in the results", () => {
  const items = [r("a", 4, "Chinese"), r("b", 4, "Biryani"), r("c", 4, "Chinese"), r("d", 4, " ")];
  assert.deepEqual(cuisineSummary(items), [
    { cuisine: "Chinese", count: 2 },
    { cuisine: "Biryani", count: 1 },
  ]);
});

import { dishesToTry, dishesToTryQuery, filterRestaurants, type DiscoveryDish } from "../discovery.ts";

function d(id: string, rating: number, price: number, safe: boolean | null = true): DiscoveryDish {
  return {
    id,
    restaurant_id: "R1",
    name: id,
    veg_type: "veg",
    jain_friendly: false,
    spice_level: 1,
    allergens: [],
    price,
    prep_minutes: 10,
    rating,
    is_safe_for_user: safe,
  };
}

test("filterRestaurants narrows by cuisine (case-insensitive) and open-now only", () => {
  const items = [r("A", 4.5, "Biryani"), r("B", 4.1, "Chinese", false), r("C", 4.8, "biryani", false)];
  assert.deepEqual(filterRestaurants(items, { cuisine: "Biryani" }).map((x) => x.id), ["A", "C"]);
  assert.deepEqual(filterRestaurants(items, { openOnly: true }).map((x) => x.id), ["A"]);
  assert.deepEqual(filterRestaurants(items, {}).map((x) => x.id), ["A", "B", "C"]);
});

test("dishesToTryQuery always asks the backend for safe dishes only", () => {
  const q = new URLSearchParams(dishesToTryQuery());
  assert.equal(q.get("safe_only"), "true");
  assert.equal(q.get("limit"), "40");
  assert.equal(new URLSearchParams(dishesToTryQuery(500)).get("limit"), "100");
});

test("dishesToTry ranks by rating then price and never returns an unsafe dish", () => {
  const picked = dishesToTry([d("low", 3.9, 100), d("unsafe", 5, 50, false), d("topCheap", 4.7, 120), d("topDear", 4.7, 300), d("unknown", 4.2, 90, null)], 3);
  assert.deepEqual(picked.map((x) => x.id), ["topCheap", "topDear", "unknown"]);
});

test("dishesToTry keeps only the best-rated size of each dish", () => {
  const sized = (id: string, name: string, rating: number) => ({ ...d(id, rating, 300), name });
  const picked = dishesToTry(
    [sized("a", "Veg Thali (Coastal) (Regular)", 4.7), sized("b", "Veg Thali (Coastal) (Large)", 4.6), sized("c", "Lemon Rice", 4.5)],
    4,
  );
  assert.deepEqual(picked.map((x) => x.id), ["a", "c"]);
});
