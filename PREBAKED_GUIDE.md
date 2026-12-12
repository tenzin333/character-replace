# Pre-baked Models Guide

## Overview
This guide explains how to build a Docker image with models pre-baked, eliminating the **2-10 minute cold-start staging** on every RunPod Serverless job.

The pre-baked image starts the worker directly with models in `/opt/models`; it does not run the network-volume staging script.

## Trade-offs

| Aspect | Pre-baked | Network Volume (Current) |
|--------|-----------|------------------------|
| **Cold start delay** | None (models ready instantly) | 2-10 minutes per job |
| **Image size** | ~51 GB (huge) | ~16.9 GB |
| **Build time** | Very slow (~30-60 min) | Fast (~2 min) |
| **Push time** | Very slow (~10-20 min) | Fast (~1 min) |
| **Model updates** | Requires new image rebuild | Update volume, restart |
| **Best for** | Serverless with stable models | Frequent model updates |

## Building Pre-baked Image

### Step 1: Download Models Locally
```bash
cd C:\AI\CharacterReplace
python download_models.py
```

This downloads all 7 models (~51 GB) to `./models/` directory:
- `diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors` (~20 GB)
- `vae/minimax_h3_video_vae_int8_convrot.safetensors` (~2.8 GB)
- `vae/minimax_h3_audio_vae_fp32.safetensors` (~605 MB)
- `text_encoders/qwen3vl_8b_int8_convrot.safetensors` (~9.3 GB)
- `checkpoints/sam3.1_multiplex_fp16.safetensors` (~1.7 GB)
- `text_encoders/qwen3vl_32b_minimax_h3_int4_convrot.safetensors` (~14.9 GB)
- `loras/minimax_h3_DMAD_4step_full_lora_avg_rank_39_bf16.safetensors` (~366 MB)

### Step 2: Build the Image
```bash
docker build -f Dockerfile.prebaked -t thinlay/character-replace:prebaked-v1 .
```

This will:
1. Build the base image with ComfyUI and dependencies (~10 min)
2. Copy all 51 GB of models into `/opt/models/` (~20-30 min depending on disk I/O)
3. Create a final image of ~51 GB compressed (~10-15 GB on disk)

### Step 3: Push to Docker Hub
```bash
docker push thinlay/character-replace:prebaked-v1
```

This will upload ~10-15 GB to Docker Hub (~10-30 min depending on connection).

### Step 4: Deploy to RunPod
1. Go to RunPod Serverless endpoint settings
2. Update Container Image to: `thinlay/character-replace:prebaked-v1`
3. Remove the network volume mount (not needed anymore)
4. Set env vars as before

## Expected Results

**Before (Network Volume):**
```
Container start: 10:55:50
Staging complete: 10:56:05 to 11:05:50 (varies 2-10 min)
Render starts: 11:05:50
```

**After (Pre-baked):**
```
Container start: 10:55:50
Render starts: 10:55:55 (seconds, not minutes!)
```

## Reverting to Network Volume
If you need to switch back:
```bash
# Edit Dockerfile (not .prebaked)
ENV COMFY_MODELS_DIR=/runpod-volume/models

# Rebuild and push
docker build -t thinlay/character-replace:latest .
docker push thinlay/character-replace:latest
```

## Troubleshooting

**Issue: Disk space during build**
- Pre-baking requires ~100 GB free on build machine (51 GB models + 15-20 GB intermediate layers)
- Use an external SSD if needed

**Issue: Build takes forever**
- Disk I/O is the bottleneck (copying 51 GB)
- Use NVMe SSD for faster builds
- Run on RunPod Pod with network volume, build there, export image

**Issue: Image push times out**
- Split into chunks: `docker tag ... v1`, push later manually
- Use `--tlscacert`, increase timeout, or use a faster connection

## When to Use

✅ **Pre-baked is best if:**
- Models rarely change
- You care about render speed
- You're on Serverless (no idle costs)
- You have a fast internet connection for initial push

❌ **Network volume is better if:**
- You update models frequently
- You want quick image deploys
- Push time is a bottleneck
- You have limited disk space

## Next Steps
1. Run `python download_models.py` to get the models
2. Build with `docker build -f Dockerfile.prebaked ...`
3. Test locally if needed
4. Push and deploy to RunPod
