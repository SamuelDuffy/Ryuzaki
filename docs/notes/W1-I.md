# W1-I: Async pipeline and CDK

## What was built
`packages/workers/textstyle_workers/`:
- `states.py`: the job state machine from outline 12.5. It has an explicit
  `ALLOWED` table. Terminal states have no exits. A lease takeover always
  restarts at `VALIDATING`.
- `jobs.py` (`JobStore`) uses DynamoDB conditional writes.
  - `acquire_lease` increments `attempt`, which is the fencing token. It only
    succeeds from QUEUED or an in-progress state, and only once
    `lease_expires_at` has passed.
  - Every worker write is conditional on
    `attempt = token AND lease_owner = worker`. A stale worker gets
    `StaleLeaseError` and cannot overwrite a newer attempt.
  - `create_job` takes an idempotency key and is crash-safe without
    transactions. The idempotency record (`job_id = "idem#<sha256(owner,key)>"`,
    stored in the same table) is written first, then the job item is written with
    a conditional put that can safely be repeated. If a key is reused with
    different uploads, it raises `IdempotencyConflictError` (HTTP 409).
  - `request_cancel` is best effort. Workers honour it at the next stage boundary.
- `errors.py`: the TRANSIENT, PERMANENT and UNKNOWN classes from outline 14.2.
  `classify()` returns only a sanitized code and never `str(exc)`, because
  pydantic errors echo input values.
- `storage.py`: loads corpora from S3, with an input size cap. Reports go to a
  deterministic key, `reports/{owner}/{job}/report-v{schema}.json`. They are
  written with `IfNoneMatch="*"`, so the first writer wins and a retry can never
  change a verdict. Inputs are deleted on every terminal state, and the
  lifecycle rule is the backstop.
- `processor.py` (`JobProcessor.handle`) follows outline 14.1: lease, stages,
  report, fenced terminal transition, then ack. It returns ACK, RETRY(delay) or
  ABANDON.
  - Transient and unknown errors release the lease and use bounded exponential
    backoff with full jitter, with a 1 s floor.
  - On the last allowed receive, the job is marked `FAILED_RETRY_EXHAUSTED` and
    the message is left for SQS to move to the DLQ.
  - Permanent errors set `FAILED_PERMANENT` and ack the message.
  - A stale lease returns ABANDON, so the message is never acked with an old
    receipt.
- `consumer.py` (`SqsConsumer`):
  - A thread pool bounded by `max_inflight`. It only receives as many messages
    as it has free slots.
  - Each message is acked, retried or left on its own, which gives partial batch
    semantics.
  - Malformed bodies go straight to the DLQ.
  - Visibility is extended at each stage via a heartbeat.
  - SIGTERM/SIGINT stops polling and starts the drain timer at once, even during
    a long poll. In-flight jobs get `drain_s`. After that the abort flag makes
    them release their lease at the next checkpoint and set visibility to 0.
- `submit.py`: the enqueue side for the API. It does an idempotent create,
  moves the job CREATED to UPLOADED to QUEUED, and sends `{job_id, v}`. Queue
  messages never carry text.
- `mock_scorer.py`: `SleepingMockScorer` implements the `Scorer` protocol. It
  only sleeps and returns `raw_score=None`.
- `python -m textstyle_workers` is the worker container entry point. It reads
  its settings from env vars (`config.py`).

`infrastructure/cdk/` is a Python CDK app (`app.py`, `textstyle_cdk/stack.py`,
`teardown.sh`). See the resource list below.

## Decisions
- **Status vs report decision.** No decision policy exists yet (W3-A), so every
  report has decision `INCONCLUSIVE`:
  - `abstention_reason="decision_policy_unavailable"` when the input is
    sufficient. The job status is `COMPLETED`.
  - `"insufficient_input"` when a side has fewer than `min_messages` non-empty
    messages. The job status is `INCONCLUSIVE` and scoring is skipped.
- **The `QualityReport` built in the worker is minimal**: eligible message count,
  whitespace token count, and `n_windows=0`. Real preprocessing belongs to other
  lanes.
- **Lease vs visibility.** The lease (240 s) is shorter than the SQS visibility
  timeout (300 s), so a redelivered message finds an expired lease and can take
  it over. `WorkerConfig` enforces this.
- **Fencing without lease expiry in the condition.** A worker whose lease
  expired but was not taken over can still finish, which is standard fencing.
  Only a newer token blocks it.
- **Low-level DynamoDB client, not resource.** boto3 resources are not
  thread-safe and the consumer is multi-threaded.
- **Simulated kills.** Fault injection uses a `checkpoint` hook. Tests raise a
  `BaseException` there to model a process kill, so no handler runs and nothing
  is acked or released.

## CDK stack (synth only, never deployed)
Resources, from `uv run python infrastructure/cdk/app.py`:
- 1 S3 bucket. It blocks all public access, uses SSE-S3 and denies non-TLS
  requests. Lifecycle rules: `incoming/` expires after 1 day, `reports/` after
  7 days, and incomplete multipart uploads are aborted after 1 day.
- 2 SQS queues: the comparison queue (visibility 300 s, `maxReceiveCount` 5,
  SSE) and a DLQ (14-day retention).
- 1 DynamoDB table `job_id`, on-demand billing, TTL on `expires_at`.
- VPC across 2 AZs with **public subnets only, 0 NAT gateways, 0 EIPs**. It
  has free gateway endpoints for S3 and DynamoDB.
- ECS cluster, 2 Fargate services (API 0.25 vCPU / 0.5 GB, worker 1 vCPU /
  2 GB), both with `assignPublicIp` and **`desiredCount` 0 by default**. The
  worker's `stopTimeout` is 120 s, which exceeds drain (90 s) plus abort grace
  (15 s).
- Task roles with least privilege:
  - The API can send to SQS, put to `incoming/` and read `reports/`.
  - The worker can consume from the queue, send to the DLQ, read and delete
    `incoming/`, and read and write `reports/`.
- 2 log groups with 7-day retention.
- A CloudWatch alarm fires when the DLQ is not empty.
- A monthly cost budget (default $10, context `budget_usd`). It sends email
  alerts at 50% and 100% of actual spend, and at 100% of forecast.
- No load balancer, no Lambda, no custom resources.

Parameters: `ApiImageUri`, `WorkerImageUri`, `BudgetEmail` and `ApiIngressCidr`
(default `127.0.0.1/32`).

`teardown.sh <stack> --yes` empties the bucket and deletes the stack. It was
**not** run. Tests only check it with `bash -n`.

## Tests
- `tests/w1_i_workers/test_units.py`, `test_jobstore_stubbed.py` and
  `test_consumer.py` run in `make py-check` with no AWS. They use botocore
  `Stubber` and an in-memory fake SQS.
- `test_cdk_stack.py` synthesizes in-process and asserts on the template,
  including zero NAT gateways. aws-cdk-lib needs Node.js (jsii), so the module
  skips when no `node` is found. CI has Node 22. To run it locally without a
  system Node, point `JSII_NODE` at the binary from
  `uv run --with nodejs-wheel-binaries`.
- `test_localstack.py` (`slow`) skips unless `LOCALSTACK_URL` is set, and asserts
  the endpoint is localhost. It uses dummy credentials. It covers every
  outline 14.6 item:
  - a kill after encoding, a kill after the report write, and a kill after the
    terminal write but before the ack
  - S3 timeout, model 503 retry, and model 429 exhausting its retries into the DLQ
  - mid-request cancellation
  - duplicate messages, and an out-of-order retry after completion
  - an input deleted while queued
  - a mixed batch: valid, schema-invalid, non-UTF-8, expired, insufficient, and a
    garbage message
  - fencing after an expired lease, via the processor and directly
  - cleanup after failure, plus SIGTERM drain and redelivery

  It was run once against `localstack/localstack:4.4` (community edition):
  16/16 passed. The container was then removed.

## Known limits
- The worker writes reports with no real decision (see Decisions). Wiring in real
  scorers and the W3-A policy is future work.
- Visibility is extended only at stage boundaries. One scorer call must finish
  within the visibility timeout, so a background heartbeat would be needed for
  long model calls.
- No sweeper for jobs that expire while nothing is queued. DynamoDB TTL and the
  S3 lifecycle are the backstop (outline 13.1 notes TTL is not immediate).
- The API task has no load balancer, which avoids its cost. It is reachable only
  from `ApiIngressCidr` on port 8000. Container images are passed in as
  parameters, and no Dockerfile or ECR repo is defined here.
- Root mypy `files` does not include `infrastructure/`. It passes
  `mypy --strict` when run by hand.
