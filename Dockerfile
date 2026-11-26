FROM python:3.13-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PROTOTYPE_BIND=0.0.0.0 \
    PROTOTYPE_DATA=/var/lib/eit-rag

RUN apt-get update \
    && apt-get install --no-install-recommends -y poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --no-create-home eit-rag \
    && install -d -o eit-rag /var/lib/eit-rag

WORKDIR /app
COPY prototype ./prototype
COPY data/storkmind ./data/storkmind
USER 10001
EXPOSE 8080
CMD ["python", "-m", "prototype.server"]
