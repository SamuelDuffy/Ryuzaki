#!/usr/bin/env bash
# Deploy the Ryuzaki pipeline stack for the W4-C trial (TASKS.md W4-C, owner-approved gate).
#
#   BUDGET_EMAIL=you@example.com infrastructure/cdk/deploy.sh <stack-name> --yes
#
# 1. creates (once) a private ECR repo "<stack>-worker" (lowercased)
# 2. builds docker/worker.Dockerfile for linux/arm64 and pushes it, tagged with the git commit
# 3. `cdk bootstrap` (idempotent) and `cdk deploy` with both services at 0 tasks
#
# The API service has no pipeline image yet: it is deployed at 0 tasks with the worker image
# as a placeholder and is never started by the trial. Optional env: MOCK_SCORER_DELAY_S
# (default 20, so the chaos run can stop a task mid-job), BUDGET_USD (default 10).
# Uses whatever AWS credentials/region are active: it prints them first.
set -euo pipefail

STACK="${1:-}"
CONFIRM="${2:-}"
if [[ -z "$STACK" || "$CONFIRM" != "--yes" ]]; then
  echo "usage: BUDGET_EMAIL=... $0 <stack-name> --yes" >&2
  exit 2
fi
: "${BUDGET_EMAIL:?set BUDGET_EMAIL (where budget alerts go)}"
CDK_CLI_VERSION="2.1149.0"   # CDK CLI pinned; must be new enough for aws-cdk-lib in uv.lock

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region || true)}}"
[[ -n "$REGION" ]] || { echo "no AWS region set" >&2; exit 2; }
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"
REPO="$(echo "$STACK-worker" | tr '[:upper:]' '[:lower:]')"
REGISTRY="$ACCOUNT.dkr.ecr.$REGION.amazonaws.com"
TAG="$(git -C "$ROOT" rev-parse --short HEAD)$(git -C "$ROOT" diff --quiet HEAD -- packages docker || echo -dirty)"
IMAGE="$REGISTRY/$REPO:$TAG"

echo "Account: $ACCOUNT"
echo "Region:  $REGION"
echo "Stack:   $STACK"
echo "Image:   $IMAGE"

if ! aws ecr describe-repositories --repository-names "$REPO" >/dev/null 2>&1; then
  aws ecr create-repository --repository-name "$REPO" \
    --image-scanning-configuration scanOnPush=true --image-tag-mutability IMMUTABLE >/dev/null
  aws ecr put-lifecycle-policy --repository-name "$REPO" --lifecycle-policy-text \
    '{"rules":[{"rulePriority":1,"description":"keep 3","selection":{"tagStatus":"any","countType":"imageCountMoreThan","countNumber":3},"action":{"type":"expire"}}]}' >/dev/null
fi

aws ecr get-login-password | docker login --username AWS --password-stdin "$REGISTRY"
if ! aws ecr describe-images --repository-name "$REPO" --image-ids imageTag="$TAG" >/dev/null 2>&1; then
  docker buildx build --platform linux/arm64 -f "$ROOT/docker/worker.Dockerfile" \
    -t "$IMAGE" --push "$ROOT"
fi

cd "$HERE"
CDK=(npx --yes "aws-cdk@$CDK_CLI_VERSION")
"${CDK[@]}" bootstrap "aws://$ACCOUNT/$REGION"
"${CDK[@]}" deploy "$STACK" --require-approval never \
  -c stack_name="$STACK" \
  -c budget_usd="${BUDGET_USD:-10}" \
  -c mock_scorer_delay_s="${MOCK_SCORER_DELAY_S:-20}" \
  --parameters ApiImageUri="$IMAGE" \
  --parameters WorkerImageUri="$IMAGE" \
  --parameters BudgetEmail="$BUDGET_EMAIL"
echo "Deployed. Next: uv run python infrastructure/cdk/chaos.py --stack $STACK"
echo "Then:     infrastructure/cdk/teardown.sh $STACK --yes"
