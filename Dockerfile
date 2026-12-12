FROM runpod/comfyui:2.5.0-comfyuiv0.45.0-cuda13.2

WORKDIR /app
ENV COMFYUI_DIR=/opt/comfyui-baked \
    OPENJUTSU_DIR=/opt/openjutsu \
    COMFY_MODELS_DIR=/tmp/character-replace-models \
    RUNPOD_HANDLER_PYTHON=/opt/handler-venv/bin/python

RUN python3.12 -m venv --system-site-packages /opt/comfy-venv \
    && python3.12 -m venv /opt/handler-venv \
    && command -v ffprobe

COPY scripts/runpod_bootstrap.py ./scripts/runpod_bootstrap.py
RUN test -f "$COMFYUI_DIR/main.py" \
    && PIP_CONSTRAINT=/opt/comfyui-runtime-constraints.txt \
       /opt/comfy-venv/bin/python ./scripts/runpod_bootstrap.py --install-only

COPY requirements.txt .
RUN /opt/handler-venv/bin/python -m pip install --no-cache-dir -r requirements.txt

COPY scripts/start-serverless.sh ./scripts/start-serverless.sh
COPY worker/ ./worker/
RUN chmod +x ./scripts/start-serverless.sh

ENTRYPOINT ["/app/scripts/start-serverless.sh"]
CMD ["--serverless"]
