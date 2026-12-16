# Imagen de Kapataz: api y worker (ADR-013, ADR-014).
#
# - Imágenes base fijadas por digest (ADR-022). Para actualizarlas:
#   docker buildx imagetools inspect <imagen>:<etiqueta>
#   y se cambia el digest aquí en un PR.
# - Sin root: el proceso corre como el usuario 10001 y el código es de root,
#   así que la app no puede modificarlo.
# - Se construye siempre desde la raíz del repositorio:
#   docker build --build-arg GIT_COMMIT=$(git rev-parse HEAD) -t kapataz:<commit> .
# - Lleva un solo modelo de embeddings (ADR-007), el que elige
#   EMBEDDINGS_MODEL_KEY entre los del fichero de fijado (tabla en el bloque
#   «modelos de embeddings», más abajo). Para otro candidato:
#   docker build --build-arg EMBEDDINGS_MODEL_KEY=<clave> -t kapataz:<etiqueta> .

# Modelo de embeddings de la imagen: jina-embeddings-v2-base-es (768
# dimensiones), elegido en la fase 3 del Bloque 5 midiendo los tres candidatos
# (docs/04-evaluacion-ia.md §4.3; Borja, 02/12/2026). Es el de producción:
# deploy.sh no pasa otro. Cambiarlo se hace en un PR y obliga a reindexar
# (docs/operacion/despliegue.md §12.2).
ARG EMBEDDINGS_MODEL_KEY=jina-embeddings-v2-base-es

# ---------------------------------------------------------------- frontend
FROM node:24-trixie-slim@sha256:af02d57b57719b9657a45199a79264a9437940cd55b3c7b3fc99615654f124a0 AS frontend

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --no-audit --no-fund
COPY frontend/ ./
# vite.config.ts deja el build en ../backend/src/kapataz/static.
RUN npm run build

# ---------------------------------------------------------------- uv
FROM ghcr.io/astral-sh/uv:0.11.21@sha256:ff07b86af50d4d9391d9daf4ff89ce427bc544f9aae87057e69a1cc0aa369946 AS uv

# ---------------------------------------------------------------- backend
FROM python:3.12-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS backend

COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app
# Primero solo las dependencias, para aprovechar la caché de capas.
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project
# Después el proyecto. Queda instalado en modo editable apuntando a /app/src,
# que se copia tal cual a la imagen final.
COPY backend/ ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev

# ---------------------------------------------------------------- base de la final
# Sistema, Tesseract y usuario, sin la app ni el modelo. Encima van las capas
# del modelo de embeddings y, al final, las de la app: así el modelo, que
# ocupa cientos de MB y apenas cambia, se comparte entre versiones de la
# imagen y no se repite en cada despliegue.
FROM python:3.12-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS runtime-base

# Tesseract y su modelo de español para el OCR de los PDF escaneados, en
# nuestro servidor (ADR-010, RN-11). Cadena de suministro de los modelos
# locales (LLM03, ADR-022):
# - Versiones exactas de Debian trixie. tesseract-ocr exige libtesseract5 de
#   la misma versión, y tesseract-ocr-eng y -osd son dependencias suyas que
#   salen del mismo paquete fuente que -spa (tesseract-lang).
# - Huella SHA-256 de spa.traineddata, el único modelo que se carga (-l spa,
#   --psm 3, sin OSD). Si no coincide, el build falla.
# - tests/security/test_llm03_huella_modelos_locales.py lee la huella de aquí
#   y la comprueba en el CI (ubuntu-latest instala el mismo 1:4.1.0-2).
# Para actualizar: apt-cache policy y sha256sum dentro de la imagen base, y
# se cambian los tres valores en un PR.
ARG TESSERACT_VERSION=5.5.0-1+b1
ARG TESSERACT_LANG_VERSION=1:4.1.0-2
ARG TESSERACT_SPA_SHA256=6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464

# Parches de seguridad de Debian publicados después del digest fijado (Trivy
# falla con CVE altos o críticos que ya tienen arreglo). pip sobra: la app
# corre desde /app/.venv, instalado por uv.
# El CI reutiliza esta capa de su caché mientras la orden no cambie, y con
# ella los paquetes de entonces. Cuando Trivy marque un CVE ya arreglado en
# Debian, se cambia esta fecha y la capa se rehace (y las que van detrás). No
# se invalida en cada ejecución: obligaría a descargar los modelos cada vez.
# 04/12/2026: OpenSSL 3.5.10-1~deb13u1 (CVE-2026-107494 y CVE-2026-124709).
# 09/12/2026: glibc 2.41-12+deb13u6 (CVE-2026-136270).
# 16/12/2026: shadow 1:4.17.5-0+deb13u1 (CVE-2026-150246).
ARG DEBIAN_SECURITY_REFRESH=2026-12-16
RUN echo "parches de Debian a ${DEBIAN_SECURITY_REFRESH}" \
    && apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && apt-get install --yes --no-install-recommends \
       "tesseract-ocr=${TESSERACT_VERSION}" \
       "libtesseract5=${TESSERACT_VERSION}" \
       "tesseract-ocr-spa=${TESSERACT_LANG_VERSION}" \
       "tesseract-ocr-eng=${TESSERACT_LANG_VERSION}" \
       "tesseract-ocr-osd=${TESSERACT_LANG_VERSION}" \
    && echo "${TESSERACT_SPA_SHA256}  /usr/share/tesseract-ocr/5/tessdata/spa.traineddata" \
       | sha256sum --check --strict - \
    && tesseract --list-langs | grep -qx spa \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall --yes --quiet pip

RUN groupadd --system --gid 10001 kapataz \
    && useradd --system --uid 10001 --gid kapataz --home-dir /nonexistent \
       --no-create-home --shell /usr/sbin/nologin kapataz \
    && mkdir -p /data/uploads \
    && chown kapataz:kapataz /data/uploads \
    && chmod 0750 /data/uploads

# Embeddings sin red (ADR-007, LLM03): el modelo va en la imagen, de root y de
# solo lectura, y nada se descarga al arrancar. LocalEmbeddings comprueba su
# huella antes de cargarlo. onnxruntime (1.32) trae telemetría 1DS hacia
# mobile.events.data.microsoft.com, y la api y el worker tienen salida a
# internet: ORT_DISABLE_TELEMETRY=1 no la deja arrancar (RNF-01).
# HF_HUB_DISABLE_TELEMETRY=1 hace lo mismo con huggingface_hub (S5-05).
ENV EMBEDDINGS_MODEL_DIR=/opt/kapataz/models/embeddings \
    HF_HUB_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false \
    ORT_DISABLE_TELEMETRY=1

# ---------------------------------------------------------------- modelos de embeddings
# Cada fichero se descarga de la revisión fijada con ADD --checksum: si su
# SHA-256 no es la del fijado, el build falla (LLM03, ADR-022). Quedan de
# root con permisos 0644 (directorios 0755): el usuario 10001 los lee y no
# los puede cambiar. BuildKit solo construye, y solo descarga, la etapa que
# elige EMBEDDINGS_MODEL_KEY.
# >>> modelos de embeddings (generado por deploy/embeddings_dockerfile.py
# desde backend/src/kapataz/infrastructure/embeddings/pinned_models.toml;
# no se edita a mano: python3 deploy/embeddings_dockerfile.py --write).
# EMBEDDINGS_MODEL_KEY -> modelo (dimensión, tamaño, licencia):
#   paraphrase-multilingual-minilm-l12-v2 -> sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 (384, 252 MB, Apache-2.0)
#   jina-embeddings-v2-base-es -> jinaai/jina-embeddings-v2-base-es (768, 644 MB, Apache-2.0)
#   potion-multilingual-128m -> minishlab/potion-multilingual-128M (256, 531 MB, MIT)

FROM runtime-base AS embeddings-paraphrase-multilingual-minilm-l12-v2
RUN install -d -m 0755 /opt/kapataz/models/embeddings/paraphrase-multilingual-MiniLM-L12-v2
ADD --checksum=sha256:634d0f66c29dc934c8fa72b8a4fe91dd4d420a22f1d82a241058d4316e659a99 --chmod=0644 \
    https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/resolve/faf4aa4225822f3bc6376869cb1164e8e3feedd0/model_optimized.onnx \
    /opt/kapataz/models/embeddings/paraphrase-multilingual-MiniLM-L12-v2/model_optimized.onnx
ADD --checksum=sha256:fa685fc160bbdbab64058d4fc91b60e62d207e8dc60b9af5c002c5ab946ded00 --chmod=0644 \
    https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/resolve/faf4aa4225822f3bc6376869cb1164e8e3feedd0/tokenizer.json \
    /opt/kapataz/models/embeddings/paraphrase-multilingual-MiniLM-L12-v2/tokenizer.json
ADD --checksum=sha256:0666eebf692422757e1dddf3c9fb1ded73ba3dc726c5828671fc89e45bf3609f --chmod=0644 \
    https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/resolve/faf4aa4225822f3bc6376869cb1164e8e3feedd0/tokenizer_config.json \
    /opt/kapataz/models/embeddings/paraphrase-multilingual-MiniLM-L12-v2/tokenizer_config.json
ADD --checksum=sha256:8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835 --chmod=0644 \
    https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/resolve/faf4aa4225822f3bc6376869cb1164e8e3feedd0/special_tokens_map.json \
    /opt/kapataz/models/embeddings/paraphrase-multilingual-MiniLM-L12-v2/special_tokens_map.json
ADD --checksum=sha256:c8ec081fdad2df991bf5abbf18418fec7a5cdaa421f60ffb060a30040b8c376f --chmod=0644 \
    https://huggingface.co/Qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/resolve/faf4aa4225822f3bc6376869cb1164e8e3feedd0/config.json \
    /opt/kapataz/models/embeddings/paraphrase-multilingual-MiniLM-L12-v2/config.json
ENV EMBEDDINGS_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
LABEL es.kodigolab.kapataz.embeddings-model="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2@faf4aa4225822f3bc6376869cb1164e8e3feedd0"

FROM runtime-base AS embeddings-jina-embeddings-v2-base-es
RUN install -d -m 0755 /opt/kapataz/models/embeddings/jina-embeddings-v2-base-es /opt/kapataz/models/embeddings/jina-embeddings-v2-base-es/onnx
ADD --checksum=sha256:91ee34079986442ab722cbbf362f4de59431185eef8b291a4f9eb13a935f2e06 --chmod=0644 \
    https://huggingface.co/jinaai/jina-embeddings-v2-base-es/resolve/8e2d780d8fd38f81ca9123ee28e4c5a968aaf21e/onnx/model.onnx \
    /opt/kapataz/models/embeddings/jina-embeddings-v2-base-es/onnx/model.onnx
ADD --checksum=sha256:5cd8fa360a99a895a4afce83d98131bb74ec2e957ed238f6cdd6107358ca25dc --chmod=0644 \
    https://huggingface.co/jinaai/jina-embeddings-v2-base-es/resolve/8e2d780d8fd38f81ca9123ee28e4c5a968aaf21e/tokenizer.json \
    /opt/kapataz/models/embeddings/jina-embeddings-v2-base-es/tokenizer.json
ADD --checksum=sha256:99c5e1cf31def1533447759dca2f1c22853d499c0c73e13d9667ae2b5ff1fa0b --chmod=0644 \
    https://huggingface.co/jinaai/jina-embeddings-v2-base-es/resolve/8e2d780d8fd38f81ca9123ee28e4c5a968aaf21e/tokenizer_config.json \
    /opt/kapataz/models/embeddings/jina-embeddings-v2-base-es/tokenizer_config.json
ADD --checksum=sha256:f23c8e6099631c233c16d9bf8dab198f610826cdd1b358f270f6d55c1863e857 --chmod=0644 \
    https://huggingface.co/jinaai/jina-embeddings-v2-base-es/resolve/8e2d780d8fd38f81ca9123ee28e4c5a968aaf21e/special_tokens_map.json \
    /opt/kapataz/models/embeddings/jina-embeddings-v2-base-es/special_tokens_map.json
ADD --checksum=sha256:1b01dc4ac97fcc8d2fa9ee5d7661a4a70394ac7b8f355f1f0871bbc0f23af009 --chmod=0644 \
    https://huggingface.co/jinaai/jina-embeddings-v2-base-es/resolve/8e2d780d8fd38f81ca9123ee28e4c5a968aaf21e/config.json \
    /opt/kapataz/models/embeddings/jina-embeddings-v2-base-es/config.json
ENV EMBEDDINGS_MODEL=jinaai/jina-embeddings-v2-base-es
LABEL es.kodigolab.kapataz.embeddings-model="jinaai/jina-embeddings-v2-base-es@8e2d780d8fd38f81ca9123ee28e4c5a968aaf21e"

FROM runtime-base AS embeddings-potion-multilingual-128m
RUN install -d -m 0755 /opt/kapataz/models/embeddings/potion-multilingual-128M
ADD --checksum=sha256:14b5eb39cb4ce5666da8ad1f3dc6be4346e9b2d601c073302fa0a31bf7943397 --chmod=0644 \
    https://huggingface.co/minishlab/potion-multilingual-128M/resolve/73908c3438cf03b6a01bcb9611d62b23d0726f08/model.safetensors \
    /opt/kapataz/models/embeddings/potion-multilingual-128M/model.safetensors
ADD --checksum=sha256:19f1909063da3cfe3bd83a782381f040dccea475f4816de11116444a73e1b6a1 --chmod=0644 \
    https://huggingface.co/minishlab/potion-multilingual-128M/resolve/73908c3438cf03b6a01bcb9611d62b23d0726f08/tokenizer.json \
    /opt/kapataz/models/embeddings/potion-multilingual-128M/tokenizer.json
ENV EMBEDDINGS_MODEL=minishlab/potion-multilingual-128M
LABEL es.kodigolab.kapataz.embeddings-model="minishlab/potion-multilingual-128M@73908c3438cf03b6a01bcb9611d62b23d0726f08"
# <<< modelos de embeddings

# ---------------------------------------------------------------- final
# Parte de la etapa del modelo elegido (una de las embeddings-* de arriba; lo
# comprueba deploy/embeddings_dockerfile.py --check), no de una imagen externa.
# hadolint ignore=DL3006
FROM embeddings-${EMBEDDINGS_MODEL_KEY} AS runtime

ARG GIT_COMMIT=unknown

WORKDIR /app
COPY --from=backend /app /app
COPY --from=frontend /build/backend/src/kapataz/static /app/src/kapataz/static

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GIT_COMMIT=${GIT_COMMIT} \
    FORWARDED_ALLOW_IPS=127.0.0.1

LABEL org.opencontainers.image.title="kapataz" \
      org.opencontainers.image.revision="${GIT_COMMIT}"

USER 10001:10001

# El modelo que anuncia la imagen (EMBEDDINGS_MODEL, de su etapa) está en el
# fichero de fijado de la app, con todos sus ficheros y su huella, y el
# usuario 10001 lo lee pero no lo puede modificar. Es lo mismo que comprueba
# LocalEmbeddings al cargarlo, pero aquí rompe el build.
RUN python -c "import os, pathlib; \
from kapataz.infrastructure.embeddings.pinning import load_pinned_models, verify_model_files; \
model = load_pinned_models()[os.environ['EMBEDDINGS_MODEL']]; \
directory = verify_model_files(model, pathlib.Path(os.environ['EMBEDDINGS_MODEL_DIR'])); \
assert not os.access(directory, os.W_OK), 'el modelo no debe ser modificable'; \
print('modelo de embeddings:', model.embedding_model.id, model.dimension)"

EXPOSE 8000

# /api/health y, fuera de APP_ENV=local, /openapi.json y /docs con 404 (F-08).
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "kapataz.healthcheck"]

# FORWARDED_ALLOW_IPS viene del entorno: en producción, la subred de
# kronoqr-app (ADR-014). exec para que uvicorn reciba las señales de parada.
CMD ["sh", "-c", "exec uvicorn kapataz.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"$FORWARDED_ALLOW_IPS\""]

# ---------------------------------------------------------------- pruebas de OCR (solo CI)
# No entra en la imagen final. Es la imagen de arriba, con sus mismas capas y
# su Tesseract fijado, más las dependencias de desarrollo (pytest), para que
# las pruebas de OCR corran con el Tesseract de la imagen y no con el de
# Ubuntu del CI. La construye el job «imagen» con --target ocr-test. Las
# pruebas no se copian (.dockerignore las deja fuera): se montan del
# repositorio, de solo lectura, al ejecutarla.
FROM runtime AS ocr-test

USER root
COPY --from=uv /uv /usr/local/bin/uv
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_PROJECT_ENVIRONMENT=/app/.venv UV_PYTHON=/usr/local/bin/python3.12 \
    UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 \
    uv sync --locked --group dev
USER 10001:10001

# ---------------------------------------------------------------- imagen final
# La última etapa es la que construyen deploy/deploy.sh y Compose, sin
# --target: la imagen «runtime», tal cual.
FROM runtime
USER 10001:10001
