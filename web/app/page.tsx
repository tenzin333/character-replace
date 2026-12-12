import type { Metadata } from "next";
import Image from "next/image";
import Link from "next/link";
import { Icon } from "./icons";
import { StudioReturn } from "./studio-return";
import "./landing.css";

export const metadata: Metadata = {
  title: "AlterFrame | AI Character Replacement for Video",
  description: "Recast a person in your footage with a reference character. Start with a video, an image, and the performance you want to keep.",
};

const steps = [
  { icon: "video", title: "Start with footage", copy: "Upload a video with the movement, timing, and camera work you want to carry into the edit." },
  { icon: "image", title: "Cast a new character", copy: "Add a clear reference image and describe the person in the source clip you want to replace." },
  { icon: "download", title: "Render your new take", copy: "Set the clip length and resolution, then preview and download the result from your workspace." },
] as const;

function Wordmark() {
  return <Link className="landing-wordmark" href="/" aria-label="AlterFrame home">
    <span><Icon name="brand" size={22} /></span> alterframe<span className="landing-wordmark-dot">.</span>
  </Link>;
}

function StudioLink({ children, className = "" }: { children: string; className?: string }) {
  return <Link className={`landing-button ${className}`} href="/studio">{children}<Icon name="arrow" size={17} /></Link>;
}

export default function Page() {
  return <div className="landing">
    <StudioReturn />
    <a className="landing-skip" href="#main">Skip to content</a>
    <header className="landing-nav landing-wrap">
      <Wordmark />
      <nav aria-label="Main navigation">
        <a href="#workflow">How it works</a>
        <Link href="/pricing">Pricing</Link>
      </nav>
      <StudioLink className="landing-button-outline">Open Studio</StudioLink>
    </header>

    <main id="main">
      <section className="landing-hero landing-wrap" aria-labelledby="landing-title">
        <div className="landing-hero-copy">
          <p className="landing-kicker"><span /> AI character replacement</p>
          <h1 id="landing-title">New identity.<br /><em>Same performance.</em></h1>
          <p className="landing-lede">Recast a person in your footage with a character from a reference image. Bring the original performance into a new look.</p>
          <div className="landing-actions">
            <StudioLink>Create a character swap</StudioLink>
            <a className="landing-secondary" href="#workflow">See how it works <span aria-hidden="true">↓</span></a>
          </div>
        </div>

        <figure className="landing-demo">
          <div className="landing-demo-image">
            <Image src="/landing/dancer-chrome.webp" width={1536} height={1024} unoptimized
              fetchPriority="high" loading="eager"
              alt="A dancer and a chrome character hold the same pose on a violet-lit stage." />
            <span className="landing-demo-marker" aria-hidden="true"><Icon name="compare" size={23} /></span>
            <div className="landing-demo-labels" aria-hidden="true"><span>Source performance</span><span>Recast character</span></div>
          </div>
          <figcaption><Icon name="video" size={15} /> Illustrative comparison</figcaption>
        </figure>
      </section>

      <div className="landing-facts">
        <div className="landing-wrap landing-facts-inner">
          <span><Icon name="workspace" size={19} /> Subject-aware tracking</span>
          <span><Icon name="video" size={19} /> Up to 1080p output</span>
          <span><Icon name="shield" size={19} /> Private uploads</span>
        </div>
      </div>

      <section className="landing-workflow landing-wrap" id="workflow" aria-labelledby="workflow-title">
        <p className="landing-kicker"><span /> How it works</p>
        <h2 id="workflow-title">From source clip<br />to a new take.</h2>
        <div className="landing-steps">
          {steps.map(step => <article key={step.icon}>
            <span className="landing-step-icon"><Icon name={step.icon} size={25} /></span>
            <h3>{step.title}</h3>
            <p>{step.copy}</p>
          </article>)}
        </div>
      </section>

      <section className="landing-final landing-wrap" aria-labelledby="landing-final-title">
        <div>
          <h2 id="landing-final-title">Who’s in your next take?</h2>
          <p>Bring a clip you have permission to edit and a character reference.</p>
        </div>
        <StudioLink>Open Studio</StudioLink>
      </section>
    </main>

    <footer className="landing-footer landing-wrap">
      <Wordmark />
      <nav aria-label="Footer navigation">
        <Link href="/pricing">Pricing</Link>
        <Link href="/terms">Terms</Link>
        <Link href="/report">Report misuse</Link>
      </nav>
    </footer>
  </div>;
}
