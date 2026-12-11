# EduAGent Linux pre-production package

This package is intentionally an offline-safe deployment definition. It does
not include a model snapshot, wheelhouse, TLS material, Provider key, holdout,
or any generated artifact.

## Required non-secret environment

Set these only in the host shell or an ignored deployment environment file:

- `EDUAGENT_BUILD_SHA`: frozen 40-character implementation SHA.
- `EDUAGENT_PUBLIC_HOST`: HTTPS DNS name used as the exact backend CORS origin.
- `EDUAGENT_SECRETS_DIR`: absolute host directory containing the secret files below.
- `KOKORO_MODEL_VOLUME`: pre-provisioned Docker volume with a verified read-only model directory.
- `FORMAL_V2_RECEIPT_PUBLIC_KEY`: non-secret base64 Ed25519 public key for v2 reservation receipt verification.
- `KOKORO_MODEL_REVISION` and `KOKORO_MODEL_MANIFEST_SHA256`: the pinned local model identity.
- `LLM_PROVIDER`, `OPENAI_COMPATIBLE_BASE_URL`, `OPENAI_COMPATIBLE_MODEL`, `TTS_ENABLED`, and `TTS_PROVIDER`: default to zero-dispatch values (`none`, `false`, `none`) until a separately authorized formal run.
- `FORMAL_GENERATION_PRICING_VERSION`, `FORMAL_GENERATION_INPUT_CNY_MICROS_PER_MILLION_TOKENS`, and `FORMAL_GENERATION_OUTPUT_CNY_MICROS_PER_MILLION_TOKENS`: required before setting a real `LLM_PROVIDER`. They are an explicit, versioned price snapshot in integer CNY micros per million input/output tokens; formal worker attempts and model repairs remain fixed at `1` and `0`.

## Verified Kokoro snapshot layout

The external `KOKORO_MODEL_VOLUME` is mounted read-only at `/models`. It must
be one direct snapshot, not an arbitrary Hugging Face cache. Its root must
contain `eduagent-kokoro-manifest.json`, `config.json`, `kokoro-v1_0.pth`, and
every enabled `voices/<voice>.pt` file. The manifest is itself pinned by
`KOKORO_MODEL_MANIFEST_SHA256` and has this minimum shape:

```json
{
  "repository": "hexgrad/Kokoro-82M",
  "revision": "<immutable-provisioned-revision>",
  "files": {
    "config.json": "<sha256>",
    "kokoro-v1_0.pth": "<sha256>",
    "voices/zf_xiaobei.pt": "<sha256>"
  }
}
```

`revision` must exactly equal `KOKORO_MODEL_REVISION`, and every listed asset
is hash-checked before readiness. At synthesis time the sidecar passes the
same verified direct paths to `KModel` and `KPipeline`; it does not use an HF
cache or an implicit repository default. `HF_HUB_OFFLINE`,
`TRANSFORMERS_OFFLINE`, and `HF_DATASETS_OFFLINE` remain forced, while proxy
and HF endpoint overrides are removed. A missing or changed asset is a `503`
from the internal sidecar, never a download or fallback success.

## Required secret files

Each file contains exactly one value and is mounted by Docker Compose; none is
copied into an image or committed to the repository.

- `database_url`, `postgres_password`, `jwt_secret`, `provider_api_key`
- `formal_v2_receipt_signing_key`, `formal_v2_execution_ticket_secret`,
  `formal_provider_session_ticket_secret`, `tts_internal_token`,
  `worker_health_token`
- `pgpass`, `tls_certificate.pem`, `tls_private_key.pem`

`database_url` must use `postgresql+psycopg://`; `pgpass` is only used by the
backup container. `formal_v2_receipt_signing_key` is private. Its corresponding
public key is deliberately supplied through `FORMAL_V2_RECEIPT_PUBLIC_KEY`, not
as a Docker secret. `formal_v2_execution_ticket_secret` is the independent
HMAC capability secret for one-time private-v2 terminal imports.
`formal_provider_session_ticket_secret` is a separate HMAC secret used only
for one-time formal Provider-session tickets. Neither may be derived from or
substituted for the Ed25519 signing seed or for each other.

## Offline-safe preflight commands

From the repository root on the target Linux host:

```sh
docker compose --env-file /secure/eduagent/preprod.env \
  -f deploy/compose/preprod.compose.yml config --quiet
python -m compileall backend/app backend/scripts
LLM_PROVIDER=none EMBEDDING_PROVIDER=none python -m pytest \
  backend/tests/test_preprod_runtime.py backend/tests/test_preprod_compose_static.py -q
```

The TTS image requires a separately supplied local wheelhouse in
`deploy/tts-wheelhouse/`; its Dockerfile uses `pip --no-index`. A missing model
or wheelhouse is an expected fail-closed readiness failure, never a download
fallback.
