# OpenJutsu on Runpod

## Run the renderer on Serverless

The root Dockerfile starts ComfyUI, the proxy, OpenJutsu, and the Runpod
handler in one container. It uses the ComfyUI files baked into the Runpod
base image. The build installs the custom nodes and OpenJutsu. Model
weights are provisioned separately. The Serverless images default to
`CHARACTER_RENDERER=wan`. Wan Animate uses per-frame DWPose skeletons from
the selected SAM tracks, then composites the generated character onto
the source. Review the result for pose errors, especially around occlusions.
For H3 rollback, set `CHARACTER_RENDERER=h3` on the worker and restart it.
Wan errors never trigger an automatic H3 rerender.

Set `WAN_PROFILE` on **both** the loader and the worker before starting them.
The default `fast` keeps the existing six-step pose workflow. Use `replace`
to test scene conditioning, face guidance and relighting at 20 steps with FP8.
Use `bf16` for the same replacement workflow with the larger diffusion model.
See [Wan handoff and comparison procedure](WAN_HANDOFF.md) before rollout.

1. Provision the model files once on a Runpod network volume in a
   datacenter with compatible GPUs. If the volume is mounted at
   `/workspace` on a staging Pod, upload the bootstrap script there and
   run this from its directory:

   ```bash
   CHARACTER_RENDERER=wan WAN_PROFILE=replace COMFY_MODELS_DIR=/workspace/models python3 runpod_bootstrap.py --download-models-only
   ```

   The same volume is mounted at `/runpod-volume` by Serverless, so the
   image looks in `/runpod-volume/models`. You can also copy existing weights
   into that directory structure. Allow 79 GB for fast, 80 GB for replace
   or 96 GB for bf16 on both the volume and worker disk, plus scratch
   space for video and masks. All three profiles together need 115 GB
   for weights on a shared volume.
   For an existing H3 volume, rebuild the model-loader image and run
   it with `{"input":{"populate":true}}` to add the six Wan and pose files.
2. Build the `linux/amd64` image, push a new tag, and select that tag on a
   queue-based endpoint. Attach the network volume. Use the image's
   default start command, set Active workers to 0 and Max workers to 1
   for the first test.
3. Set `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, and
   `OPENJUTSU_PASSWORD` in the endpoint. Set `SUPABASE_MEDIA_BUCKET` if you
   use a different bucket. The entrypoint gives the handler a private
   loopback address for OpenJutsu.
4. With the old Pod stopped, submit an authorized clip and reference
   image to `/run`. Confirm the response contains `output.result_path`,
   check the MP4 in private storage, and verify the worker scales down.

The worker requires `ffprobe` in the container and rejects source videos longer
than five minutes before submitting them to OpenJutsu. The browser performs the
same check for faster feedback; the worker check is authoritative.

## Bootstrap a persistent Pod

Runpod's "Automatically migrate" keeps almost nothing: the custom nodes, models, OpenJutsu and all running processes are gone on the new Pod. Rebuild with one script.

1. Open the new Pod's Web Terminal.
2. Put [scripts/runpod_bootstrap.py](../scripts/runpod_bootstrap.py) on the Pod (for example gzip + base64 it and paste it in chunks).
3. Run it, with the new Pod's public 8080 URL and your password:

   ```
   nohup python -u /workspace/bootstrap.py https://<podid>-8080.proxy.runpod.net <password> > /tmp/bootstrap.log 2>&1 &
   tail -f /tmp/bootstrap.log
   ```

The script is safe to re-run. It installs the custom nodes and their requirements, pins OpenJutsu at `7fe118b`, applies the public-origin patch, the UI error-detail patch, and the 8 px minimal mask-margin option, builds, downloads the 7 models in parallel with size and SHA-256 checks, restarts ComfyUI (18188), comfy-api-proxy (8189) and OpenJutsu (8080), and confirms the required nodes exist. Pass `--skip-models` to skip downloads.

Notes:
- A bare 404 on every port of the Pod means the Pod is not running; the UI then reports "Unexpected end of JSON input".
- Test clips need an audio track, or ComfyUI fails with "VHS failed to extract audio".
- Open the URL normally and use the browser sign-in prompt (user `openjutsu`). Credentials inside the URL break `fetch`.
- A network volume would keep `/workspace` across Pods and remove the rebuild.

## Run the queue worker

The worker runs alongside OpenJutsu on the same Pod. Existing Pods need a
rebuild and restart with the updated bootstrap so OpenJutsu's Simple mode
receives up to 400 characters of character direction.

Apply
[`001_character_jobs.sql`](../db/migrations/001_character_jobs.sql) to Postgres
once, then install the Python dependencies from `requirements.txt` on the Pod.
Use a direct or session-mode database connection because the worker holds a
session-level lock. Configure these environment variables for the worker:

- `DATABASE_URL` with the worker's Postgres connection string.
- `OPENJUTSU_PASSWORD` and `OPENJUTSU_PUBLIC_ORIGIN` with the values used by the Pod bootstrap.
- `OPENJUTSU_API_ORIGIN=http://127.0.0.1:8080` when the worker runs on that same Pod.
- `JOB_FILES_DIR` with an existing private directory on persistent storage.
- `POLL_INTERVAL_SECONDS` (optional, defaults to 3).

Run `python -m worker.worker` from the project root. Stage an authorized
source clip and reference image under `JOB_FILES_DIR` before inserting a row.
Use the existing Pod's clip requirements above. The worker can send up to
300 seconds at the selected resolution with the Simple preset. OpenJutsu's
Context Loop processes that section in context-linked clips of at most 15
seconds and assembles one final MP4.

```sql
INSERT INTO character_jobs (video_path, image_path, seed)
VALUES ('inputs/clip.mp4', 'inputs/reference.jpg', 42)
RETURNING id, status;
```

Check `status`, `provider_id`, `error`, and `result_path` in the database.
Completed MP4s are saved under `results/` in the same private directory.
These steps also support internal jobs with local files. For browser uploads
and private object storage, follow the [private beta setup](BETA_SETUP.md).

If the worker stops with a row in `submitting`, check OpenJutsu for the
corresponding job before changing the row. If it accepted the submission,
set `provider_id` and `status = 'in_progress'` together, then restart the
worker. Return the row to `pending` only after confirming that no render
was accepted. This prevents automatic duplicate GPU submissions.
