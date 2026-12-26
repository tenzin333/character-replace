export const MAX_CHARACTER_DIRECTION_LENGTH = 200;
export const MAX_CHARACTER_LOOK_LENGTH = 300;
export const MULTIPLE_MATCHES_ERROR = "Multiple people matched your description at the same time. Select the person from the video thumbnails or narrow the clip. Your credits were returned.";
export const TARGET_UNCONFIRMED_ERROR = "We could not confirm who to replace. Try a more specific description or a shorter clip. Your credits were returned.";
export const SELECTION_EXPIRED_ERROR = "No one was chosen within 24 hours, so the job was closed. Your credits were returned.";
export const LEGACY_REVIEW_STATUSES = ["input_review", "output_review"];
export const VIDEO_RESOLUTIONS = ["480p", "576p", "736p", "768p", "1080p"] as const;
export type VideoResolution = (typeof VIDEO_RESOLUTIONS)[number];
export const MIN_VIDEO_DURATION_SECONDS = 3;
// The longest source accepted, and the longest part of it (point A to point B) one job renders.
export const MAX_SOURCE_DURATION_SECONDS = 300;
export const MAX_OUTPUT_DURATION_SECONDS = 30;
export const OPENJUTSU_CHUNK_SECONDS = 15;
export const CREDIT_BLOCK_SECONDS = 6;

const RESOLUTION_CREDIT_MULTIPLIERS: Record<VideoResolution, number> = {
  "480p": 1,
  "576p": 1,
  "736p": 2,
  "768p": 2,
  "1080p": 3,
};

export function videoCreditCost(resolution: VideoResolution, durationSeconds: number) {
  return Math.ceil(durationSeconds / CREDIT_BLOCK_SECONDS) * RESOLUTION_CREDIT_MULTIPLIERS[resolution];
}

/**
 * The part from A to B after one handle moved to value: at least MIN and at most MAX seconds long, inside the video.
 * A handle that would make the part too long or too short pushes the other one along.
 */
export function movePart(handle: "start" | "end", value: number, start: number, duration: number, total: number) {
  const min = MIN_VIDEO_DURATION_SECONDS, max = MAX_OUTPUT_DURATION_SECONDS;
  let a = start, b = start + duration;
  if (handle === "start") {
    a = Math.max(0, Math.min(Math.round(value), total - min));
    b = Math.min(total, Math.max(a + min, Math.min(b, a + max)));
  } else {
    b = Math.max(min, Math.min(Math.round(value), total));
    a = Math.max(0, Math.min(b - min, Math.max(a, b - max)));
  }
  return { start: a, duration: b - a };
}
