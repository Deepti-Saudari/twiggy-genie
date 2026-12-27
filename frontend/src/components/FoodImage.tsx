"use client";

import { useState } from "react";
import { monogram, type FoodPhoto } from "@/lib/foodArt";

interface FoodImageProps {
  photo: FoodPhoto | null;
  /** Name used for the image-free fallback monogram. */
  name: string;
  tone?: "sage" | "lavender" | "oat";
  className?: string;
  /** Small caption over the photo, e.g. "Representative photo". */
  caption?: string;
  eager?: boolean;
}

/**
 * A 4:3 food photo with a designed, image-free fallback. The fallback is used
 * when no verified photo exists for this exact dish, or if the file fails to load,
 * so a card never shows a broken image or a photo of the wrong food.
 */
export function FoodImage({ photo, name, tone = "sage", className = "", caption, eager = false }: FoodImageProps) {
  const [failed, setFailed] = useState(false);
  const showPhoto = photo !== null && !failed;

  return (
    <div className={`food-image ${showPhoto ? "has-photo" : `is-plain tone-${tone}`} ${className}`.trim()}>
      {showPhoto ? (
        <>
          {/* eslint-disable-next-line @next/next/no-img-element -- local, pre-sized WebP; CSP allows same-origin images */}
          <img
            src={photo.src}
            alt={photo.alt}
            width={960}
            height={720}
            loading={eager ? "eager" : "lazy"}
            decoding="async"
            onError={() => setFailed(true)}
          />
          {caption && <span className="food-image-caption">{caption}</span>}
        </>
      ) : (
        <span className="food-image-plain" aria-hidden="true">
          <span className="food-image-monogram">{monogram(name)}</span>
        </span>
      )}
    </div>
  );
}
