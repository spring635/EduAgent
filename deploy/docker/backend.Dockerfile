FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Mainland-China deployments pass --build-arg PIP_INDEX_URL=<CN mirror>;
# the default stays the official index for portability.
ARG PIP_INDEX_URL=https://pypi.org/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL}

WORKDIR /app/backend

RUN groupadd --gid 10001 eduagent \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin eduagent

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --requirement requirements.txt

COPY backend/ ./
RUN chown -R eduagent:eduagent /app/backend

USER eduagent
