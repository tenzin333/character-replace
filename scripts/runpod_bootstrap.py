#!/usr/bin/env python3
"""Install and launch OpenJutsu on a Runpod Pod or Serverless worker."""
import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

COMFY = Path(os.environ.get("COMFYUI_DIR", "/workspace/runpod-slim/ComfyUI"))
APP = Path(os.environ.get("OPENJUTSU_DIR", "/workspace/openjutsu"))
MODEL_DIR = Path(os.environ.get("COMFY_MODELS_DIR", COMFY / "models"))
OPENJUTSU_REV = "7fe118bb5a61fcfac0148e1bfea3dd29884dbf26"
COMFY_PORT, PROXY_PORT, WEB_PORT = 18188, 8189, 8080

NODES = {
    "ComfyUI-MiniMaxH3-Context-Loop": "https://github.com/ethanfel/ComfyUI-MiniMaxH3-Context-Loop.git",
    "ComfyUI-Fantastic-MiniMaxH3-PromptBuilder": "https://github.com/Adudeguyman/ComfyUI-Fantastic-MiniMaxH3-PromptBuilder.git",
    "ComfyUI-VideoHelperSuite": "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git",
    "comfyui-h3-oneclick-swap": "https://github.com/D3voz/comfyui-h3-oneclick-swap.git",
    "comfyui-websocket-reconnect-fix": "https://github.com/D3voz/comfyui-websocket-reconnect-fix.git",
    "ComfyUI-KJNodes": "https://github.com/kijai/ComfyUI-KJNodes.git",
}
NODE_REVISIONS = {
    "ComfyUI-MiniMaxH3-Context-Loop": "43afeffcc570beb5f7382593e79e4b211c7e02f6",
    # Pinned so the memory patches below always find the code they were written for.
    "comfyui-h3-oneclick-swap": "e44a56e92920000e675d14be484aea0d7498d63e",
    "ComfyUI-VideoHelperSuite": "079c7abc852394afeec2f516696b13372e23fb35",
}

# Copied into ComfyUI's folder: the patched nodes import it to keep big tensors on disk.
SPILL_MODULE = Path(__file__).with_name("character_replace_spill.py")
SPILL_IMPORT = "import character_replace_spill"

# Memory patches for long videos. SAM 3 keeps every tracked person's mask for every frame (about 0.43 GB per track
# for 140 s), and two steps briefly held all of it again: ComfyUI's tracker padded every frame and then stacked
# them into a second copy, and H3 Track Crops unpacked each track for the whole video at once (about 7 GB per
# track) just to measure it. Both now produce the same result in place or in slices.
# The video itself is the rest: every frame as float32 (about 11 MB at 720p), plus whole-video copies scaled for
# SAM (about 7 MB a frame) and the motion reference. The loader, the scaler, the tracker and H3 Montage Tracks now
# put those tensors in files on the container disk (character_replace_spill.py) when CHARACTER_REPLACE_SPILL_DIR
# is set, and fall back to RAM as before when it is not or the disk is full.
MEMORY_PATCHES = (
    (
        Path("comfy/ldm/sam3/tracker.py"),
        "        max_obj = max(m.shape[0] for m in all_masks if m is not None)\n"
        "        sample = next(m for m in all_masks if m is not None)\n"
        "        empty_packed = torch.zeros(max_obj, *sample.shape[1:], dtype=torch.uint8, device=sample.device)\n"
        "        for i, m in enumerate(all_masks):\n"
        "            if m is None:\n"
        "                all_masks[i] = empty_packed\n"
        "            elif m.shape[0] < max_obj:\n"
        "                pad = torch.zeros(max_obj - m.shape[0], *m.shape[1:], dtype=torch.uint8, device=m.device)\n"
        "                all_masks[i] = torch.cat([m, pad], dim=0)\n"
        "        return {\"packed_masks\": torch.stack(all_masks, dim=0), \"n_frames\": N, \"scores\": obj_scores}\n",
        "        max_obj = max(m.shape[0] for m in all_masks if m is not None)\n"
        "        sample = next(m for m in all_masks if m is not None)\n"
        "        # character-replace memory patch: fill one tensor and free each frame once copied.\n"
        "        # On the worker that tensor is a file on disk, not RAM (character_replace_spill).\n"
        "        shape = (len(all_masks), max_obj, *sample.shape[1:])\n"
        "        packed = None\n"
        "        if sample.device.type == \"cpu\":\n"
        "            " + SPILL_IMPORT + "\n"
        "            packed = character_replace_spill.empty(shape, torch.uint8, \"people masks\")\n"
        "        if packed is None:\n"
        "            packed = torch.zeros(shape, dtype=torch.uint8, device=sample.device)\n"
        "        del sample\n"
        "        for i, m in enumerate(all_masks):\n"
        "            if m is not None:\n"
        "                packed[i, :m.shape[0]] = m\n"
        "                all_masks[i] = None\n"
        "        return {\"packed_masks\": packed, \"n_frames\": N, \"scores\": obj_scores}\n",
    ),
    (
        Path("custom_nodes/comfyui-h3-oneclick-swap/__init__.py"),
        "            m = unpack_masks(packed[:, i])\n"
        "            areas = m.sum((1, 2)).tolist()\n"
        "            least = MIN_AREA * m.shape[1] * m.shape[2]\n",
        "            # character-replace memory patch: measure the track in slices of frames.\n"
        "            areas = [a for j in range(0, packed.shape[0], 64) for a in unpack_masks(packed[j:j + 64, i]).sum((1, 2)).tolist()]\n"
        "            least = MIN_AREA * packed.shape[2] * packed.shape[3] * 8\n",
    ),
    (
        Path("custom_nodes/ComfyUI-VideoHelperSuite/videohelpersuite/load_video_nodes.py"),
        "        images = torch.from_numpy(np.fromiter(gen, np.dtype((np.float32, (new_height, new_width, 4 if alpha else 3)))))\n",
        "        # character-replace memory patch: write the frames to a file on disk instead of RAM.\n"
        "        " + SPILL_IMPORT + "\n"
        "        images = character_replace_spill.frames(gen, (new_height, new_width, 4 if alpha else 3), yieldable_frames)\n"
        "        if images is None:\n"
        "            images = torch.from_numpy(np.fromiter(gen, np.dtype((np.float32, (new_height, new_width, 4 if alpha else 3)))))\n",
    ),
    (
        Path("comfy_extras/nodes_images.py"),
        "        samples = image.movedim(-1, 1)\n"
        "        s = comfy.utils.common_upscale(samples, width, height, upscale_method, \"disabled\")\n"
        "        s = s.movedim(1, -1)\n"
        "        return IO.NodeOutput(s)\n",
        "        samples = image.movedim(-1, 1)\n"
        "        # character-replace memory patch: scale a long video in batches into a file on disk instead of RAM.\n"
        "        " + SPILL_IMPORT + "\n"
        "        s = character_replace_spill.upscale(samples, width, height, upscale_method)\n"
        "        if s is None:\n"
        "            s = comfy.utils.common_upscale(samples, width, height, upscale_method, \"disabled\")\n"
        "        s = s.movedim(1, -1)\n"
        "        return IO.NodeOutput(s)\n",
    ),
    (
        Path("custom_nodes/comfyui-h3-oneclick-swap/__init__.py"),
        "            packed = torch.from_numpy(data[\"packed_masks\"])\n",
        "            # character-replace memory patch: stream the masks into a file on disk instead of RAM.\n"
        "            " + SPILL_IMPORT + "\n"
        "            packed = character_replace_spill.npz_member(path, \"packed_masks\", \"people masks\")\n"
        "            if packed is None:\n"
        "                packed = torch.from_numpy(data[\"packed_masks\"])\n",
    ),
)

# Prompt patches for H3's swap prompt (build_prompt in comfyui-h3-oneclick-swap). Upstream writes it for one real person
# replacing another: "the person from <Picture 1>", "live-action footage with natural skin tones". With a picture of an
# animal or a cartoon character, H3 draws the picture where the person is easy to see, but where they are tangled with
# someone (a tackle, a hug) it falls back on that text and draws an ordinary man, or takes on the look of the person
# holding them. The wording now fits any picture and holds the look through those moments; for a real person it says
# the same as before.
# H3 also dressed people in clothes and accessories their picture does not show, so the prompt limits them to what it
# shows. That rule names no garment or accessory: H3 tends to draw whatever its prompt names, even after "no".
PROMPT_PATCHES = (
    (
        Path("custom_nodes/comfyui-h3-oneclick-swap/__init__.py"),
        "        lines.append(\"<Subject %d> is the person from <Picture %d>. %sThey replace %s in <Video 1>, in every shot where that person appears. \"\n"
        "                     \"Their face, hair, body and clothing all come from <Picture %d>.\" % (i, pic, desc + \" \" if desc else \"\", role, pic))\n",
        "        # character-replace prompt patch: any picture, not only a real person; the description says what it is.\n"
        "        desc, _, look = (part.strip() for part in desc.partition(\"[[look]]\"))\n"
        "        lines.append(\"<Subject %d> is the one shown in <Picture %d>. %sThey replace %s in <Video 1>, \"\n"
        "                     \"in every shot where that person appears. Their face, body, shape, surface and clothing all come from <Picture %d>, in its own style. \"\n"
        "                     % (i, pic, desc + \" \" if desc else \"\", role, pic))\n"
        "        # What the user asked for wins over the picture; without it, only what the picture shows.\n"
        "        lines[-1] += (\"Requested look for <Subject %d>, which takes priority over <Picture %d>: %s Apart from that, \" % (i, pic, look) if look else \"\")\n"
        "        lines[-1] += (\"they\" if look else \"They\") + \" wear and carry only what <Picture %d> shows, with nothing added.\" % pic\n",
    ),
    (
        Path("custom_nodes/comfyui-h3-oneclick-swap/__init__.py"),
        "        \"Live-action footage in the same setting as <Video 1>, with natural skin tones and the source lighting and lens perspective. \"\n",
        "        # character-replace prompt patch: the replacement keeps its own look (a cartoon stays a cartoon).\n"
        "        \"Footage in the same setting as <Video 1>, with the source lighting and lens perspective. Each replacement keeps the exact look \"\n"
        "        \"and style of its picture in every frame and is never drawn as someone else instead. \"\n",
    ),
    (
        Path("custom_nodes/comfyui-h3-oneclick-swap/__init__.py"),
        "        lines.append(\"<Subject %d> (all shots): fully_preserved - the referenced facial identity, hair, skin tone and complete outfit remain consistent \"\n",
        "        # character-replace prompt patch: the look of the picture, not a human face, is what stays.\n"
        "        lines.append(\"<Subject %d> (all shots): fully_preserved - the look of its picture, face, body, surface and complete outfit, remains consistent \"\n",
    ),
    (
        Path("custom_nodes/comfyui-h3-oneclick-swap/__init__.py"),
        "        \"without adding transitions or changing speed.\" % (\", \".join(\"%s is always the person in <Picture %d>\" % (role, pic) for _, role, _, pic in swap),\n",
        "        \"without adding transitions or changing speed.\" % (\", \".join(\"%s is always the one in <Picture %d>\" % (role, pic) for _, role, _, pic in swap),\n",
    ),
    (
        Path("custom_nodes/comfyui-h3-oneclick-swap/__init__.py"),
        "    for i, role, _, _ in swap:\n"
        "        lines.append(\"<Subject %d> performs every action of %s: the same gestures, steps, gaze, expressions and mouth shapes at the same moments.\" % (i, role))\n",
        "    for i, role, desc, pic in swap:\n"
        "        lines.append(\"<Subject %d> follows %s frame by frame in <Video 1>. Match their facing direction, head turns, hand contacts, \"\n"
        "                     \"gestures, footsteps, pauses, gaze, expressions and mouth shapes at the same moments. Keep back views facing away \"\n"
        "                     \"and profile views in profile. Use the picture for appearance only.\" % (i, role))\n"
        "        # character-replace prompt patch: hold the look where the person is hard to see.\n"
        "        lines.append(\"<Subject %d> keeps the look of <Picture %d> in every frame, also while partly hidden, lying down, tangled with \"\n"
        "                     \"or held by someone else, and never takes on the look of anyone else in <Video 1>.\" % (i, pic))\n"
        "        # character-replace prompt patch: nothing the picture does not show, whatever the grey figure's outline suggests.\n"
        "        lines.append(\"The outline of the grey figure shows pose only, not what <Subject %d> wears or carries. Any part of them that \"\n"
        "                     \"<Picture %d> does not show stays plain and simple, in keeping with what it does show.\" % (i, pic))\n"
        "        look = desc.partition(\"[[look]]\")[2].strip()\n"
        "        if look:\n"
        "            lines.append(\"<Subject %d> has the requested look in every frame: %s\" % (i, look))\n",
    ),
)

# What Qwen3-VL is asked to say about each picture; its answer goes into H3's prompt. Upstream asks for the "complete
# outfit including footwear", so for a picture cut off at the waist it made up the rest and H3 drew it.
DESCRIBE_PICTURE = (
    "Describe the person in this picture for a casting sheet, in one sentence of about 40 words: apparent age and gender, "
    "hair, facial hair, skin tone, build, and their complete outfit including footwear. No preamble, no background."
)
DESCRIBE_VISIBLE = (
    "Describe the person in this picture for a casting sheet, in one sentence of at most 40 words: apparent age and gender, "
    "hair, facial hair, skin tone, build, and only the clothing and accessories clearly visible in the picture. "
    "Leave out anything hidden, cut off or uncertain, without saying that it is missing. No preamble, no background."
)
# Pictures described in each swap workflow.
DESCRIBED_PICTURES = {"simple": 1, "advanced": 4, "advanced_maxq": 2, "montage": 4}

OPENJUTSU_MARGIN_PATCHES = (
    (
        Path("lib/simple.ts"),
        "export const MARGINS = { tight: 20, normal: 40, loose: 60 } as const;\n",
        "export const MARGINS = { minimal: 8, tight: 20, normal: 40, loose: 60 } as const;\n",
    ),
    (
        Path("lib/object.ts"),
        "export const OBJECT_MARGINS = { tight: 10, normal: 20, loose: 40 } as const;\n",
        "export const OBJECT_MARGINS = { minimal: 8, tight: 10, normal: 20, loose: 40 } as const;\n",
    ),
    (
        Path("lib/object.ts"),
        "    grow.expand = moving ? 0 : { tight: 0, normal: 2, loose: 4 }[settings.margin];\n",
        "    grow.expand = moving ? 0 : { minimal: 0, tight: 0, normal: 2, loose: 4 }[settings.margin];\n",
    ),
    (
        Path("components/openjutsu.tsx"),
        '        <span>Mask margin <small>{margin === checked ? `Showing ${checked}.` : `Showing ${checked}; check again to see ${margin}.`} Tight keeps more background, loose gives a bigger character more room.</small></span>\n',
        '        <span>Mask margin <small>{margin === checked ? `Showing ${checked}.` : `Showing ${checked}; check again to see ${margin}.`} Minimal keeps the mask closest to the tracked person; loose gives a bigger character more room.</small></span>\n',
    ),
)

# The user's own words for the new character. OpenJutsu appends them, after a marker, to what Qwen3-VL says about the
# picture; the prompt patches above split them off again. They reach the plan's run name too, so H3 never reuses
# clips made for another look.
LOOK_FIELD = 'look: String(form.get("look") ?? "").replace(/[\\s<>{}[\\]]+/g, " ").trim().slice(0, 300), '
OPENJUTSU_LOOK_PATCHES = (
    (
        Path("lib/simple.ts"),
        "  clipSeconds: number;\n};\n\ntype MaskNodes",
        "  clipSeconds: number;\n  look?: string; // the new character's look, on top of the picture\n};\n\ntype MaskNodes",
    ),
    (
        Path("lib/simple.ts"),
        "export function pruneSimple(",
        "export function addLook(graph: ApiGraph, plan: string, look = \"\") {\n"
        "  if (!look) return;\n"
        "  const inputs = graph[plan].inputs;\n"
        "  graph.character_look = {\n"
        "    class_type: \"StringConcatenate\",\n"
        "    inputs: { string_a: inputs.picture_1_text, string_b: `[[look]] ${look}`, delimiter: \" \" },\n"
        "    _meta: { title: \"Requested look\" },\n"
        "  };\n"
        "  inputs.picture_1_text = [\"character_look\", 0];\n"
        "}\n\n"
        "export function pruneSimple(",
    ),
    (
        Path("lib/simple.ts"),
        "  plan.roles = settings.role.replace(/\\s+/g, \" \").trim();\n",
        "  plan.roles = settings.role.replace(/\\s+/g, \" \").trim();\n  addLook(graph, NODES.plan, settings.look);\n",
    ),
    (
        Path("lib/advanced.ts"),
        "import { MARGINS, dropNoLipSync,",
        "import { MARGINS, addLook, dropNoLipSync,",
    ),
    (
        Path("lib/advanced.ts"),
        "  clipSeconds: number;\n};\n\nconst HAT",
        "  clipSeconds: number;\n  look?: string; // the first picture's requested look\n};\n\nconst HAT",
    ),
    (
        Path("lib/advanced.ts"),
        "role || ordinal(i, pictures)).join(\"\\n\") : \"\";\n",
        "role || ordinal(i, pictures)).join(\"\\n\") : \"\";\n  addLook(graph, nodeByTitle(graph, PLAN), settings.look);\n",
    ),
    (
        Path("app/api/jobs/route.ts"),
        "const settings: SimpleSettings = { role",
        "const settings: SimpleSettings = { " + LOOK_FIELD + "role",
    ),
    (
        Path("app/api/jobs/route.ts"),
        "settings: { roles, noLipSync",
        "settings: { " + LOOK_FIELD + "roles, noLipSync",
    ),
)

# What an earlier build wrote in place of a patch's original, for a Pod whose ComfyUI was patched before: the
# core ComfyUI files are not reset by git like the pinned nodes.
EARLIER_PATCHES = {
    Path("comfy/ldm/sam3/tracker.py"): (
        "        max_obj = max(m.shape[0] for m in all_masks if m is not None)\n"
        "        sample = next(m for m in all_masks if m is not None)\n"
        "        # character-replace memory patch: fill one tensor and free each frame once copied.\n"
        "        packed = torch.zeros(len(all_masks), max_obj, *sample.shape[1:], dtype=torch.uint8, device=sample.device)\n"
        "        del sample\n"
        "        for i, m in enumerate(all_masks):\n"
        "            if m is not None:\n"
        "                packed[i, :m.shape[0]] = m\n"
        "                all_masks[i] = None\n"
        "        return {\"packed_masks\": packed, \"n_frames\": N, \"scores\": obj_scores}\n",
    ),
}

MODELS = (
    ("Comfy-Org/MiniMax-H3", "diffusion_models/minimax_h3_ref2va_pruned_int8_convrot.safetensors", "diffusion_models", 20970379616, "9255f52b6677845ad238f20dfaafa94727053694127ab7f255c048f0f9365779"),
    ("Comfy-Org/MiniMax-H3", "vae/minimax_h3_video_vae_int8_convrot.safetensors", "vae", 2811065184, "52a2c8c73583c86e4f41cdcce3a6ad0ea562987bc0bf3d60a0cef5f5c8e60c0e"),
    ("Comfy-Org/MiniMax-H3", "vae/minimax_h3_audio_vae_fp32.safetensors", "vae", 605254808, "8e505d95dd1561d47abd43d4238fd40d9bb1ae9e147ed0a4cba778d76ae4db48"),
    ("Comfy-Org/Qwen3-VL", "text_encoders/qwen3vl_8b_int8_convrot.safetensors", "text_encoders", 9350798360, "8bfd0f6e12abf2d2d697ecc888e5e90b0d6741d6708f05799f53afa560452e8f"),
    ("Comfy-Org/sam3.1", "checkpoints/sam3.1_multiplex_fp16.safetensors", "checkpoints", 1745546848, "9ba99c92703c2e8b4f47de2d34a539bb8e18923049e238b780d70dbe6368eb03"),
    ("Abiray/MiniMax-H3-GGUF", "text_encoders/qwen3vl_32b_minimax_h3_int4_convrot.safetensors", "text_encoders", 14952506709, "21fd2e2f06bc4fc422c6aa20893fe189edbbd9ab3068215f96e7a6cf2f6cb5bb"),
    ("Kijai/MiniMax-H3-experimental", "loras/minimax_h3_DMAD_4step_full_lora_avg_rank_39_bf16.safetensors", "loras", 366647000, "ddfdd94f4c9a0f32bf3649bb8e98ca20db572e4db6bcd9cca546a5b33ea32d11"),
)


def wan_models(profile):
    if profile not in ("fast", "replace", "bf16"):
        raise ValueError("WAN_PROFILE must be fast, replace or bf16.")
    repo = "Comfy-Org/Wan_2.2_ComfyUI_Repackaged"
    model = ("Kijai/WanVideo_comfy_fp8_scaled", "Wan22Animate/Wan2_2-Animate-14B_fp8_e4m3fn_scaled_KJ.safetensors", "diffusion_models", 18401760586, "2936b31473a967e7a429a6646bba60e7862d0938e178b58b2a140f391dd5b8e6")
    if profile == "bf16":
        model = (repo, "split_files/diffusion_models/wan2.2_animate_14B_bf16.safetensors", "diffusion_models", 34549787368, "7d37cb0120488dec2a061135aa3018426925318a60838c3de935c829abc88667")
    if profile == "fast":
        lora = ("Kijai/WanVideo_comfy", "Lightx2v/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors", "loras", 738005744, "85c4a61c30e0497aa44b91d93a893b624708461a56fe5485183b28fa07e2dfb3")
    else:
        lora = (repo, "split_files/loras/wan2.2_animate_14B_relight_lora_bf16.safetensors", "loras", 1436673432, "5f4b6b9d3bc745a86e7bfd511f3880d90cf59c3bded9584d92c028f583fa74a3")
    return (
        model, lora,
        ("Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "split_files/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors", "text_encoders", 6735906897, "c3355d30191f1f066b26d93fba017ae9809dce6c627dda5f6a66eaa651204f68"),
        ("Comfy-Org/Wan_2.2_ComfyUI_Repackaged", "split_files/vae/wan_2.1_vae.safetensors", "vae", 253815318, "2fc39d31359a4b0a64f55876d8ff7fa8d780956ae2cb13463b0223e15148976b"),
        ("Comfy-Org/Wan_2.1_ComfyUI_repackaged", "split_files/clip_vision/clip_vision_h.safetensors", "clip_vision", 1264219396, "64a7ef761bfccbadbaa3da77366aac4185a6c58fa5de5f589b42a65bcc21f161"),
        ("yzd-v/DWPose", "dw-ll_ucoco_384.onnx", "pose", 134399116, "724f4ff2439ed61afb86fb8a1951ec39c6220682803b4a8bd4f598cd913b1843"),
        # Face swap after Wan. InsightFace models: non-commercial licence.
        ("ezioruan/inswapper_128.onnx", "inswapper_128.onnx", "faceswap", 554253681, "e4a3f08c753cb72d04e10aa0f7dbe3deebbf39567d4ead6dce08e98aa49e16af"),
        ("deepghs/insightface", "buffalo_l/w600k_r50.onnx", "faceswap", 174383860, "4c06341c33c2ca1f86781dab0e829f88ad5b64be9fba56e56bc9ebdefc619e43"),
        # Face enhancer after the swap (GFPGAN 1.4, Apache-2.0).
        ("facefusion/models-3.0.0", "gfpgan_1.4.onnx", "faceswap", 340299087, "accc4757b26bdb89b32b4d3500d4f79c9dff97c1dd7c7104bf9dcb95e3311385"),
        # Face parsing keeps hands, hair and balls in front of the face (MIT).
        ("facefusion/models-3.0.0", "bisenet_resnet_34.onnx", "faceswap", 93632546, "4a0b8c958a3c938913bd06a8365dbb3c8761afba6ecbf0d14b3b1f77eb230c96"),
        # XSeg occluder (DeepFaceLab, GPL-3.0): objects in front of or inside the face.
        ("facefusion/models-3.0.0", "dfl_xseg.onnx", "faceswap", 70343569, "af105ae257170fdbc6a03460327b88d5c0b9a659aa4384fb8686ceead7294ad8"),
    )


if os.environ.get("CHARACTER_RENDERER") == "wan":
    MODELS += wan_models(os.environ.get("WAN_PROFILE", "fast"))

REQUIRED_NODES = (
    "CharacterReplaceComposite",
    "VHS_LoadVideo", "H3AddFitCheck", "SAM3_VideoTrack", "H3TrackCrops", "H3TrackRoles",
    "H3MontagePeople", "H3MontageTracks", "H3MontagePlan", "H3MontagePass",
    "VHS_LoadVideoPath", "SAM3_Detect", "CharacterReplacePickedTrack", "CharacterReplaceSliceTracks",
)
# Our own node: tracks the people a user picked with SAM 3.1 (comfy_nodes/ in this repository).
PICK_NODE = Path(__file__).resolve().parent.parent / "comfy_nodes" / "character_replace_pick"

# Shows HTTP status, content type and body when an API reply is not JSON.
READ_JSON = (
    "\nasync function readJson(r: Response) {\n"
    "  const t = await r.text();\n"
    "  try { return JSON.parse(t); } catch {\n"
    "    throw new Error(`HTTP ${r.status} ${r.url} content-type=${r.headers.get(\"content-type\")} body=${t.slice(0, 500) || \"(empty)\"}`);\n"
    "  }\n"
    "}\n"
)


def log(message):
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def run(command, cwd=None, env=None, check=True):
    log("$ " + (command if isinstance(command, str) else " ".join(command)))
    return subprocess.run(command, cwd=cwd, env=env, shell=isinstance(command, str),
                          stdin=subprocess.DEVNULL, check=check)


def http_get(url, headers=None, timeout=5):
    request = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.read()


def wait_for(url, label, headers=None, seconds=240, *, process=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"{label} exited before it was ready (exit {process.returncode}).")
        try:
            status, _ = http_get(url, headers)
            if status == 200:
                log(f"{label} ready")
                return
        except Exception:
            pass
        time.sleep(3)
    raise RuntimeError(f"{label} not ready at {url}")


def kill_matching(pattern):
    subprocess.run(["pkill", "-f", pattern], check=False)


def install_system_tools():
    major = 0
    if shutil.which("node"):
        major = int(re.sub(r"\D.*", "", subprocess.check_output(["node", "-v"], text=True).strip().lstrip("v")) or 0)
    if major < 20:
        run("curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && apt-get install -y nodejs")
    if not shutil.which("ffmpeg"):
        run("apt-get update && apt-get install -y ffmpeg")


def install_nodes():
    if not (COMFY / "main.py").is_file():
        raise RuntimeError(f"ComfyUI was not found at {COMFY}.")
    for name, url in NODES.items():
        target = COMFY / "custom_nodes" / name
        if not target.exists():
            run(["git", "clone", "--depth", "1", url, str(target)])
        if revision := NODE_REVISIONS.get(name):
            run(["git", "fetch", "-q", "--depth", "1", "origin", revision], cwd=target)
            run(["git", "checkout", "-q", "-f", revision], cwd=target)
        requirements = target / "requirements.txt"
        marker = target / ".bootstrap_requirements"
        if requirements.exists() and not marker.exists():
            run([sys.executable, "-m", "pip", "install", "-q", "-r", str(requirements)])
            marker.write_text("ok")
    install_pick_node()
    if os.environ.get("CHARACTER_RENDERER") == "wan":
        patch_wan_mask_timing()
    patch_memory_spikes()
    patch_prompts()


def patch_wan_mask_timing(comfy=None):
    """Match Wan get_i2v_mask in the pinned ComfyUI WanAnimateToVideo node."""
    path = Path(comfy or COMFY) / "comfy_extras/nodes_wan.py"
    source = path.read_text(encoding="utf-8")
    original = """                if character_mask.shape[2] > ref_images_num:
                    mask_refmotion[:, :, ref_images_num:character_mask.shape[2]] = character_mask[:, :, ref_images_num:]"""
    replacement = """                # Wan encodes frame zero alone, then groups subsequent frames by four.
                if character_mask.shape[2] > ref_images_num:
                    if ref_images_num == 0:
                        mask_refmotion[:, :, :3] = character_mask[:, :, :1]
                    mask_refmotion[:, :, ref_images_num + 3:character_mask.shape[2] + 3] = character_mask[:, :, ref_images_num:]"""
    if replacement in source:
        return
    if source.count(original) != 1:
        raise RuntimeError("WanAnimateToVideo changed upstream. Check the Wan mask timing patch.")
    path.write_text(source.replace(original, replacement), encoding="utf-8")
    log("aligned Wan character masks with the VAE temporal grid")


def install_pick_node(comfy=None):
    """Copy our picked-person tracking node into ComfyUI, replacing any earlier copy."""
    if not (PICK_NODE / "__init__.py").is_file():
        raise RuntimeError(f"The picked-person tracking node was not found at {PICK_NODE}.")
    target = Path(comfy or COMFY) / "custom_nodes" / PICK_NODE.name
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(PICK_NODE, target, ignore=shutil.ignore_patterns("__pycache__"))
    log(f"installed {PICK_NODE.name}")


def patch_memory_spikes(comfy=None):
    """Apply MEMORY_PATCHES; fail the build if upstream code no longer matches, rather than ship unpatched."""
    comfy = Path(comfy or COMFY)
    shutil.copyfile(SPILL_MODULE, comfy / SPILL_MODULE.name)
    for relative, original, replacement in MEMORY_PATCHES:
        path = comfy / relative
        source = path.read_text(encoding="utf-8")
        if replacement in source:
            continue
        found = [text for text in (original, *EARLIER_PATCHES.get(relative, ())) if source.count(text) == 1]
        if not found:
            raise RuntimeError(f"{relative} changed upstream; the memory patch needs updating")
        path.write_text(source.replace(found[0], replacement), encoding="utf-8")
        log(f"patched {relative} for long-video memory use")


def patch_prompts(comfy=None):
    """Apply PROMPT_PATCHES; fail the build if upstream code no longer matches, rather than ship unpatched."""
    comfy = Path(comfy or COMFY)
    for relative, original, replacement in PROMPT_PATCHES:
        path = comfy / relative
        source = path.read_text(encoding="utf-8")
        if replacement in source:
            continue
        if source.count(original) != 1:
            raise RuntimeError(f"{relative} changed upstream; the prompt patch needs updating")
        path.write_text(source.replace(original, replacement), encoding="utf-8")
        log(f"patched {relative} for pictures that are not a real person")


def patch_openjutsu_margins(app=None):
    """Add the smaller mask margin to the pinned OpenJutsu checkout."""
    patch_openjutsu(app, OPENJUTSU_MARGIN_PATCHES, "mask margin")


def patch_openjutsu_look(app=None):
    """Let a render carry the user's own words for the new character."""
    patch_openjutsu(app, OPENJUTSU_LOOK_PATCHES, "character look")


def patch_openjutsu(app, patches, name):
    app = Path(app or APP)
    for relative, original, replacement in patches:
        path = app / relative
        source = path.read_text(encoding="utf-8")
        if replacement in source:
            continue
        if source.count(original) != 1:
            raise RuntimeError(f"{relative} changed upstream; the {name} patch needs updating")
        path.write_text(source.replace(original, replacement), encoding="utf-8")
        log(f"applied the {name} patch to {relative}")


def patch_picture_descriptions(workflows):
    """Describe only what each picture shows; fail the build if the upstream wording changed."""
    for mode, pictures in DESCRIBED_PICTURES.items():
        path = Path(workflows) / f"{mode}.api.json"
        source = path.read_text(encoding="utf-8")
        if source.count(DESCRIBE_VISIBLE) == pictures:
            continue
        if source.count(DESCRIBE_PICTURE) != pictures:
            raise RuntimeError(f"{path.name} changed upstream; the picture description patch needs updating")
        path.write_text(source.replace(DESCRIBE_PICTURE, DESCRIBE_VISIBLE), encoding="utf-8")
        log(f"patched {path.name} to describe only what the picture shows")


def patch_swap_workflows(workflows):
    """Restore the source outside H3's edit masks before overlap trimming."""
    for mode in ("simple", "advanced", "montage"):
        path = workflows / f"{mode}.api.json"
        graph = json.loads(path.read_text(encoding="utf-8"))
        trims = [node["inputs"] for node in graph.values() if node["class_type"] == "MiniMaxH3LoopTrim"]
        edits = [node["inputs"] for node in graph.values() if node["class_type"] == "MiniMaxH3FantasticVideoEditLatent"]
        if len(trims) != 1 or len(edits) != (2 if mode == "montage" else 1):
            raise RuntimeError(f"Unexpected {mode} swap workflow layout")
        trim = trims[0]
        if graph[trim["images"][0]]["class_type"] == "CharacterReplaceComposite":
            continue
        source = next(edit for edit in edits if graph[edit["images"][0]]["class_type"] == "H3SourceSlice")
        inputs = {"source": source["images"], "render": trim["images"], "mask": source["mask"]}
        node_id = max(map(int, graph)) + 1
        if mode == "montage":
            # Follow the decoder's lazy switch. An unused second pass can have an empty mask.
            decoder = graph[trim["images"][0]]
            switch = graph[decoder["inputs"]["samples"][0]]
            if switch["class_type"] != "ComfySwitchNode":
                raise RuntimeError("Unexpected montage pass selection")
            second = next(edit for edit in edits if edit is not source)
            graph[str(node_id)] = {"class_type": "ComfySwitchNode", "inputs": {
                "switch": switch["inputs"]["switch"], "on_true": second["mask"], "on_false": source["mask"],
            }}
            inputs["second_mask"] = [str(node_id), 0]
            node_id += 1
        graph[str(node_id)] = {"class_type": "CharacterReplaceComposite", "inputs": inputs}
        trim["images"] = [str(node_id), 0]
        path.write_text(json.dumps(graph, indent=2) + "\n", encoding="utf-8")


def build_app():
    if not (APP / "package.json").exists():
        run(["git", "clone", "https://github.com/D3voz/openjutsu.git", str(APP)])
    run(["git", "checkout", "-q", "-f", OPENJUTSU_REV], cwd=APP)
    patch_openjutsu_margins(APP)
    patch_openjutsu_look(APP)
    patch_picture_descriptions(APP / "workflows")
    patch_swap_workflows(APP / "workflows")

    http_ts = APP / "lib" / "http.ts"
    source = http_ts.read_text(encoding="utf-8")
    original = 'const expectedOrigin = new URL(`${scheme}//${request.headers.get("Host") ?? url.host}`).origin;'
    replacement = (
        'const host = (process.env.OPENJUTSU_TRUST_FORWARDED_HOST === "1" ? request.headers.get("X-Forwarded-Host") : null)\n'
        '    ?? request.headers.get("Host") ?? url.host;\n'
        '  const publicOrigin = process.env.OPENJUTSU_PUBLIC_ORIGIN;\n'
        '  const expectedOrigin = publicOrigin ? new URL(publicOrigin).origin : new URL(`${scheme}//${host}`).origin;'
    )
    if original in source:
        http_ts.write_text(source.replace(original, replacement), encoding="utf-8")
    elif "OPENJUTSU_PUBLIC_ORIGIN" not in source:
        raise RuntimeError("lib/http.ts changed upstream; patch needs updating")

    jobs_route = APP / "app" / "api" / "jobs" / "route.ts"
    source = jobs_route.read_text(encoding="utf-8")
    original = 'role: String(form.get("role") ?? "").slice(0, 200)'
    replacement = 'role: String(form.get("role") ?? "").slice(0, 1000)'
    if source.count(original) == 1:
        jobs_route.write_text(source.replace(original, replacement), encoding="utf-8")
    elif 'role: String(form.get("role") ?? "").slice(0, 400)' in source:
        jobs_route.write_text(source.replace(
            'role: String(form.get("role") ?? "").slice(0, 400)', replacement
        ), encoding="utf-8")
    elif source.count(replacement) != 1:
        raise RuntimeError("OpenJutsu Simple role parser changed upstream; patch needs updating")

    ui = APP / "components" / "openjutsu.tsx"
    text = ui.read_text(encoding="utf-8")
    if "async function readJson" not in text:
        text = text.replace("await response.json()", "await readJson(response)")
        text = text.replace("await checked.json()", "await readJson(checked)")
        ui.write_text(text + READ_JSON, encoding="utf-8")

    env = dict(os.environ, NEXT_TELEMETRY_DISABLED="1", CI="1")
    if not (APP / "node_modules").exists():
        run(["npm", "ci"], cwd=APP, env=env)
    run(["npm", "run", "build"], cwd=APP, env=env)

    if not (APP / ".venv-proxy" / "bin" / "comfy-api-proxy").exists():
        run([sys.executable, "-m", "venv", ".venv-proxy"], cwd=APP)
        proxy_env = dict(os.environ)
        proxy_env.pop("PIP_CONSTRAINT", None)
        run([".venv-proxy/bin/pip", "install", "-q", "comfy-api-proxy==0.1.6"], cwd=APP, env=proxy_env)
    run([".venv-proxy/bin/python", "patch_proxy.py"], cwd=APP)


def model_path(spec):
    _, filename, folder, _, _ = spec
    return MODEL_DIR / folder / Path(filename).name


def model_present(spec):
    path = model_path(spec)
    return path.is_file() and path.stat().st_size == spec[3]


def fetch_model(spec):
    repository, filename, _, size, digest = spec
    destination = model_path(spec)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if model_present(spec):
        log(f"model present {destination.name}")
        return
    url = f"https://huggingface.co/{repository}/resolve/main/{filename}?download=true"
    partial = destination.with_suffix(destination.suffix + ".part")
    for attempt in range(1, 4):
        hasher = hashlib.sha256()
        total = 0
        try:
            log(f"downloading {destination.name} (attempt {attempt})")
            with urllib.request.urlopen(url, timeout=120) as response, partial.open("wb") as out:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
                    hasher.update(chunk)
                    total += len(chunk)
            if total == size and hasher.hexdigest() == digest:
                partial.replace(destination)
                log(f"model verified {destination.name}")
                return
            log(f"integrity mismatch {destination.name}: size {total}")
        except Exception as error:
            log(f"download error {destination.name}: {error}")
        partial.unlink(missing_ok=True)
    raise RuntimeError(f"could not fetch {destination.name}")


def filesystem_type(path):
    """The type of the filesystem holding path, from /proc/mounts; None off Linux."""
    try:
        mounts = Path("/proc/mounts").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    path, best = Path(path).resolve().as_posix(), ("", None)
    for line in mounts:
        fields = line.split()
        if len(fields) > 2:
            mount = fields[1].replace("\\040", " ")
            if (path == mount or path.startswith(mount.rstrip("/") + "/")) and len(mount) > len(best[0]):
                best = (mount, fields[2])
    return best[1]


def forget_cached(file, offset=0, length=0):
    """Ask the kernel to drop a file's pages from the page cache, which the container's memory limit counts."""
    if hasattr(os, "posix_fadvise"):
        os.posix_fadvise(file.fileno(), offset, length, os.POSIX_FADV_DONTNEED)


# The volume serves one read stream at about 80 MB/s; many streams at once read it much faster.
STAGE_STREAMS = int(os.environ.get("MODEL_STAGE_STREAMS", "16"))
STAGE_CHUNK = 256 << 20
STAGE_BUFFER = 8 << 20


def copy_range(origin, partial, offset, length):
    """Copy one byte range of origin into the same range of partial, then drop both from the page cache."""
    with open(origin, "rb") as source, open(partial, "r+b") as target:
        source.seek(offset)
        target.seek(offset)
        buffer = bytearray(min(STAGE_BUFFER, length))
        remaining = length
        while remaining:
            view = memoryview(buffer)[:min(len(buffer), remaining)]
            read = source.readinto(view)
            if not read:
                raise RuntimeError(f"{origin} ended early at byte {offset + length - remaining}")
            target.write(view[:read])
            remaining -= read
        target.flush()
        forget_cached(source, offset, length)
        forget_cached(target, offset, length)


# A read from the network volume sometimes fails while many streams run at once ("Cannot allocate memory",
# seen on a busy host): the chunk is copied again after a pause instead of failing the worker.
STAGE_ATTEMPTS = 4


def copy_range_with_retry(origin, partial, offset, length, sleep=None):
    sleep = sleep or time.sleep
    for attempt in range(1, STAGE_ATTEMPTS + 1):
        try:
            return copy_range(origin, partial, offset, length)
        except OSError as exc:
            if attempt == STAGE_ATTEMPTS:
                raise
            log(f"copying {Path(origin).name} at {offset / 1e9:.2f} GB failed ({exc}); retry {attempt} of {STAGE_ATTEMPTS - 1}")
            sleep(2 ** attempt)


def stage_models(source):
    """Copy the model files the worker uses, and nothing else, from the model volume to MODEL_DIR.

    Each file is split into chunks that STAGE_STREAMS threads copy at once. Copying leaves every byte in
    the page cache twice (read and written). The limit counts that cache, so each chunk is dropped from it
    once copied: ComfyUI reads the weights back when it loads them.
    """
    kind = filesystem_type(MODEL_DIR.parent)
    if kind == "tmpfs":
        raise RuntimeError(f"{MODEL_DIR} is in memory (tmpfs); point COMFY_MODELS_DIR at the container disk.")
    log(f"staging models from {source} to {MODEL_DIR} ({kind or 'unknown'} filesystem, {STAGE_STREAMS} streams)")

    files = []
    for spec in MODELS:
        destination = model_path(spec)
        if model_present(spec):
            continue
        origin = Path(source) / spec[2] / destination.name
        if not origin.is_file() or origin.stat().st_size != spec[3]:
            continue  # reported as missing by the caller
        destination.parent.mkdir(parents=True, exist_ok=True)
        partial = destination.with_suffix(destination.suffix + ".part")
        with partial.open("wb") as file:
            file.truncate(spec[3])
        files.append((spec, origin, partial, destination))
    if not files:
        return

    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=STAGE_STREAMS) as pool:
        chunks = [
            [pool.submit(copy_range_with_retry, origin, partial, offset, min(STAGE_CHUNK, spec[3] - offset))
             for offset in range(0, spec[3], STAGE_CHUNK)]
            for spec, origin, partial, _ in files
        ]
        try:
            for (spec, _, partial, destination), futures in zip(files, chunks):
                for future in futures:
                    future.result()
                partial.replace(destination)
                log(f"staged {destination.name} ({spec[3] / 1e9:.1f} GB, {time.monotonic() - started:.0f}s in)")
        except BaseException:
            pool.shutdown(cancel_futures=True)
            raise

    total, seconds = sum(spec[3] for spec, *_ in files), max(time.monotonic() - started, 1e-6)
    log(f"staged {total / 1e9:.1f} GB in {seconds:.0f}s ({total / seconds / 1e6:.0f} MB/s)")


def prepare_spill_dir():
    """Set up the folder where ComfyUI keeps a long video's big tensors (character_replace_spill.py), or None.

    CHARACTER_REPLACE_SPILL_DIR="" turns it off. It must be on the container disk: in memory (tmpfs) it saves nothing.
    """
    configured = os.environ.get("CHARACTER_REPLACE_SPILL_DIR", "/opt/character-replace-spill")
    if not configured:
        log("video frames stay in memory (CHARACTER_REPLACE_SPILL_DIR is empty)")
        return None
    folder = Path(configured)
    folder.mkdir(parents=True, exist_ok=True)
    if filesystem_type(folder) == "tmpfs":
        log(f"video frames stay in memory: {folder} is itself in memory (tmpfs)")
        return None
    # Spill files are unlinked as soon as they are made; anything left is from an older build.
    for leftover in folder.glob("spill-*"):
        leftover.unlink(missing_ok=True)
    log(f"long videos are kept on disk in {folder} ({shutil.disk_usage(folder).free / 1e9:.0f} GB free)")
    return folder


def download_models():
    with ThreadPoolExecutor(max_workers=4) as pool:
        for future in [pool.submit(fetch_model, spec) for spec in MODELS]:
            future.result()


def stop_process(process):
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    except ProcessLookupError:
        process.wait()


def start(command, *, cwd=None, env=None, log_path=None, cleanup=None):
    with ExitStack() as streams:
        stdout = streams.enter_context(open(log_path, "w")) if log_path else None
        process = subprocess.Popen(
            command, cwd=cwd, env=env, stdout=stdout, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
    if cleanup is not None:
        cleanup.callback(stop_process, process)
    return process


def start_services(password, public_origin=None, *, model_config=None, cleanup=None):
    comfy_args = [sys.executable, "main.py", "--listen", "127.0.0.1", "--port", str(COMFY_PORT)]
    if cleanup is None:
        for pattern in ("main.py --enable-manager", "comfy-api-proxy", "next-server", "next start", "filebrowser"):
            kill_matching(pattern)
        time.sleep(3)
        comfy_args.insert(2, "--enable-manager")
    if model_config is not None:
        comfy_args.extend(["--extra-model-paths-config", str(model_config)])
    comfy = start(
        comfy_args, cwd=COMFY, cleanup=cleanup,
        log_path=None if cleanup is not None else "/tmp/comfyui.log",
    )
    wait_for(f"http://127.0.0.1:{COMFY_PORT}/system_stats", "ComfyUI", process=comfy)

    _, body = http_get(f"http://127.0.0.1:{COMFY_PORT}/object_info", timeout=60)
    info = json.loads(body)
    missing = [name for name in REQUIRED_NODES if name not in info]
    if os.environ.get("CHARACTER_RENDERER") == "wan":
        missing.extend(name for name in ("WanAnimateToVideo", "TrimVideoLatent", "CharacterPoseInputs",
                                         "CharacterPoseOutput") if name not in info)
    if missing:
        raise RuntimeError(f"ComfyUI is missing nodes: {missing}. Check the startup logs.")

    proxy = start(
        [str(APP / ".venv-proxy/bin/comfy-api-proxy"), "run", "--comfyui",
         f"http://127.0.0.1:{COMFY_PORT}", "--max-upload-mb", "500"],
        cwd=APP, cleanup=cleanup, log_path=None if cleanup is not None else "/tmp/proxy.log",
    )
    wait_for(f"http://127.0.0.1:{PROXY_PORT}/api/v2/health", "comfy-api-proxy", process=proxy)

    env = dict(
        os.environ,
        COMFY_BASE_URL=f"http://127.0.0.1:{PROXY_PORT}",
        COMFY_ROUTER_BASE_URL=f"http://127.0.0.1:{PROXY_PORT}",
        COMFYUI_URL=f"http://127.0.0.1:{COMFY_PORT}",
        OPENJUTSU_PASSWORD=password,
        NEXT_TELEMETRY_DISABLED="1",
    )
    if public_origin is not None:
        env.update(OPENJUTSU_PUBLIC_ORIGIN=public_origin, OPENJUTSU_TRUST_FORWARDED_HOST="1")
    else:
        env.pop("OPENJUTSU_PUBLIC_ORIGIN", None)
        env.pop("OPENJUTSU_TRUST_FORWARDED_HOST", None)
    host = "127.0.0.1" if cleanup is not None else "0.0.0.0"
    openjutsu = start(
        [str(APP / "node_modules/.bin/next"), "start", "--hostname", host, "--port", str(WEB_PORT)],
        cwd=APP, env=env, cleanup=cleanup, log_path=None if cleanup is not None else "/tmp/openjutsu.log",
    )
    auth = {"Authorization": "Basic " + base64.b64encode(f"openjutsu:{password}".encode()).decode()}
    wait_for(f"http://127.0.0.1:{WEB_PORT}/api/models", "OpenJutsu", headers=auth, process=openjutsu)
    return {"ComfyUI": comfy, "comfy-api-proxy": proxy, "OpenJutsu": openjutsu}


def terminate(_signal, _frame):
    raise SystemExit(0)


def run_serverless():
    password = os.environ.get("OPENJUTSU_PASSWORD")
    if not password:
        raise RuntimeError("Set OPENJUTSU_PASSWORD in the Serverless endpoint.")
    volume = os.environ.get("MODEL_VOLUME_DIR")
    if volume:
        stage_models(volume)
    missing = [str(model_path(spec)) for spec in MODELS if not model_present(spec)]
    if missing:
        raise RuntimeError("Model files are missing or incomplete. Populate the model volume: "
                           + ", ".join(missing))
    spill = prepare_spill_dir()
    if spill is None:
        os.environ.pop("CHARACTER_REPLACE_SPILL_DIR", None)
    else:
        os.environ["CHARACTER_REPLACE_SPILL_DIR"] = str(spill)

    signal.signal(signal.SIGTERM, terminate)
    with ExitStack() as cleanup:
        folder = Path(cleanup.enter_context(TemporaryDirectory(prefix="character-replace-config-")))
        model_config = folder / "models.yaml"
        # JSON is valid YAML and handles spaces and escaping in paths.
        paths = {folder_name: str(MODEL_DIR.resolve() / folder_name) for _, _, folder_name, _, _ in MODELS}
        model_config.write_text(json.dumps({"character_replace": paths}), encoding="utf-8")
        services = start_services(password, model_config=model_config, cleanup=cleanup)
        # The handler also talks to ComfyUI itself, to track picked people with SAM 3.1.
        env = dict(os.environ, OPENJUTSU_API_ORIGIN=f"http://127.0.0.1:{WEB_PORT}", COMFYUI_URL=f"http://127.0.0.1:{COMFY_PORT}")
        env.pop("OPENJUTSU_PUBLIC_ORIGIN", None)
        handler = start(
            [os.environ.get("RUNPOD_HANDLER_PYTHON", sys.executable), "-u", "-m", "worker.runpod_worker_handler"],
            env=env, cleanup=cleanup,
        )
        while True:
            for name, process in services.items():
                if process.poll() is not None:
                    raise RuntimeError(f"{name} stopped unexpectedly (exit {process.returncode}).")
            try:
                return handler.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install-only", action="store_true")
    mode.add_argument("--download-models-only", action="store_true")
    mode.add_argument("--serverless", action="store_true")
    parser.add_argument("--skip-models", action="store_true")
    parser.add_argument("public_origin", nargs="?")
    parser.add_argument("password", nargs="?")
    args = parser.parse_args(argv)

    if args.serverless:
        return run_serverless()
    if args.download_models_only:
        download_models()
        return 0
    if not args.install_only and (not args.public_origin or not args.password):
        parser.error("Pod startup requires a public origin and an OpenJutsu password.")

    install_system_tools()
    install_nodes()
    build_app()
    if args.install_only:
        return 0
    if not args.skip_models:
        download_models()
    origin = args.public_origin.rstrip("/")
    start_services(args.password, origin)
    log(f"DONE. Open {origin}  (user: openjutsu)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
