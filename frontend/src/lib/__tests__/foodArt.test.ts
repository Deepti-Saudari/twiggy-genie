import { test } from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";

import {
  allPhotos,
  baseDishName,
  cuisinePhoto,
  dishPhoto,
  heroPhoto,
  monogram,
  priceBandLabel,
} from "../foodArt.ts";

const PUBLIC_DIR = fileURLToPath(new URL("../../../public", import.meta.url));

test("every dataset cuisine has a representative photo; unknown cuisines get none", () => {
  for (const c of ["South Indian", "North Indian", "Biryani", "Chinese", "Street Food", "Healthy", "Seafood", "Desserts"]) {
    assert.ok(cuisinePhoto(c), `missing photo for ${c}`);
  }
  assert.equal(cuisinePhoto("Martian"), null);
  assert.equal(cuisinePhoto(undefined), null);
});

test("dish photos only match the exact dish, ignoring size suffixes", () => {
  assert.equal(dishPhoto("Idli Sambar (Regular)")?.src, "/photos/dish-idli.webp");
  assert.equal(dishPhoto("Hyderabadi Chicken Biryani (Large)")?.src, "/photos/dish-chicken-biryani.webp");
  assert.equal(dishPhoto("Gulab Jamun (Combo)")?.src, "/photos/dish-gulab-jamun.webp");
  // Similar-sounding dishes must NOT borrow another dish's photo.
  assert.equal(dishPhoto("Medu Vada"), null);
  assert.equal(dishPhoto("Masala Dosa"), null);
  assert.equal(dishPhoto("Paneer Biryani"), null);
  assert.equal(dishPhoto("Egg Biryani (Special)"), null);
  assert.equal(dishPhoto("Paneer Butter Masala"), null);
  assert.equal(dishPhoto(""), null);
});

test("size suffixes are stripped but descriptive brackets are kept", () => {
  assert.equal(baseDishName("Masala Dosa (Large)"), "Masala Dosa");
  assert.equal(baseDishName("Veg Thali (Coastal) (Combo)"), "Veg Thali (Coastal)");
});

test("every catalogued photo exists locally and carries full attribution", () => {
  const photos = allPhotos();
  assert.ok(photos.length >= 20);
  assert.ok(photos.includes(heroPhoto()));
  for (const p of photos) {
    assert.match(p.src, /^\/photos\/[a-z0-9-]+\.webp$/);
    assert.ok(existsSync(`${PUBLIC_DIR}${p.src}`), `missing file ${p.src}`);
    assert.ok(p.alt.length > 5, `alt text for ${p.src}`);
    assert.ok(p.author && p.license && p.title, `attribution for ${p.src}`);
    assert.match(p.sourceUrl, /^https:\/\/commons\.wikimedia\.org\//);
    assert.match(p.license, /^(CC0|CC BY(-SA)? \d\.\d|Public domain)/);
  }
});

test("monogram and price band labels", () => {
  assert.equal(monogram("Masala Dosa (Large)"), "MD");
  assert.equal(monogram("Dabeli"), "DA");
  assert.equal(monogram(""), "TG");
  assert.equal(priceBandLabel(1), "₹");
  assert.equal(priceBandLabel(3), "₹₹₹");
  assert.equal(priceBandLabel(9), "₹₹₹₹");
  assert.equal(priceBandLabel(undefined), "");
});
