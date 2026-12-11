FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app/backend

RUN groupadd --gid 10001 eduagent \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin eduagent

# The wheelhouse is provisioned separately on the deployment host. This image
# intentionally has no index fallback: a missing/incomplete wheelhouse fails
# before a model service can start or fetch from the network.
COPY deploy/tts-requirements.txt /tmp/tts-requirements.txt
COPY deploy/tts-wheelhouse/ /wheelhouse/
RUN pip install --no-index --find-links=/wheelhouse --requirement /tmp/tts-requirements.txt

COPY backend/app/ ./app/
COPY backend/scripts/ ./scripts/
RUN chown -R eduagent:eduagent /app/backend

USER eduagent
