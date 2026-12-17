"use client";

// Finds the people in a local video file on the user's own device: no upload and
// no GPU job. Frames are sampled across the clip, a small detector finds people,
// and an image embedding links the same person across cuts.
import { FilesetResolver, ImageEmbedder, ObjectDetector } from "@mediapipe/tasks-vision";
import { bestSighting, groupSightings, type Box, type Person, type Sighting } from "../lib/people-groups";

const VERSION = "1.4.0";
const WASM = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${VERSION}/wasm`;
const DETECTOR = "https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite0/float16/1/efficientdet_lite0.tflite";
const EMBEDDER = "https://storage.googleapis.com/mediapipe-models/image_embedder/mobilenet_v3_small/float32/1/mobilenet_v3_small.tflite";
// A sample every quarter second: at half a second, two players crossing in a tackle overlap and look
// about equally like the one before, and the scan swaps them (seen on a 23-second match clip).
const MAX_SAMPLES = 120;
const MIN_GAP_SECONDS = 0.25;
const MAX_EDGE = 640;
// Matches the renderer, which never draws people smaller than this share of the frame.
const MIN_AREA = 0.015;

export type FoundPerson = Person & { thumbnail: string; firstSeconds: number; lastSeconds: number };
/** The people to list, and the moments (seconds) of every other person seen: too small, too brief or past the list. */
export type ScanResult = { people: FoundPerson[]; others: number[] };

let models: Promise<{ detector: ObjectDetector; embedder: ImageEmbedder }> | null = null;

function loadModels() {
  models ??= withoutRuntimeInfo(async () => {
    const files = await FilesetResolver.forVisionTasks(WASM);
    const [detector, embedder] = await Promise.all([
      ObjectDetector.createFromOptions(files, {
        baseOptions: { modelAssetPath: DETECTOR }, runningMode: "IMAGE",
        categoryAllowlist: ["person"], scoreThreshold: 0.45, maxResults: 12,
      }),
      ImageEmbedder.createFromOptions(files, {
        baseOptions: { modelAssetPath: EMBEDDER }, runningMode: "IMAGE", l2Normalize: true,
      }),
    ]);
    return { detector, embedder };
  }).catch(error => { models = null; throw error; });
  return models;
}

// MediaPipe's runtime logs routine messages ("INFO: Created TensorFlow Lite XNNPACK
// delegate for CPU.") through console.error, which the Next.js dev overlay shows as
// errors. Its loader keeps the console.error it finds when it first runs
// (`console.error.bind(console)`), so the filter must be in place while the models
// load; the runtime then keeps the filtered copy. Real errors still get through.
function withoutRuntimeInfo<T>(load: () => Promise<T>): Promise<T> {
  const original = console.error;
  const filtered = (...args: unknown[]) => {
    if (typeof args[0] === "string" && /^(INFO: |I\d{4} )/.test(args[0])) return;
    original.apply(console, args);
  };
  console.error = filtered;
  return load().finally(() => { if (console.error === filtered) console.error = original; });
}

function waitFor(video: HTMLVideoElement, event: string, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const done = () => { cleanup(); resolve(); };
    const failed = () => { cleanup(); reject(new Error("The video could not be read for people detection.")); };
    const aborted = () => { cleanup(); reject(new DOMException("Scan canceled", "AbortError")); };
    const cleanup = () => {
      video.removeEventListener(event, done);
      video.removeEventListener("error", failed);
      signal.removeEventListener("abort", aborted);
    };
    video.addEventListener(event, done, { once: true });
    video.addEventListener("error", failed, { once: true });
    signal.addEventListener("abort", aborted, { once: true });
  });
}

function thumbnail(canvas: HTMLCanvasElement, box: Box) {
  const [x, y, width, height] = box;
  const pad = 0.08;
  const left = Math.max(0, x - width * pad) * canvas.width;
  const top = Math.max(0, y - height * pad) * canvas.height;
  const right = Math.min(1, x + width * (1 + pad)) * canvas.width;
  const bottom = Math.min(1, y + height * (1 + pad)) * canvas.height;
  const output = document.createElement("canvas");
  const scale = Math.min(1, 192 / (bottom - top));
  output.width = Math.max(1, Math.round((right - left) * scale));
  output.height = Math.max(1, Math.round((bottom - top) * scale));
  output.getContext("2d")!.drawImage(canvas, left, top, right - left, bottom - top, 0, 0, output.width, output.height);
  return output.toDataURL("image/jpeg", 0.82);
}

/**
 * Scan the part of a local video from start for length seconds for the distinct people in it, in order of first
 * appearance. Every time in the result counts from start, as the renderer's do: it gets only that part.
 */
export async function scanPeople(file: File, part: { start: number; length: number }, onProgress: (share: number) => void,
  signal: AbortSignal): Promise<ScanResult> {
  const { detector, embedder } = await loadModels();
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  try {
    const ready = waitFor(video, "loadeddata", signal);
    video.src = url;
    await ready;
    const duration = Math.min(video.duration || 0, part.start + part.length) - part.start;
    if (!(duration > 0)) throw new Error("The video could not be read for people detection.");
    const gap = Math.max(MIN_GAP_SECONDS, duration / MAX_SAMPLES);
    const times: number[] = [];
    for (let t = 0; t < duration; t += gap) times.push(Math.round(t * 1000) / 1000);
    const scale = Math.min(1, MAX_EDGE / Math.max(video.videoWidth, video.videoHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
    canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
    const context = canvas.getContext("2d", { willReadFrequently: true })!;
    const frames: Sighting[][] = [];
    // Pictures are cut from the frame they were seen in, while it is still on the canvas.
    const pictures = new Map<Sighting, string>();
    const others: number[] = [];
    for (const [sample, t] of times.entries()) {
      const seeked = waitFor(video, "seeked", signal);
      video.currentTime = part.start + t;
      await seeked;
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
      const sightings: Sighting[] = [];
      for (const detection of detector.detect(canvas).detections) {
        const area = detection.boundingBox;
        if (!area) { others.push(t); continue; }
        const box: Box = [
          Math.max(0, area.originX / canvas.width), Math.max(0, area.originY / canvas.height),
          Math.min(1, area.width / canvas.width), Math.min(1, area.height / canvas.height),
        ];
        box[2] = Math.min(box[2], 1 - box[0]);
        box[3] = Math.min(box[3], 1 - box[1]);
        if (box[2] * box[3] < MIN_AREA) { others.push(t); continue; }
        const embedding = embedder.embed(canvas, {
          regionOfInterest: { left: box[0], top: box[1], right: box[0] + box[2], bottom: box[1] + box[3] },
        }).embeddings[0]?.floatEmbedding;
        if (!embedding) { others.push(t); continue; }
        const sighting = { sample, t, box, embedding };
        sightings.push(sighting);
        pictures.set(sighting, thumbnail(canvas, box));
      }
      frames.push(sightings);
      onProgress((sample + 1) / times.length);
    }
    const people = groupSightings(frames).map(person => ({
      ...person,
      thumbnail: pictures.get(bestSighting(person)) || "",
      firstSeconds: person.sightings[0].t,
      lastSeconds: person.sightings[person.sightings.length - 1].t + gap,
    }));
    const listed = new Set(people.flatMap(person => person.sightings));
    for (const sighting of frames.flat()) if (!listed.has(sighting)) others.push(sighting.t);
    return { people, others: others.sort((left, right) => left - right) };
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}
