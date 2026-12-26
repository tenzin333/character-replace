import type { CSSProperties } from "react";

/** A shimmering block where content is about to appear. */
export function Skeleton({ width, height, className = "" }: { width?: CSSProperties["width"]; height?: CSSProperties["height"]; className?: string }) {
  return <span className={`skeleton ${className}`} style={{ width, height }} aria-hidden="true" />;
}

/** The cards of Recent creations, in the same boxes, so nothing jumps when they arrive. */
export function GallerySkeleton({ count = 6 }: { count?: number }) {
  return <div className="creation-gallery" role="status"><span className="sr-only">Loading your creations</span>
    {Array.from({ length: count }, (_, index) => <div key={index} className="creation-card" aria-hidden="true">
      <div className="creation-thumb"><Skeleton className="skeleton-fill" /></div>
      <div className="creation-meta"><div className="skeleton-lines"><Skeleton width="7rem" height=".8rem" /><Skeleton width="4.5rem" height=".65rem" /></div></div>
    </div>)}
  </div>;
}

export function QueueSkeleton() {
  return <div className="skeleton-queue" role="status"><span className="sr-only">Loading the render queue</span>
    {[0, 1, 2].map(row => <div key={row} className="skeleton-lines"><Skeleton width="8rem" height=".8rem" /><Skeleton width="5.5rem" height=".65rem" /></div>)}
  </div>;
}

export function HistorySkeleton({ count = 5 }: { count?: number }) {
  return <section className="history-page" role="status"><span className="sr-only">Loading your creations</span>
    <div className="history-intro" aria-hidden="true"><Skeleton width="min(20rem, 60%)" height=".8rem" /><Skeleton width="5rem" height="1.5rem" className="skeleton-pill" /></div>
    <div className="history-toolbar" aria-hidden="true"><Skeleton width="1rem" height="1rem" /><Skeleton width="4rem" height=".7rem" /></div>
    <div className="history-list" aria-hidden="true">{Array.from({ length: count }, (_, index) => <div key={index} className="history-item">
      <Skeleton width="1rem" height="1rem" />
      <div className="history-preview"><Skeleton className="skeleton-fill" /></div>
      <div className="history-details"><div className="skeleton-lines"><Skeleton width="3.5rem" height="1.2rem" className="skeleton-pill" /><Skeleton width="9rem" height=".95rem" /><Skeleton width="min(13rem, 100%)" height=".7rem" /></div></div>
      <div className="history-actions"><Skeleton width="6.5rem" height="2.4rem" className="skeleton-button" /><Skeleton width="6.5rem" height="2.4rem" className="skeleton-button" /></div>
    </div>)}</div>
  </section>;
}

export function PeopleSkeleton() {
  return <div className="candidate-grid" aria-hidden="true">{[0, 1, 2].map(card => <div key={card} className="skeleton-person">
    <Skeleton height="7rem" /><Skeleton width="70%" height=".7rem" /></div>)}</div>;
}
