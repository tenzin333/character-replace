import type { Metadata } from "next";
import Link from "next/link";
import { Icon } from "../icons";
import "../landing.css";
import { ExploreGallery } from "./gallery";

export const metadata: Metadata = {
  title: "Explore | Riborn",
  description: "Character swaps people made with Riborn and chose to share.",
};

export default function ExplorePage() {
  return <div className="landing">
    <header className="landing-nav landing-wrap">
      <Link className="landing-wordmark" href="/" aria-label="Riborn home"><span><Icon name="brand" size={22} /></span> Riborn<span className="landing-wordmark-dot">.</span></Link>
      <nav aria-label="Main navigation"><Link href="/explore" aria-current="page">Explore</Link><Link href="/pricing">Pricing</Link></nav>
      <Link className="landing-button landing-button-outline" href="/studio">Open Studio<Icon name="arrow" size={17} /></Link>
    </header>
    <main className="landing-wrap explore">
      <h1>Explore</h1>
      <p className="landing-lede">Swaps people made with Riborn and chose to share. Every video here is AI-generated.</p>
      <ExploreGallery />
    </main>
  </div>;
}
