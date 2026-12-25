import type { Metadata } from "next";
import { Figtree, Outfit } from "next/font/google";
import "./styles.css";

// Display: light, geometric headings. Body: a clean humanist sans for everything else.
const display = Outfit({ subsets: ["latin"], weight: ["300", "400", "500"], variable: "--font-display" });
const sans = Figtree({ subsets: ["latin"], weight: ["400", "500", "600", "700"], variable: "--font-sans" });

export const metadata: Metadata = {
  title: "Riborn — AI Video Creation Studio",
  description: "New identity. Same performance.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en" className={`${display.variable} ${sans.variable}`}><body>{children}</body></html>;
}
