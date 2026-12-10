# W4-C: AWS trial deploy (prepared, not yet deployed)

Owner decision (2026-12-09): run the planned trial. Deploy the W1-I pipeline stack in
**us-east-1** with a **$10 monthly budget alarm**, run the chaos scenarios against real
AWS, take screenshots, then tear everything down. No case data goes to AWS, only
synthetic corpora. The owner has no AWS account yet, so everything is prepared and
rehearsed locally.

## What was built
- `docker/worker.Dockerfile` builds the worker image: core and workers only, no torch,
  linux/arm64, non-root, about 730 MB.
- Stack changes in `infrastructure/cdk/textstyle_cdk/stack.py`:
  - Both task definitions run on ARM64 (Graviton), which is cheaper and matches the
    Apple-silicon build host.
  - New context `mock_scorer_delay_s` (default 0, meaning unset). It sets
    `MOCK_SCORER_DELAY_S` so the chaos run can stop a task while a job is in flight.
  - New outputs: `ClusterName`, `WorkerServiceName`, `DlqAlarmName`.
- `infrastructure/cdk/deploy.sh <stack> --yes` (needs `BUDGET_EMAIL`):
  1. Creates a private ECR repo `<stack>-worker` with scan on push, immutable tags and
     a keep-3 lifecycle rule.
  2. Builds and pushes the image, tagged with the git commit.
  3. Runs `cdk bootstrap` and `cdk deploy` with the CDK CLI pinned to 2.1149.0.
  4. Leaves both services at 0 tasks.
- `infrastructure/cdk/chaos.py` runs in two modes. `--stack <name>` targets real AWS: it
  scales the ECS service to 1 or 0 and uses stop-task, which sends SIGTERM. `--local
  <url>` targets LocalStack and runs the worker entry point as a subprocess. Scenarios:
  - happy path
  - duplicate messages
  - input deleted while queued
  - SIGTERM drain mid-job
  - hard kill and redelivery (local only, because ECS has no SIGKILL)
  - garbage message to the DLQ, then waiting for the DLQ alarm to fire (AWS only)

  Results contain statuses and codes only. They are written to
  `artifacts/aws_trial/<mode>-<utc>/results.json`.
- `teardown.sh` now also deletes the ECR repo.
- Tests: `test_cdk_stack.py` checks ARM64, the new outputs, and that the mock delay is
  only set on request.

## Verified locally
- LocalStack 4.4 rehearsal: 6/6 passed. See
  `artifacts/aws_trial/local-20261209T202251Z/results.json`.
- The worker image builds for arm64, imports its entry point, and has no torch.
- `cdk synth` passes with the pinned CLI. `pytest tests/w1_i_workers`: 51 passed,
  16 skipped (the LocalStack suite).

## Runbook (owner)
1. Create an AWS account and turn on MFA for the root user. Then make an IAM Identity
   Center user with AdministratorAccess. Do not use root access keys.
2. Install AWS CLI v2. The official macOS .pkg is at
   https://awscli.amazonaws.com/AWSCLIV2.pkg.
3. Run `aws configure sso` with region us-east-1, then `export AWS_PROFILE=<profile>`.
4. Start Docker Desktop, then run
   `BUDGET_EMAIL=<you> infrastructure/cdk/deploy.sh Ryuzaki --yes`.
5. Confirm the budget subscription email AWS sends you.
6. Run `uv run python infrastructure/cdk/chaos.py --stack Ryuzaki`. It takes about
   15-30 minutes, most of it waiting for ECS task starts and the alarm.
7. Take screenshots of CloudWatch (DLQ alarm, ECS service, logs) and the budget page.
8. Run `infrastructure/cdk/teardown.sh Ryuzaki --yes`.

## Known limits
- The worker still uses the sleeping mock scorer (W1-I). Every report it writes is a
  pipeline placeholder, not a style verdict.
- The API service has no pipeline-facing image or submit endpoint. It is deployed at
  0 tasks with the worker image as a placeholder and is never started.
- The CDKToolkit bootstrap stack is left in place after teardown. It is an empty bucket
  and repo, roughly $0.
