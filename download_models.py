#!/usr/bin/env python3
"""Download all required models locally for pre-baking into Docker image."""
import hashlib
import sys
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import urllib.request
import time

os.environ['PYTHONIOENCODING'] = 'utf-8'

MODELS_DIR = Path("./models")

MODELS = (
    ("Comfy-Org/MiniMax-H3", "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors", "diffusion_models", 20970379616, "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779"),
    ("Comfy-Org/MiniMax-H3", "vae/minimax_h3_video_vae_int8_convrot.safetensors", "vae", 2811065184, "52a2c8c73583c86e4f41cdcce3a6ad0ea562987bc0bf3d60a0cef5f5c8e60c0e"),
    ("Comfy-Org/MiniMax-H3", "vae/minimax_h3_audio_vae_fp32.safetensors", "vae", 605254808, "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48"),
    ("Comfy-Org/Qwen3-VL", "text_encoders/qwen3vl_8b_int8_convrot.safetensors", "text_encoders", 9350798360, "8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f"),
    ("Comfy-Org/sam3.1", "checkpoints/sam3.1_multiplex_fp16.safetensors", "checkpoints", 1745546848, "9ba99c92703c2e8b4f47de2d34a539bb8e18923049e238b780d70dbe6368eb03"),
    ("Abiray/MiniMax-H3-GGUF", "text_encoders/qwen3vl_32b_minimax_h3_int4_convrot.safetensors", "text_encoders", 14952506709, "21fd2e2f06bc4fc422c6aa20893fe189edbbd9ab3068215f96e7a6cf2f6cb5bb"),
    ("Kijai/MiniMax-H3-experimental", "loras/minimax_h3_DMAD_4step_full_lora_avg_rank_39_bf16.safetensors", "loras", 366647000, "ddfdd94f4c9a0f32bf3649bb8e98ca20db572e4db6bcd9cca546a5b33ea32d11"),
)

def model_path(spec):
    subfolder = spec[2]
    filename = spec[1].split('/')[-1]
    return MODELS_DIR / subfolder / filename

def model_present(spec):
    path = model_path(spec)
    return path.is_file() and path.stat().st_size == spec[3]

def fetch_model(spec):
    repository, filename, _, size, digest = spec
    destination = model_path(spec)
    destination.parent.mkdir(parents=True, exist_ok=True)
    
    if model_present(spec):
        print(f"OK {destination.name} already present")
        return
    
    url = f"https://huggingface.co/{repository}/resolve/main/{filename}?download=true"
    partial = destination.with_suffix(destination.suffix + ".part")
    
    for attempt in range(1, 4):
        hasher = hashlib.sha256()
        total = 0
        try:
            print(f"[{attempt}/3] Downloading {destination.name}...")
            with urllib.request.urlopen(url, timeout=120) as response:
                content_length = response.headers.get('content-length')
                if content_length:
                    total_mb = int(content_length) / (1024 * 1024)
                    print(f"      Size: {total_mb:.1f} MB")
                
                with partial.open("wb") as out:
                    while True:
                        chunk = response.read(1 << 20)  # 1 MB chunks
                        if not chunk:
                            break
                        out.write(chunk)
                        hasher.update(chunk)
                        total += len(chunk)
                        print(f"      Downloaded: {total / (1024*1024):.1f} MB", end='\r')
            
            print()
            if total == size and hasher.hexdigest() == digest:
                partial.replace(destination)
                print(f"OK {destination.name} verified")
                return
            else:
                if total != size:
                    print(f"FAIL Size mismatch: got {total}, expected {size}")
                if hasher.hexdigest() != digest:
                    print(f"FAIL Hash mismatch")
        except Exception as error:
            print(f"FAIL Download error: {error}")
        
        partial.unlink(missing_ok=True)
    
    raise RuntimeError(f"Could not fetch {destination.name} after 3 attempts")

def main():
    print("Downloading models for pre-baking into Docker image...\n")
    
    with ThreadPoolExecutor(max_workers=1) as pool:
        futures = [pool.submit(fetch_model, spec) for spec in MODELS]
        for future in futures:
            try:
                future.result()
            except Exception as e:
                print(f"\nFAIL Error: {e}")
                return 1
    
    total_size = sum(spec[3] for spec in MODELS)
    total_size_gb = total_size / (1024**3)
    print(f"\nOK All models downloaded successfully ({total_size_gb:.1f} GB)")
    print(f"Models directory: {MODELS_DIR.resolve()}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
