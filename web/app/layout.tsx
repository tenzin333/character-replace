import type { Metadata } from "next";
import "./styles.css";

export const metadata: Metadata = {
  title: "AlterFrame — AI Video Creation Studio",
  description: "New identity. Same performance.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
