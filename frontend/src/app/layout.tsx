import type { Metadata, Viewport } from "next";
import localFont from "next/font/local";
import "./globals.css";

// Self-hosted (SIL Open Font License, see ./fonts/OFL-*.txt): the CSP only allows same-origin fonts.
const display = localFont({
  src: [
    { path: "./fonts/PlayfairDisplay-Variable-latin.woff2", style: "normal", weight: "400 900" },
    { path: "./fonts/PlayfairDisplay-Italic-Variable-latin.woff2", style: "italic", weight: "400 900" },
  ],
  variable: "--font-display",
  display: "swap",
  fallback: ["Georgia", "Times New Roman", "serif"],
});

const sans = localFont({
  src: [{ path: "./fonts/Inter-Variable-latin.woff2", style: "normal", weight: "100 900" }],
  variable: "--font-sans",
  display: "swap",
  fallback: ["Segoe UI", "system-ui", "-apple-system", "sans-serif"],
});

export const metadata: Metadata = {
  title: "Twiggy Genie — AI Food Ordering",
  description:
    "Natural-language food ordering powered by the Twiggy Genie AI agent and Streamable HTTP MCP server.",
};

export const viewport: Viewport = {
  themeColor: "#F8F2E8",
  colorScheme: "light",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${display.variable} ${sans.variable}`}>
      <body>{children}</body>
    </html>
  );
}
