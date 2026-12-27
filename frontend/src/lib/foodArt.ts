// Food photography for the discovery screen, restaurant cards and dish cards.
//
// Every photo is an openly licensed image from Wikimedia Commons, cropped to 4:3,
// resized and stored locally in /public/photos (the Content-Security-Policy only
// allows same-origin images). Attribution for each one is rendered in the app's
// "Photo credits" panel and listed in public/photos/CREDITS.md.
//
// Honesty rules:
// - Cuisine photos are labelled as representative of the cuisine, never as a
//   photo of a particular restaurant.
// - A dish only gets a photo when the photo's own Commons description is that
//   dish. Every other dish gets an image-free card. Nothing is guessed.

export interface FoodPhoto {
  src: string;
  alt: string;
  title: string;
  author: string;
  license: string;
  licenseUrl: string;
  sourceUrl: string;
}

export const PHOTOS = {
  "hero-thali": {
    src: "/photos/hero-thali.webp",
    alt: "A home-style vegetarian thali on a banana leaf, with small bowls of curries and chutneys",
    title: "Chitpavan Brahmin Thali.jpg",
    author: "Kashmira3091",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Chitpavan_Brahmin_Thali.jpg",
  },
  "cuisine-south-indian": {
    src: "/photos/cuisine-south-indian.webp",
    alt: "A South Indian feast served on a banana leaf",
    title: "Indian traditional feast.jpg",
    author: "Deepak Official Id",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Indian_traditional_feast.jpg",
  },
  "cuisine-north-indian": {
    src: "/photos/cuisine-north-indian.webp",
    alt: "Kadai paneer in a copper kadai, served with naan",
    title: "Kadai Paneer (15913018051).jpg",
    author: "Yummy O Yummy",
    license: "CC BY 2.0",
    licenseUrl: "https://creativecommons.org/licenses/by/2.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Kadai_Paneer_(15913018051).jpg",
  },
  "cuisine-biryani": {
    src: "/photos/cuisine-biryani.webp",
    alt: "Chicken biryani served in a clay pot",
    title: "Chicken Biriyani - Mughlai cuisine-2.jpg",
    author: "Sarkar Sayantan",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Chicken_Biriyani_-_Mughlai_cuisine-2.jpg",
  },
  "cuisine-chinese": {
    src: "/photos/cuisine-chinese.webp",
    alt: "Crisp manchurian balls served on lettuce",
    title: "Manchurian balls with dip.jpg",
    author: "Sarath prudhvi",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Manchurian_balls_with_dip.jpg",
  },
  "cuisine-street-food": {
    src: "/photos/cuisine-street-food.webp",
    alt: "Pav bhaji with buttered pav, onion and lime",
    title: "Paav Bhaaji.JPG",
    author: "Vedicankesh",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Paav_Bhaaji.JPG",
  },
  "cuisine-healthy": {
    src: "/photos/cuisine-healthy.webp",
    alt: "A fresh garden salad",
    title: "10 minute Recipe for a Healthy Garden Salad.jpg",
    author: "FitTasteTic",
    license: "CC BY-SA 2.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/2.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:10_minute_Recipe_for_a_Healthy_Garden_Salad.jpg",
  },
  "cuisine-seafood": {
    src: "/photos/cuisine-seafood.webp",
    alt: "A home-cooked Bengali catfish curry",
    title: "Catfish Curry - Barrackpore - North 24 Parganas 2015-05-24 1188.JPG",
    author: "Biswarup Ganguly",
    license: "CC BY 3.0",
    licenseUrl: "https://creativecommons.org/licenses/by/3.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Catfish_Curry_-_Barrackpore_-_North_24_Parganas_2015-05-24_1188.JPG",
  },
  "cuisine-desserts": {
    src: "/photos/cuisine-desserts.webp",
    alt: "Gulab jamun and milk cake with Diwali lamps",
    title: "Diwali greetings shot with Gulab Jamun and Milk Cake.jpg",
    author: "Sayantan Sarkar",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Diwali_greetings_shot_with_Gulab_Jamun_and_Milk_Cake.jpg",
  },
  "dish-idli": {
    src: "/photos/dish-idli.webp",
    alt: "Idli and vada with sambar and coconut chutney",
    title: "Idli & Vada.jpg",
    author: "Amol Sinha",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Idli_%26_Vada.jpg",
  },
  "dish-rava-upma": {
    src: "/photos/dish-rava-upma.webp",
    alt: "Rava upma made with semolina",
    title: "Indian Upma.JPG",
    author: "Intodustin",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Indian_Upma.JPG",
  },
  "dish-lemon-rice": {
    src: "/photos/dish-lemon-rice.webp",
    alt: "Lemon rice",
    title: "Lemon Rice in Kerala.jpg",
    author: "Ganesh Gore",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Lemon_Rice_in_Kerala.jpg",
  },
  "dish-dal-makhani": {
    src: "/photos/dish-dal-makhani.webp",
    alt: "Dal makhani garnished with cream and nuts",
    title: "Dal Makhani..JPG",
    author: "Miansari66",
    license: "CC0",
    licenseUrl: "http://creativecommons.org/publicdomain/zero/1.0/deed.en",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Dal_Makhani..JPG",
  },
  "dish-kadai-paneer": {
    src: "/photos/dish-kadai-paneer.webp",
    alt: "Kadai paneer with capsicum",
    title: "Panner Kadai.JPG",
    author: "Zeel Patel",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Panner_Kadai.JPG",
  },
  "dish-chicken-biryani": {
    src: "/photos/dish-chicken-biryani.webp",
    alt: "Chicken biryani",
    title: "Biryani from Hotel Sapphire, Thrissur.jpg",
    author: "Vis M",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Biryani_from_Hotel_Sapphire,_Thrissur.jpg",
  },
  "dish-veg-manchurian": {
    src: "/photos/dish-veg-manchurian.webp",
    alt: "Veg manchurian in gravy",
    title: "Manchurian.jpg",
    author: "Mahato Rohit",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Manchurian.jpg",
  },
  "dish-pani-puri": {
    src: "/photos/dish-pani-puri.webp",
    alt: "Pani puri around a bowl of spiced water",
    title: "202402172037 IMG 4214.jpg",
    author: "ウィ貴公子",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:202402172037_IMG_4214.jpg",
  },
  "dish-vada-pav": {
    src: "/photos/dish-vada-pav.webp",
    alt: "Vada pav with a fried green chilli",
    title: "Vada Pav-Indian street food.JPG",
    author: "Rutvi Mistry",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Vada_Pav-Indian_street_food.JPG",
  },
  "dish-bhel-puri": {
    src: "/photos/dish-bhel-puri.webp",
    alt: "Bhel puri",
    title: "CHATPATI BHELPURI.JPG",
    author: "Aarti tripathi pandey",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:CHATPATI_BHELPURI.JPG",
  },
  "dish-quinoa-salad": {
    src: "/photos/dish-quinoa-salad.webp",
    alt: "A quinoa salad with tomato and herbs",
    title: "2019-02-04 салата табуле с киноа.jpg",
    author: "H.hristov",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:2019-02-04_%D1%81%D0%B0%D0%BB%D0%B0%D1%82%D0%B0_%D1%82%D0%B0%D0%B1%D1%83%D0%BB%D0%B5_%D1%81_%D0%BA%D0%B8%D0%BD%D0%BE%D0%B0.jpg",
  },
  "dish-rasmalai": {
    src: "/photos/dish-rasmalai.webp",
    alt: "Rasmalai in sweetened cream with pistachio",
    title: "Ras Malai 2.JPG",
    author: "Shaharbano",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Ras_Malai_2.JPG",
  },
  "dish-gulab-jamun": {
    src: "/photos/dish-gulab-jamun.webp",
    alt: "Gulab jamun in a glass bowl",
    title: "Gulaab Jamun..jpg",
    author: "Sohini Kumar",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Gulaab_Jamun..jpg",
  },
  "dish-brownie": {
    src: "/photos/dish-brownie.webp",
    alt: "A chocolate brownie",
    title: "Brownie dessert (43110731564).jpg",
    author: "Ella Olsson from Stockholm, Sweden",
    license: "CC BY 2.0",
    licenseUrl: "https://creativecommons.org/licenses/by/2.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:Brownie_dessert_(43110731564).jpg",
  },
  "dish-butter-chicken": {
    src: "/photos/dish-butter-chicken.webp",
    alt: "Butter chicken with garlic naan",
    title: "CreamyButterChicken.jpg",
    author: "Amar Nath Adak",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0",
    sourceUrl: "https://commons.wikimedia.org/wiki/File:CreamyButterChicken.jpg",
  },
} satisfies Record<string, FoodPhoto>;

export type PhotoSlug = keyof typeof PHOTOS;

const CUISINE_PHOTOS: Record<string, PhotoSlug> = {
  "south indian": "cuisine-south-indian",
  "north indian": "cuisine-north-indian",
  biryani: "cuisine-biryani",
  chinese: "cuisine-chinese",
  "street food": "cuisine-street-food",
  healthy: "cuisine-healthy",
  seafood: "cuisine-seafood",
  desserts: "cuisine-desserts",
};

// Matched against the dish name with any "(Large)" / "(Combo)" style suffix removed.
const DISH_PHOTOS: Array<[RegExp, PhotoSlug]> = [
  [/^idli sambar$/i, "dish-idli"],
  [/^rava upma$/i, "dish-rava-upma"],
  [/^lemon rice$/i, "dish-lemon-rice"],
  [/^dal makhani$/i, "dish-dal-makhani"],
  [/^kadai paneer$/i, "dish-kadai-paneer"],
  [/^(hyderabadi )?chicken biryani$/i, "dish-chicken-biryani"],
  [/^veg manchurian$/i, "dish-veg-manchurian"],
  [/^pani puri$/i, "dish-pani-puri"],
  [/^vada pav$/i, "dish-vada-pav"],
  [/^bhel puri$/i, "dish-bhel-puri"],
  [/^quinoa salad$/i, "dish-quinoa-salad"],
  [/^rasmalai$/i, "dish-rasmalai"],
  [/^gulab jamun$/i, "dish-gulab-jamun"],
  [/^chocolate brownie$/i, "dish-brownie"],
  [/^butter chicken$/i, "dish-butter-chicken"],
  // The Street Food cuisine photo is itself a plate of pav bhaji.
  [/^pav bhaji$/i, "cuisine-street-food"],
];

/** "Masala Dosa (Large)" -> "Masala Dosa"; "Veg Thali (Coastal) (Combo)" -> "Veg Thali (Coastal)". */
export function baseDishName(name: string | null | undefined): string {
  return (name ?? "")
    .trim()
    .replace(/\s*\((regular|large|combo|special|small|medium|half|full)\)\s*$/i, "")
    .trim();
}

export function heroPhoto(): FoodPhoto {
  return PHOTOS["hero-thali"];
}

/** Representative photo for a cuisine, or null when there is none. */
export function cuisinePhoto(cuisine: string | null | undefined): FoodPhoto | null {
  const slug = CUISINE_PHOTOS[(cuisine ?? "").trim().toLowerCase()];
  return slug ? PHOTOS[slug] : null;
}

/** A photo of exactly this dish, or null (the card is then designed without one). */
export function dishPhoto(name: string | null | undefined): FoodPhoto | null {
  const base = baseDishName(name);
  if (!base) return null;
  for (const [pattern, slug] of DISH_PHOTOS) {
    if (pattern.test(base)) return PHOTOS[slug];
  }
  return null;
}

/** Every photo the app can show, for the credits panel. */
export function allPhotos(): FoodPhoto[] {
  return Object.values(PHOTOS);
}

/** Two-letter monogram for image-free cards, e.g. "Masala Dosa" -> "MD". */
export function monogram(name: string | null | undefined): string {
  const words = baseDishName(name)
    .replace(/[^\p{L}\p{N} ]/gu, " ")
    .split(/\s+/)
    .filter(Boolean);
  if (words.length === 0) return "TG";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

/** Palette tone for image-free cards, stable per cuisine. */
export function cuisineTone(cuisine: string | null | undefined): "sage" | "lavender" | "oat" {
  const key = (cuisine ?? "").trim().toLowerCase();
  if (["healthy", "south indian", "street food"].includes(key)) return "sage";
  if (["desserts", "chinese", "seafood"].includes(key)) return "lavender";
  return "oat";
}

/** "₹", "₹₹" … for the dataset's 1–4 price band. */
export function priceBandLabel(band: number | null | undefined): string {
  if (typeof band !== "number" || !Number.isFinite(band)) return "";
  return "₹".repeat(Math.min(4, Math.max(1, Math.round(band))));
}
