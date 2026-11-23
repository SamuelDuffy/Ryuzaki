#!/usr/bin/env bash
# Tear down a deployed TextStyle stack so idle resources stop costing money (NFR-10).
#
#   infrastructure/cdk/teardown.sh <stack-name> --yes
#
# Empties the uploads bucket (CloudFormation cannot delete a non-empty bucket), then
# deletes the stack and waits. Everything in the stack, the budget included, is removed.
# Uses whatever AWS credentials/region are active: check them before running.
set -euo pipefail

STACK="${1:-}"
CONFIRM="${2:-}"
if [[ -z "$STACK" || "$CONFIRM" != "--yes" ]]; then
  echo "usage: $0 <stack-name> --yes" >&2
  exit 2
fi

echo "Account: $(aws sts get-caller-identity --query Account --output text)"
echo "Region:  ${AWS_REGION:-${AWS_DEFAULT_REGION:-$(aws configure get region)}}"
echo "Stack:   $STACK"

BUCKET="$(aws cloudformation describe-stacks --stack-name "$STACK" \
  --query "Stacks[0].Outputs[?OutputKey=='BucketName'].OutputValue" --output text)"

if [[ -n "$BUCKET" && "$BUCKET" != "None" ]]; then
  echo "Emptying s3://$BUCKET"
  aws s3 rm "s3://$BUCKET" --recursive
fi

aws cloudformation delete-stack --stack-name "$STACK"
echo "Waiting for deletion..."
aws cloudformation wait stack-delete-complete --stack-name "$STACK"
echo "Deleted $STACK"
