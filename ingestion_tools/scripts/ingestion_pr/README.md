# CryoET Ingestion-PR Worker

Opens a Data Portal ingestion PR when a deposition upload finishes. An `ingest.ready` marker in
`s3://<uploads-bucket>/CZII/<deposition>/<dataset>/` lands a message on an SQS queue
that a long-running worker (`worker.py`) drains; it reads the uploaded
`portal_dataset_config.yaml`, validates it, and opens a PR adding
`ingestion_tools/dataset_configs/<dataset_id>.yaml`.
Duplicate-PR protection is GitHub-side.

## Configuration (env vars)

| Variable | Required | Default |
|---|---|---|
| `QUEUE_URL` | yes | n/a — the SQS queue the worker polls |
| `GITHUB_SECRET_ID` | yes | n/a — Secrets Manager id/ARN holding `{app_id, private_key, installation_id?}` |
| `GITHUB_REPOSITORY` | no | `chanzuckerberg/cryoet-data-portal-backend` (lets you test against a sandbox repo) |
| `UPLOAD_PREFIX` | no | `CZII` — top-level S3 upload prefix (matches Embrella's `deposition_sync_destination`) |
| `DRY_RUN` | no | `true` — validate + log, do **not** open a PR |
| `RESERVATIONS_BUCKET` | no | unset — S3 bucket holding `reservations.json`. Unset ⇒ match skipped in warn-only mode; a hard error when `ENFORCE_RESERVATIONS=true` |
| `ENFORCE_RESERVATIONS` | no | `false` — warn-only; when `true`, reject IDs not present in `reservations.json` (and fail if the bucket/file is missing) |

(`GITHUB_BASE_BRANCH` = `main` and the `reservations.json` key are constants in the code.)

In the deployed worker, `QUEUE_URL`, `RESERVATIONS_BUCKET`, and `GITHUB_SECRET_ID` are set per
environment via `argus set secret`; `AWS_REGION`, `GITHUB_REPOSITORY`, and `DRY_RUN`
come from `.infra/common.yaml`.

## Reservation match

Before opening a PR, the worker matches the upload's `deposition_id`/`dataset_id`
against `reservations.json` — the reservation service's source of truth — so an ID
that never came from it can't reach a PR.

## GitHub credential

The worker authenticates as the dedicated **`embrella-ingestion`** GitHub App
(short-lived installation token, scoped to this repo, `contents` + `pull_requests`
write). The App and its Secrets Manager secret (referenced by `GITHUB_SECRET_ID`) are
provisioned outside this repo.

## Deploy

The worker runs as a long-running SQS consumer on EKS.

1. The container image is built and pushed by
   [`docker-build-ingestion-pr-worker.yaml`](../../../.github/workflows/docker-build-ingestion-pr-worker.yaml)
   on PRs that touch this directory.
2. It deploys to staging as its own **standalone Argus app** from this directory's
   `.infra/staging/values.yaml` (decoupled from apiv2's stack); its SQS queue, dead-letter queue,
   IRSA role, and the S3 `ingest.ready` notification are provisioned in
   [`cryoet-infra`](https://github.com/chanzuckerberg/cryoet-infra).

The image pins `requests`, `pyyaml`, `cryptography`, and `boto3` in `requirements.txt`.

## Validation

`_validate` ties the config to its upload location: required sections present,
`deposition_id`, dataset identifier, and each `depositions[].deposition_identifier`
match the `CZII/<deposition>/<dataset>` path, and `source_prefix` matches. It also
confirms `run_data_map_file` (if set) exists in
S3 — Portal CI validates the schema but has no S3 access, so the worker is the only
place that can catch a missing map file before ingestion. Broader schema completeness
is left to Portal CI + the human PR review.
