# Wan rendering handoff

## Current H3 work

The user switched production to H3 and prefers text descriptions. Keep H3 active. The Wan release notes below are historical. Local changes only, with no paid render or deployment.

For explicit main-subject descriptions such as “the girl in the main frame”, the H3 handler now compares saved mask areas if matches overlap. One selected track must cover at least 90% of the clip and every frame with a competing match. It must always be larger and at least three times the size of each competitor in 90% of their shared frames. This is a prominence heuristic. It does not measure optical focus. H3 Montage consumes the winning track directly. Missing evidence or a changing lead still stops the job. Tests use synthetic saved tracks in `tests/test_runpod_worker_handler.py`.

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

### 2026-12-26 UI revamp: ember theme + render queue (web only, not deployed)

- Restyled to match `video/referencedesign.mp4`: ember gradient, film grain, glass panels, light pill buttons, Outfit + Figtree fonts (`web/app/layout.tsx`).
- `web/app/styles.css`: colour remap plus an "Ember theme" block. `web/app/landing.css`: same palette, same class names.
- `web/app/studio.tsx`: hero heading, plus `RenderQueue` under the output preview. It reuses the 7 s dashboard poll (no new API), lists running/queued jobs then recent finished ones (3 max when idle), and clicking one shows it in the preview.
- Recent creation cards no longer link to History: a click shows the job in the preview. Each card has Use again / Download / Delete (shown on hover, always on touch). "Reuse settings" is renamed "Use again" (also in History and the preview); the loader is now `reuseJob(id)` in `studio.tsx`, still fed by `/studio?reuse=<id>`.
- Verified: `npm test` 40 pass, `npm run check` clean, headless screenshots of landing, studio, pricing. Not verified: the signed-in queue/history with real jobs.

### 2026-12-25 Draw-a-box picker (web only, not deployed)

- Why: the browser scan (EfficientDet-Lite0 + MobileNet look) splits one person into several entries, so users fall back to the description, which can refuse with multiple matches.
- What: "Who should be replaced?" now has "Draw a box" (default) and "Pick from list". `web/app/box-picker.tsx` lets the user pause on a frame of the chosen part and drag a box. Each box is sent as a normal `TargetHint` (`web/lib/box-marks.ts`) in one target, so worker v13 needs no change: SAM 3.1 seeds from the largest box and tracks forwards and backwards.
- Extra boxes at other moments are optional checkpoints (max 8). With `MIN_AGREEMENT` 0.6, a drift to another person at a checkpoint makes picked tracking fall back to people analysis instead of rendering the wrong person. With one box nothing detects a drift.
- Marks snap to the worker's 24 fps frames, are rounded so they pass `parseTargets` at the frame edge, and reset when the video or part changes. Reuse restores a single target of at most 8 hints as boxes; otherwise it uses the list as before.
- Verified: `npm test` (40 pass, 6 new in `tests/box-marks.test.mjs`) and `npm run check`. Not verified: in a real browser, and a real one-box SAM run on a close-contact clip.

### 2026-12-25 "More than one person matched the target at the same time" (diagnosis only)

- Role: "the girl in the main frame who is lying on the bed". That exact message only comes from `select_render_strategy` with no `resolve_overlap`. That is the H3 description path in images up to v11, where the handler called `select_render_strategy(analysis)` directly.
- v12 and v13 call `h3_description_target` instead. This role matches `_MAIN_SUBJECT` ("main frame") and has no exclusion, so the biggest-person tie-break runs. The Wan path always passes a resolver. So on v12 or v13 neither path can print this message, and the failed job ran an older image (likely before the v13 rollout).
- If v13 still refuses, the message becomes "…without a clear main subject" (the H3 rule needs the girl in at least 90 % of frames and at least 3× bigger than the other person in at least 90 % of the frames they share) or "Different masks matched the description at frame N" (Wan). The reliable route then is picking her in the browser (targets → SAM 3.1 tracking), which skips description matching.

### 2026-12-25 xy9 review: CLIP head crop reverted, occlusion-aware swap and rim (local v11, not built)

`video/xy9.mp4` is byte-identical to `xy8.mp4`. The renderer template was on v10. The blue rim is gone, and faces and glasses are clean. Compared with xy7 (v8), the outfit regressed: the source player's green socks appear in nearly every frame, and dark bands sit at the knees and waist where the source kit's sock tops and shorts hem were. xy7 shows none of this. Of the v10 changes, only the CLIP Vision head crop affects Wan's generation. Swap, GFPGAN and matte grow all run afterwards. Inference, not shown: with only a face in CLIP, Wan lost the outfit cue and copied the scene's kit. Node 11 encodes the full fitted reference again (`["2", 3]`, as in v8), and the head-crop output is removed. Identity now comes from the face swap.

The occlusion glitches (frames 46–49 and 57–59) have two separate causes:

- **Face through the hand.** xy7 shows his hand solid in front of her face, and xy9 shows her face pasted over it. The swap assumed an unobstructed face. BiSeNet face parsing (`facefusion/models-3.0.0` `bisenet_resnet_34.onnx`, MIT) now maps the uncovered face on the frame before the swap, keeping skin, brows, eyes, glasses, nose and lips only. The swap and enhancer blend only there, so hands, the ball and hair strands stay in front. A face less than 70% uncovered within its landmark hull is left as Wan rendered it. Landmarks whose eye distance jumps more than 30% from the median of the track's neighbouring four frames on each side are treated as locked onto something else and skipped. Evidence: the real `swap_faces` on xy7 frames 40–62, with a deliberately coarse track that includes the hand, swapped 14 frames, skipped 4 as covered and 1 as unsteady. In the output the ball (56–57) and hand (58) stay in front, frame 59 is untouched, and the hair strands in 46–49 stay hair. Glasses appear only where Wan drew them (56–58 but not 46–49), because the swap and GFPGAN do not add glasses.
- **Objects held in the lips.** A stock photo of a lollipop pressed into the lips failed with the parser alone. It labelled the candy as lips, and the swap redrew it as an open mouth. XSeg (`facefusion/models-3.0.0` `dfl_xseg.onnx`, DeepFaceLab, **GPL-3.0**) now also masks the blend, as FaceFusion's occlusion mask does. It runs on the swap's own aligned 128 px crop, resized to 256, as NHWC BGR. On Wan's soft frames XSeg keeps only 77–90% of a clear, uncovered face (xy7 frames 10, 20, 30), so it only shapes the blend. The parser alone decides the 70% covered rule; with XSeg included, 17 of 24 clear faces were wrongly skipped. Evidence with the real models: the photo keeps the candy and stick, and the lips still wrap the candy. 24 of 24 drawn-lollipop frames on xy7 were swapped with the lollipop intact. xy7 frames 40–62 are unchanged from the parser-only result.
- **Faces cut off by the frame edge.** DWPose reported the photo's off-screen eyes at y = −14 with 0.97 confidence, and the swap pasted a band of the reference's glasses along the top. Faces with any of the five points outside the frame are now skipped.
- Single-file runs of `tests/test_faceswap.py` hit a torch re-import error from the `sys.modules` patching. This was already the case before these changes. Run the whole suite with `unittest discover`.
- **Blue ring around the ball.** The v10 grow skipped enclosed holes and grew blindly at the outline, so it could eat a thin occluder touching the edge. `grow_matte` now takes a rim pixel only when its source colour leans at least 25% from the colour just beyond the rim toward the person's nearest interior colour. It applies the same rule at the outline and around holes. The kit rim goes, while a hand or ball keeps its pixels. This has been verified only on synthetic frames, because the source and matte are not local.
- Not addressed: the white blob beside the ball in frames 46–49 is Wan's own drawing of her top while the ball is blacked out of its input. It is generation quality, not compositing.

139 Python tests passed. Rebuild as v11, plus model-loader-v6 for the parser (93,632,546 bytes) and XSeg (70,343,569 bytes), about 0.16 GB more on the volume. Run the loader before switching the renderer, because missing models fail worker startup. Licences: inswapper and buffalo_l are non-commercial, and XSeg is GPL-3.0. Review both before any commercial launch.

### 2026-12-25 xy7 review: edge rim, glasses and GPU face pass (local v10, not pushed)

`video/xy7.mp4` (576 × 1024, 96 frames, face swap on) showed a 4–6 px saturated blue line along the original player's outline (frame 20 at x 100–150: B 40–104 against a crowd near 10) and warped glasses in every face frame, frontal included.

- **Edge rim.** Most likely cause: the tracking matte stops short of the original player's blurred edge. Their blue kit survives outside it, and the backing estimate pulls it inward. `CharacterReplaceComposite` takes an optional `grow`. The Wan graph passes `max(1, round(edge / 200))` (2 px at 480p, 3 at 576p). Enclosed holes, such as a ball in front of the player, are not grown into. H3 workflows keep `grow=0`. It is verified only on synthetic frames, since xy7's source and matte are not local.
- **Glasses.** inswapper at 128 px ghosts glasses where the reference's and the render's frames disagree. GFPGAN 1.4 (`facefusion/models-3.0.0`, Apache-2.0) now redraws each swapped face at 512 px with FaceFusion's 80% blend, inside the track and face outline. A glasses-wearing reference taken from xy7 frame 88, applied to xy6's unswapped frames, gave intact glasses on downward (pitch about 2.2) and frontal frames. Mean ArcFace cosine was 0.06 before and 0.68 after. Faces with yaw above 0.6 eye distances are left as rendered.
- **Speed.** ONNX Runtime is now `onnxruntime-gpu==1.32.0`, which runs on the image's CUDA 13.2 with a 4 GiB arena cap. 96 frames took 242 s on four CPU threads and 55 s on an RTX 4050 laptop GPU, most of it CPU DWPose. The CPU provider remains the fallback.
- The manifest gains `gfpgan_1.4.onnx` (340,299,087 bytes), so run model-loader-v5 before v10. 138 Python tests passed.

### 2026-12-25 face swap after Wan (local, not pushed)

The user approved an InsightFace face swap pass and accepted its non-commercial licence. `CharacterPoseOutput` now swaps the reference face onto each saved frame (`comfy_nodes/character_replace_pick/faceswap.py`). DWPose finds the face on the rendered frame inside each selected track. inswapper_128 (`ezioruan/inswapper_128.onnx`) runs with the buffalo_l ArcFace embedding (`deepghs/insightface` `buffalo_l/w600k_r50.onnx`) on CPU through ONNX Runtime 1.22.0. The blend is limited to the track mask and a feathered landmark face outline, so pixels outside the track and the reference's hairline are never pasted. Wan's continuation tail stays unswapped. `WAN_FACE_SWAP=0` on the renderer turns it off. Both models are in every profile's manifest, so the shared volume needs a loader run before the new worker can start.

Evidence: the real `swap_faces` ran on all 96 frames of `video/xy6.mp4` in a v8 container, with a full-frame mask and a bearded stand-in reference (the paired reference was unavailable). Faces were swapped on 89 frames. Mean ArcFace cosine to the reference rose from −0.01 to 0.53 (0.71 without the face outline, which pasted a dark hairline band). This score uses the same ArcFace model the swapper targets, so it favours the swap. Visual review showed the identity in every face-visible frame with no band. CPU time was about 1.05 seconds per frame with four threads. 136 Python tests passed. No GPU run or production track mask has been tested.

### 2026-12-25 xy6.mp4 review and CLIP Vision head crop (local, not built)

`video/xy6.mp4` (480 × 848, 96 frames) came from image v8, whose worker and node code matches `wan-selection-local`. Glasses, striped top and shorts carry through, but the face is about 45 px wide, roughly 6 × 6 VAE latents. The paired reference was not available, so likeness was judged by eye only.

Evidence: `CLIPVisionEncode` with `crop="none"` resizes straight to 224 × 224 (`comfy/clip_model.py`, `clip_preprocess`). A 480 × 848 fitted portrait therefore reached CLIP squashed 1.77× horizontally, with a small face. `CharacterPoseInputs` now returns an eleventh output: a square head crop (2.5× the DWPose face-landmark extent) from the full-resolution reference, resized to 224. Node 11 encodes that crop instead. The VAE `reference_image` is unchanged. If no confident face is found, the fitted reference is used as before. All 130 Python tests passed. The crop has not been run with the real DWPose model or on a GPU. Hypothesis, not yet shown: a sharper face embedding improves likeness. The small output face size remains a hard limit at 480p.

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
