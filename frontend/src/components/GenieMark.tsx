interface GenieMarkProps {
  size?: number;
  className?: string;
}

/**
 * Twiggy Genie symbol: an abstract sprig (a twig with two leaves) topped by a
 * small spark; colours come from the theme stylesheet. Decorative only; the wordmark carries the name.
 */
export function GenieMark({ size = 32, className = "" }: GenieMarkProps) {
  return (
    <span
      className={`genie-mark ${className}`.trim()}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <svg viewBox="0 0 32 32" width="100%" height="100%" focusable="false">
        <path
          className="gm-stem"
          d="M15.6 28.5c.2-5.2-.3-10.6 2.6-17.4"
          fill="none"
          strokeWidth="1.6"
          strokeLinecap="round"
        />
        <path className="gm-leaf-a" d="M15.9 21.6c-4.9-.2-8-3.4-7.9-8.2 4.6.3 7.6 3.3 7.9 8.2Z" />
        <path className="gm-leaf-b" d="M17 15.4c4.2-.6 6.9-3.6 6.6-7.9-4.1.6-6.6 3.5-6.6 7.9Z" />
        <path
          className="gm-spark"
          d="M19.6 2.6c.3 1.6 1 2.3 2.6 2.6-1.6.3-2.3 1-2.6 2.6-.3-1.6-1-2.3-2.6-2.6 1.6-.3 2.3-1 2.6-2.6Z"
        />
      </svg>
    </span>
  );
}

/** Wordmark: the symbol plus "Twiggy Genie" set in the display face. */
export function GenieWordmark({ size = 30, className = "" }: GenieMarkProps) {
  return (
    <span className={`brand-mark ${className}`.trim()}>
      <GenieMark size={size} />
      <span className="brand-word">
        Twiggy <em className="brand-accent">Genie</em>
      </span>
    </span>
  );
}
