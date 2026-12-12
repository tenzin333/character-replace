#!/bin/sh
set -eu

export COMFY_MODELS_DIR=/tmp/character-replace-models
mkdir -p "$COMFY_MODELS_DIR"
echo "Staging model weights on local disk"
cp -R /runpod-volume/models/. "$COMFY_MODELS_DIR"/
echo "Model staging complete"

exec /opt/comfy-venv/bin/python -u /app/scripts/runpod_bootstrap.py "$@"