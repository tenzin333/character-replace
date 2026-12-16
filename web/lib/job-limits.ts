export const MAX_CHARACTER_DIRECTION_LENGTH = 200;
export const TARGET_UNCONFIRMED_ERROR = "We could not confirm who to replace. Try a more specific description or a shorter clip. Your credits were returned.";
export const SELECTION_EXPIRED_ERROR = "No one was chosen within 24 hours, so the job was closed. Your credits were returned.";
export const LEGACY_REVIEW_STATUSES = ["input_review", "output_review"];
export const VIDEO_RESOLUTIONS = ["480p", "576p", "736p", "768p", "1080p"] as const;
export type VideoResolution = (typeof VIDEO_RESOLUTIONS)[number];
export const MIN_VIDEO_DURATION_SECONDS = 3;
export const MAX_OUTPUT_DURATION_SECONDS = 300;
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
