# Wan rendering handoff

## Start here

- **Last verified production** — RunPod release 58, `thinlay/character-replace:v7`, Wan `replace`. The local worker `thinlay/character-replace:wan-selection-local` and web changes have not been deployed.
- **Main open requirement** — The replacement must be recognizable as the reference person across visible frames, including motion, lighting changes and reappearance after occlusion. The local changes address selection and generation masks. No improvement in facial likeness has been verified. The football mockup was made with a separate image generator and is only a visual target.
- **Next step** — Trace how the reference reaches CLIP Vision and the VAE, separately from the source face crops used for expression. Check whether the full portrait leaves enough facial detail at the model input. Inspect existing evidence first. Do not infer identity quality from clothing, glasses or passing tests.
- **User constraints** — Keep Wan. Obtain explicit approval before any paid job, push, deployment or architecture change. Avoid speculative rerenders. Keep updates concise and distinguish evidence from hypotheses.
- **Latest checks** — 130 Python tests, 32 web tests, TypeScript and local image checks passed. The local candidate has no GPU output. Older counts below are historical. The failed 15-second job returned three application credits. This does not demonstrate a RunPod refund.
- **Transfer** — Start from commit `cc3a5537338eaa9d44a24d7eb5da067ad874565e` in a clean checkout and apply the supplied workspace patch once. Skip this step in the original working tree. Credentials, model files, reference images and videos are excluded. The latest local review used `video/xy5.mp4`. Confirm the paired reference before judging likeness.

## Objective

Improve scene integration, facial motion and continuity for selected tracks across aspect ratios. Keep the existing production settings available for comparison and rollback. Never change pixels outside the original track before encoding.

## Progress

- [x] Release 58 selects v7 with Wan replacement retained. The shared compositor no longer mixes original clothing into the feather on binary masks.
- [x] Corrected temporal packing of moving edit masks in release 57. Face lighting and appearance remain unverified on v7.
- [x] Published the v3 model loader, provisioned the shared volume and enabled replacement on the live v6 renderer. See release 56 below.
- [x] Reviewed the pinned ComfyUI v0.45.0 node and upstream Wan preprocessing. The earlier replacement attempt used a gray fill. Wan uses zero inside the conditioning mask. The existing reference fitting and inward feathering stay in place.
- [x] Added selectable native replacement with face guidance, relighting and model provisioning.
- [x] Stabilized pose controls and tested clip boundaries, occlusions and missing detections with synthetic inputs.
- [x] Verified the local suite and documented deployment and comparison steps.
- [ ] Render matched GPU samples and record visual quality, latency and peak VRAM.

## Evidence

See [Wan preprocessing](https://github.com/Wan-Video/Wan2.2/blob/main/wan/modules/animate/preprocess/process_pipepline.py), [Wan settings](https://github.com/Wan-Video/Wan2.2/blob/main/wan/configs/wan_animate_14B.py) and [ComfyUI conditioning](https://github.com/Comfy-Org/ComfyUI/blob/v0.45.0/comfy_extras/nodes_wan.py#L1048-L1136).

## Transfer checkpoint

The working tree is based on `cc3a553` and includes uncommitted work from earlier iterations. Transfer the full workspace changes, including untracked source and tests. A diff of tracked files alone omits the Wan implementation.

| Location | Responsibility |
| --- | --- |
| `worker/wan.py` | Graph, track IDs and masks in per-frame NPZ files, chunk planning and encoding |
| `comfy_nodes/character_replace_pick/wan.py` | Reference fitting, face crops, blacked-out scene input, expanded conditioning mask and five-frame continuation |
| `comfy_nodes/character_replace_pick/pose.py` | DWPose landmarks, per-track small-motion smoothing and face confidence checks |
| `comfy_nodes/character_replace_pick/composite.py` | Inward feathering within the original undilated track |
| `scripts/runpod_bootstrap.py` | Per-profile weights, byte counts and SHA-256 values from the [model repository](https://huggingface.co/Comfy-Org/Wan_2.2_ComfyUI_Repackaged) |
| `tests/test_wan.py`, `tests/test_composite.py` | Workflow, timing, model selection, masks, pose and encoded output checks |

Rebuild the worker and model-loader together. The worker and its custom node must agree on the scratch format and output indices. Follow [RunPod setup](RUNPOD_SETUP.md). Only the loader and worker environment select a profile. Keep the same seed, source, reference, target and resolution across runs.

| WAN_PROFILE | Diffusion model | Adapter | Steps / shift | GPU result |
| --- | --- | --- | --- | --- |
| fast (default) | FP8 | LightX2V | 6 / 8 | Baseline pending |
| replace | FP8 | Wan relighting | 20 / 5 | Pending |
| bf16 | BF16 | Wan relighting | 20 / 5 | Pending |

The replacement profiles use one face stream. Frames with multiple selected tracks, insufficient landmarks or an off-mask face center receive a blank face input. Small joint movements are smoothed only across consecutive observations of the same track. Larger movements pass through. This preserves source coordinates for object contact. Body-proportion retargeting is still open because moving joints outside the fixed source silhouette can clip limbs. The five-frame overlap stays unchanged.

## Verification and next run

### 2026-12-25 local candidate after release 58

Local worker image `thinlay/character-replace:wan-selection-local` (digest prefix `98530629c970`) is based on v7. Neither the worker nor the web changes have been published. No GPU run was submitted. Keep production changes and paid runs subject to explicit approval.

- Description matches now resolve overlapping tracks only when every shared frame has identical nonempty masks. Distinct masks stop before inference, with a specific message in the web app and the existing refund path. Missing masks fail closed. Manual targeting is unchanged. The historical 15-second failure returned three app credits. Its masks were not retained, so the duplicate case cannot be assumed.
- Wan replacement conditioning follows the default single-cell region per person in [Wan preprocessing](https://github.com/Wan-Video/Wan2.2/blob/main/wan/modules/animate/preprocess/preprocess_data.py#L62-L85). The final composite still uses the original silhouette to preserve foreground objects. This limits visible changes outside it, including hair. A rectangular conditioning region can hide more scene context from Wan. Quality on a real render remains unverified.
- Passed 130 Python tests, 32 web tests, TypeScript and diff checks. The built image passed the native mask and 96-frame color checks, a synthetic 360-frame duplicate selection and a direct installed-node check for the conditioning region and preserved foreground hole.

### 2026-12-25 release 58, Wan v7

Rollout completed at 100% with one ready worker and zero unhealthy workers. Existing environment variables, scaling, mounts, GPU, disk and timeout settings were verified unchanged.

The user chose to keep Wan. RunPod image `thinlay/character-replace:v7` (digest `sha256:92280fea672b716e20d83eacdea62b9d18fdbc4fe09d09ef71233fdffd7ca6fd`) uses the release 57 image as its base, with only the two copies of `composite.py` updated. It retains the same model, adapter, pose inputs, mask timing and replacement profile. The shared compositor is also inserted into all three H3 swap workflows by `patch_swap_workflows`. Switching engines alone would retain this code.

The old inward feather blended the original subject into the generated border. The corrected feather estimates a background color from visible neighbors only. The original binary mask still controls which pixels can change. In the installed-image check, changing the original subject from black to blue with a fixed generated image changed 512,724 pixel positions across 96 synthetic frames on release 57 and zero on v7. Outside changes and altered fully covered interior pixels were both zero. The 128 project tests and the v7 native mask check passed. No GPU generation was submitted. Color already present in the decoded frames or outside a bad track can persist. This check makes no claim about face exposure, hair or limb generation.

Run the image check in PowerShell. Replace v7 with wan-mask-timing-local to reproduce the old failure.

```powershell
Get-Content -Raw tests/wan_composite_check.py | docker run --rm -i --network none -e OMP_NUM_THREADS=4 --entrypoint /opt/comfy-venv/bin/python thinlay/character-replace:v7 -
```

To roll back this change alone, restore `docker.io/thinlay/character-replace:wan-mask-timing-local` with the existing environment unchanged.

### 2026-12-25 review of xy4.mp4

The supplied reference is a seated, partial-body portrait (646 × 828). The worker fits it to 480 × 615 inside the 480 × 848 frame and extends the borders 116 pixels above and 117 below. No lower legs or footwear are visible in the reference. The glasses and striped top carry through, but the long loose hair is largely absent. The original source silhouette limits how far generated hair can extend in the final composite. The portrait framing alone cannot explain the dark face or blue edges.

The live endpoint reports release 57, profile `replace`, tag `thinlay/character-replace:wan-mask-timing-local`. The registry digest matches the local build (`eac39c574c84`). The MP4 does not embed a job identifier. The striped top and shorts are visible again, but face exposure, blue edging, hand shape and shoe contours remain poor. On the 0–255 grayscale scale, the frame 32 face patch (x 223–252, y 215–244) has median 25 and the frame 85 face patch (x 147–177, y 195–224) has median 150. Pose and occlusion differ. Frames 76 and 77 both show face softness and a shoulder outline. The defect is already present well before the continuation. Different outfits prevent attributing the change to mask timing alone. No settings changed during this review.

### 2026-12-25 local timing correction

The ComfyUI node in v6 wrote the first four different masks into the first latent and left three trailing slots at full edit. [Wan get_i2v_mask](https://github.com/Wan-Video/Wan2.2/blob/main/wan/animate.py#L208-L217) assigns the first frame to all four channels of the first latent. The bootstrap now applies that ordering during installation and preserves overlap frames. The old smoke check used a stationary target and inspected only one mask channel.

The CPU check uses the real WanAnimateToVideo and WAN21.concat_cond functions, a shape-only VAE and a moving synthetic target. All eight combinations of lengths 9, 21, 41 and 77 with overlaps 0 and 5 failed on the original v6 node and passed on the corrected node. The project suite passed 127 tests. Run from the repository root in PowerShell with the local worker image.

```powershell
Get-Content -Raw tests/wan_native_mask_check.py | docker run --rm -i --network none -e OMP_NUM_THREADS=2 --entrypoint /opt/comfy-venv/bin/python thinlay/character-replace:wan-mask-timing-local -
```

The historical job saved only the final MP4. The pre-composite decode and model inputs are unavailable for comparison. Neither mask polarity nor the use of black in the conditioning input alone establishes the cause of the dark output. Do not report the visual regression as fixed from a mask test.

### Live deployment, 2026-12-24 at 18:14 UTC

**Post-deployment review of xy3.mp4** — The 96-frame sports clip shows a severe regression relative to xy2.mp4. The character is nearly black across both chunks, with a blue rim, lost garment detail and changing facial exposure. At frame 32 the median grayscale level of the torso sample (x 272–325, y 355–414) fell from 95 to 1 on a 0–255 scale. This predates the frame 77 continuation. File timing is consistent with release 56, but the job profile was not independently logged here. For the next diagnostic render, compare the raw decoded frames and final composite, then isolate the black conditioning fill and relighting adapter separately. No rollback was performed during review.

Post-rollout health check confirmed one ready renderer on the latest release, no unhealthy workers, no queued jobs and zero active loader workers.

RunPod renderer release 56 uses `thinlay/character-replace:v6` with `WAN_PROFILE=replace`. Its nine prior environment variables, mounts, image, GPU selection, disk, timeout and worker limits were preserved. The UI has no profile selector. The image default remains fast if the endpoint override is removed.

The matching CPU endpoint uses `thinlay/character-replace:model-loader-v3` with `WAN_PROFILE=replace`. Its single populate job completed in 651 seconds and returned 13 models ready on the shared global volume. The loader limit was restored to zero. The two images have identical replacement manifests. Local v6 graph construction confirmed 20 steps, relighting, face, background and mask inputs. No production render was submitted for this deployment. Visual quality and GPU performance remain unverified.

### Local build and sports clip review

Read-only verification on 2026-12-24 confirmed the endpoint configured by the local web app runs release 55, image v6, with no WAN_PROFILE or command override. The UI sends no profile. The local v6 graph defaults to fast, six steps and LightX2V. Release 55 switched v5 to v6 at 17:37:46 UTC, about eight minutes before the local xy2.mp4 modification time. Fast is the likely profile for that clip, pending a matching job log. No endpoint settings were changed.

Both local Linux amd64 images built successfully. Worker `thinlay/character-replace:v6` has ID `4b97686cd851`. Loader `thinlay/character-replace:model-loader-v3` has ID `ff67fd37ae73`.

Reviewed `video/xy2.mp4` (480 × 848, 24 fps, 96 frames). Its metadata does not identify the worker or profile. At frame 32 there is a blue shoulder outline and the shoes have flat gray edges. Frames 76–77 show a difference in sharpness between the moving foreground arm and the character. The old horizontal reference bars are absent. The available 23-second sports source is a different shot. A synthetic straight edge through the current compositor at this resolution retained 77%, 57% and 29% of source pixels across the first three interior columns. This can expose old clothing colors. To separate mask errors from generation errors, compare the same source frame, track matte, decoded render and composite before changing the feather width. Record the worker profile from the job log.

On Windows, set `$env:OMP_NUM_THREADS=2` and run `venv/Scripts/python.exe -m unittest discover -s tests`. All 127 tests passed. The encoding test uses a simulated sampler and detector. A CPU smoke test in the local `thinlay/character-replace:v5` image also passed with the workspace nodes mounted read-only, real ComfyUI WanAnimateToVideo, simulated landmarks and a stub VAE. It checked mask polarity, face dimensions, background frames and trim counts for zero and five overlap frames. No real diffusion, relighting, DWPose inference or GPU performance was verified.

### Optional GPU validation after explicit approval

1. Confirm the selected profile and adapter load. The existing volume already has the replacement weights. BF16 additionally needs the 34.55 GB model. Retain the fast weights for rollback.
2. Start with a permitted four-second 480p clip at 24 fps. Inspect frames 76–78 around the first continuation, occluding props, hand contact, expression, lighting and silhouette. Include a landscape clip and an example with temporary tracking loss. Reject gray or black fill leaking into the result.
3. Record image tag, GPU, peak VRAM, elapsed seconds, cost and visual findings in this file for each profile. Check the 15-minute per-workflow timeout in `worker/picked_track.py`. Compare replace against bf16 to isolate precision. Compare fast against replace for the combined workflow change.
4. To roll back release 56, set `WAN_PROFILE=fast` on the renderer with the retained fast weights available. Missing model files fail startup. There is no automatic paid retry.
