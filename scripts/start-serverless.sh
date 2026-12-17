#!/bin/sh
set -eu

# The bootstrap copies only the model files the worker uses from the network volume to local disk.
export COMFY_MODELS_DIR="${COMFY_MODELS_DIR:-/opt/character-replace-models}"
export MODEL_VOLUME_DIR="${MODEL_VOLUME_DIR:-/runpod-volume/models}"
mkdir -p "$COMFY_MODELS_DIR"

exec /opt/comfy-venv/bin/python -u /app/scripts/runpod_bootstrap.py "$@"