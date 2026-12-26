/**
 * Draw a frame in a video that has no poster.
 *
 * Safari on iPhone and iPad keeps a video black until it plays, whatever `preload` says, so play it muted for one
 * frame and stop. Low Power Mode refuses even that; a small seek is the best left then, and `onShown` may never run.
 */
export function showFirstFrame(video: HTMLVideoElement, at = 0, onShown?: () => void) {
  const muted = video.muted;
  let done = false;
  const shown = () => {
    if (done) return;
    done = true;
    onShown?.();
    // Someone pressed play meanwhile: leave their video running.
    if (video.dataset.opened) return;
    video.pause();
    video.muted = muted;
    if (at) video.currentTime = at;
  };
  if ("requestVideoFrameCallback" in video) video.requestVideoFrameCallback(shown);
  else (video as HTMLVideoElement).addEventListener("timeupdate", shown, { once: true });
  if (at) video.currentTime = at;
  video.muted = true;
  video.play().catch(() => {
    if (done || video.dataset.opened) return;
    video.muted = muted;
    video.currentTime = at || 0.001;
  });
}
