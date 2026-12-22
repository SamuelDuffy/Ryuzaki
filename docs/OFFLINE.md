# Offline install (evidence never leaves the machine)

For examiners and firms that can't upload evidence to a third-party service. The API and web
UI run in two local containers. The style model is baked into the image, and the model hub
is forced offline at runtime (`HF_HUB_OFFLINE=1`). The ports are published on `127.0.0.1`
only, so other machines on the network can't reach them.

## What you need
- Docker (Desktop or Engine) with Compose.
- A built profile bundle (`data/models/profile-luar-<hash>.pkl`). It's built from the
  validation datasets with `scripts/build_profile.py`. The bundle isn't in git because its
  gate vocabularies contain text fragments; distribute it separately, by a trusted route.
  The deployed profile is `profile-luar-bac18e3a`: `1668bbdc` (W6: W5 plus the technical-email route)
  rebuilt with its tested-conditions record (schema 1.4); its metadata is
  `artifacts/models/profile-luar-bac18e3a.json`. Build it with
  `scripts/build_profile.py --with-candidate email_technical`.

## Run
```bash
PROFILE=./data/models/profile-luar-bac18e3a.pkl \
RYUZAKI_BUILD_COMMIT=$(git rev-parse HEAD) \
  docker compose up --build
```
- Web UI: http://localhost:3000/ (the case workspace). The classic one-pair flow is at `/compare`
  (its demo, with no model, at `/demo/compare`).
- API: http://localhost:8000/docs; `GET /v1/models` lists the `luar` profile when the
  bundle loaded.
- Building needs internet once, to fetch base images, Python packages and the pinned LUAR
  weights. Running doesn't.

## Audit trail
- Written to the `audit` Docker volume (`/audit/audit.jsonl` in the API container).
- Verify it:
  ```bash
  docker exec ryuzaki-api-1 uv run --no-sync python scripts/verify_audit_log.py /audit/audit.jsonl
  ```
  To keep a copy outside Docker: `docker cp ryuzaki-api-1:/audit/audit.jsonl .`
  (Container names follow the folder name; `docker ps` shows them.)
- Saved cases are on the `cases` volume (`/cases`), so they survive a container rebuild too.
  Settings > Integrity labels this launch "Durable Compose path"; a service started without
  `RYUZAKI_AUDIT_LOG` is labelled an in-memory launch, not for examination.
- Settings > Integrity (and Case > Reports > Integrity) verify the trail and each case's
  custody and lifecycle logs, and save a report or a verification package to check offline
  (`python -m ryuzaki_api.integrity_verify PACKAGE.zip`). Keep saved reports away from this
  machine: the log shows tampering but doesn't prevent it, and only a head kept elsewhere
  shows that its newest entries were removed.

## Limits
- The image is built for the building machine's CPU architecture. An Apple-silicon build
  runs on ARM machines; build on an x86 machine for x86. Keep `TORCH_VERSION` in
  `docker/api.Dockerfile` equal to the torch version in `uv.lock`.
- CPU inference only (torch's CPU build, same version as `uv.lock`; the GPU stack is left
  out, which makes the API image about 0.8 GB instead of 7.5 GB). About 5 s for a typical
  comparison on a laptop.
- Verified 2026-11-26 on Apple silicon: a held-out SMS pair through the containers gave the
  same log10 LR as the validated run, to all digits; the audit chain verified inside the
  container.
- No user accounts: anyone who can open `localhost` on that machine can use it.
