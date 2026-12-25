FROM runpod/comfyui:2.5.0-comfyuiv0.45.0-cuda13.2

WORKDIR /app
ENV COMFYUI_DIR=/opt/comfyui-baked \
    CHARACTER_RENDERER=wan \
    OPENJUTSU_DIR=/opt/openjutsu \
    COMFY_MODELS_DIR=/opt/character-replace-models \
    RUNPOD_HANDLER_PYTHON=/opt/handler-venv/bin/python

RUN python3.12 -m venv --system-site-packages /opt/comfy-venv \
    && python3.12 -m venv /opt/handler-venv \
    && command -v ffprobe

COPY scripts/runpod_bootstrap.py scripts/character_replace_spill.py ./scripts/
COPY comfy_nodes/ ./comfy_nodes/
RUN test -f "$COMFYUI_DIR/main.py" \
    && PIP_CONSTRAINT=/opt/comfyui-runtime-constraints.txt \
       /opt/comfy-venv/bin/python ./scripts/runpod_bootstrap.py --install-only
# Face swap and enhancer after Wan run on the GPU through ONNX Runtime (CUDA 13 build).
RUN PIP_CONSTRAINT=/opt/comfyui-runtime-constraints.txt \
       /opt/comfy-venv/bin/python -m pip install --no-cache-dir onnxruntime-gpu==1.32.0 onnx==1.18.0

COPY requirements.txt .
RUN /opt/handler-venv/bin/python -m pip install --no-cache-dir -r requirements.txt

COPY scripts/start-serverless.sh ./scripts/start-serverless.sh
COPY worker/ ./worker/
# Strip Windows line endings: a checkout on Windows can add them, and sh then fails to start.
RUN sed -i 's/\r$//' ./scripts/start-serverless.sh \
    && chmod +x ./scripts/start-serverless.sh

ENTRYPOINT ["/bin/bash", "/app/scripts/start-serverless.sh"]
CMD ["--serverless"]
