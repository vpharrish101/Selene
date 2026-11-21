FROM python:3.12-slim

WORKDIR /app
ARG PIP_TIMEOUT=120
ARG PIP_RETRIES=8

RUN --mount=type=cache,id=selene-backend-pip,target=/root/.cache/pip,sharing=locked \
    --mount=type=secret,id=build_ca \
    if [ -r /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.8.0+cpu"

COPY requirements.txt .
RUN --mount=type=cache,id=selene-backend-pip,target=/root/.cache/pip,sharing=locked \
    --mount=type=secret,id=build_ca \
    if [ -r /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi \
    && pip install -r requirements.txt
COPY backend/ backend/

EXPOSE 8000
CMD ["python", "-m", "uvicorn", "backend.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
