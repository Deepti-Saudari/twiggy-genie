import { allPhotos } from "@/lib/foodArt";

/** Attribution for every photograph the app can show (required by the CC BY / BY-SA licences). */
export function PhotoCredits() {
  const photos = allPhotos();
  return (
    <details className="photo-credits">
      <summary>Photo credits ({photos.length})</summary>
      <p>
        Food photographs are from Wikimedia Commons, cropped and resized for this app. Cuisine photos
        are representative of the cuisine, not pictures of a particular restaurant.
      </p>
      <ul>
        {photos.map((p) => (
          <li key={p.src}>
            <a href={p.sourceUrl} target="_blank" rel="noopener noreferrer">
              {p.alt}
            </a>{" "}
            by {p.author},{" "}
            {p.licenseUrl ? (
              <a href={p.licenseUrl} target="_blank" rel="noopener noreferrer license">
                {p.license}
              </a>
            ) : (
              p.license
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}
