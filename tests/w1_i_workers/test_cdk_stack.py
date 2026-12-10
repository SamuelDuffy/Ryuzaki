"""W1-I: synthesize the CDK stack in-process and assert on the template. No AWS calls.

aws-cdk-lib runs on a Node.js subprocess (jsii); these tests skip if no `node` is found
(set JSII_NODE to point at one).
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

CDK_DIR = Path(__file__).resolve().parents[2] / "infrastructure" / "cdk"

if shutil.which(os.environ.get("JSII_NODE", "node")) is None:
    pytest.skip("Node.js not available for aws-cdk-lib (jsii)", allow_module_level=True)

from aws_cdk import App  # noqa: E402
from aws_cdk.assertions import Match, Template  # noqa: E402


def _load_stack_module() -> Any:
    sys.path.insert(0, str(CDK_DIR))
    spec = importlib.util.spec_from_file_location(
        "textstyle_cdk.stack", CDK_DIR / "textstyle_cdk" / "stack.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STACK = _load_stack_module()


@pytest.fixture(scope="module")
def template() -> Template:
    app = App()
    stack = STACK.RyuzakiStack(app, "RyuzakiTest")
    return Template.from_stack(stack)


def _resources(template: Template, kind: str) -> dict[str, Any]:
    return dict(template.find_resources(kind))


def test_no_nat_gateway_and_public_subnets_only(template: Template) -> None:
    template.resource_count_is("AWS::EC2::NatGateway", 0)
    template.resource_count_is("AWS::EC2::EIP", 0)
    for subnet in _resources(template, "AWS::EC2::Subnet").values():
        assert subnet["Properties"]["MapPublicIpOnLaunch"] is True
    # Free gateway endpoints for S3 and DynamoDB; no paid interface endpoints.
    endpoints = _resources(template, "AWS::EC2::VPCEndpoint").values()
    assert {e["Properties"]["VpcEndpointType"] for e in endpoints} == {"Gateway"}
    assert len(endpoints) == 2


def test_no_load_balancer_or_lambda(template: Template) -> None:
    template.resource_count_is("AWS::ElasticLoadBalancingV2::LoadBalancer", 0)
    template.resource_count_is("AWS::Lambda::Function", 0)


def test_bucket_is_private_encrypted_with_lifecycle(template: Template) -> None:
    template.resource_count_is("AWS::S3::Bucket", 1)
    template.has_resource_properties(
        "AWS::S3::Bucket",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "BlockPublicPolicy": True,
                "IgnorePublicAcls": True,
                "RestrictPublicBuckets": True,
            },
            "BucketEncryption": Match.object_like({}),
            "LifecycleConfiguration": {
                "Rules": Match.array_with(
                    [
                        Match.object_like(
                            {"Prefix": "incoming/", "ExpirationInDays": 1, "Status": "Enabled"}
                        ),
                        Match.object_like(
                            {"Prefix": "reports/", "ExpirationInDays": 7, "Status": "Enabled"}
                        ),
                    ]
                )
            },
        },
    )
    template.has_resource_properties(
        "AWS::S3::BucketPolicy",
        {
            "PolicyDocument": {
                "Statement": Match.array_with(
                    [
                        Match.object_like(
                            {
                                "Effect": "Deny",
                                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                            }
                        )
                    ]
                )
            }
        },
    )


def test_queue_has_dlq_with_max_receive_count(template: Template) -> None:
    template.resource_count_is("AWS::SQS::Queue", 2)
    template.has_resource_properties(
        "AWS::SQS::Queue",
        {
            "VisibilityTimeout": STACK.VISIBILITY_TIMEOUT_S,
            "RedrivePolicy": {
                "deadLetterTargetArn": Match.any_value(),
                "maxReceiveCount": STACK.MAX_RECEIVE_COUNT,
            },
            "SqsManagedSseEnabled": True,
        },
    )
    assert STACK.LEASE_SECONDS < STACK.VISIBILITY_TIMEOUT_S


def test_table_has_ttl_and_on_demand_billing(template: Template) -> None:
    template.has_resource_properties(
        "AWS::DynamoDB::Table",
        {
            "KeySchema": [{"AttributeName": "job_id", "KeyType": "HASH"}],
            "BillingMode": "PAY_PER_REQUEST",
            "TimeToLiveSpecification": {"AttributeName": "expires_at", "Enabled": True},
        },
    )


def test_fargate_api_and_worker_with_public_ip_and_zero_default_tasks(
    template: Template,
) -> None:
    services = _resources(template, "AWS::ECS::Service").values()
    assert len(services) == 2
    for service in services:
        props = service["Properties"]
        assert props["LaunchType"] == "FARGATE"
        assert props["DesiredCount"] == 0
        net = props["NetworkConfiguration"]["AwsvpcConfiguration"]
        assert net["AssignPublicIp"] == "ENABLED"


def test_worker_stop_timeout_covers_drain(template: Template) -> None:
    worker = template.find_resources(
        "AWS::ECS::TaskDefinition",
        {"Properties": {"ContainerDefinitions": [Match.object_like({"Name": "worker"})]}},
    )
    (task,) = worker.values()
    container = task["Properties"]["ContainerDefinitions"][0]
    assert container["StopTimeout"] == STACK.WORKER_STOP_TIMEOUT_S
    assert STACK.WORKER_STOP_TIMEOUT_S > STACK.WORKER_DRAIN_S + STACK.WORKER_ABORT_GRACE_S
    env = {e["Name"]: e["Value"] for e in container["Environment"]}
    assert env["MAX_RECEIVE_COUNT"] == str(STACK.MAX_RECEIVE_COUNT)
    assert env["DRAIN_S"] == str(STACK.WORKER_DRAIN_S)


def test_budget_alarm_and_dlq_alarm(template: Template) -> None:
    template.has_resource_properties(
        "AWS::Budgets::Budget",
        {
            "Budget": {
                "BudgetType": "COST",
                "TimeUnit": "MONTHLY",
                "BudgetLimit": {"Amount": 10, "Unit": "USD"},
            },
            "NotificationsWithSubscribers": Match.array_with(
                [
                    Match.object_like(
                        {
                            "Notification": Match.object_like(
                                {"NotificationType": "ACTUAL", "Threshold": 100}
                            )
                        }
                    )
                ]
            ),
        },
    )
    template.has_resource_properties(
        "AWS::CloudWatch::Alarm", {"MetricName": "ApproximateNumberOfMessagesVisible"}
    )


def test_log_groups_have_short_retention(template: Template) -> None:
    groups = _resources(template, "AWS::Logs::LogGroup").values()
    assert len(groups) == 2
    assert {g["Properties"]["RetentionInDays"] for g in groups} == {7}


def test_api_cannot_delete_or_consume_and_worker_cannot_send(template: Template) -> None:
    def actions(fragment: str) -> set[str]:
        out: set[str] = set()
        for logical_id, policy in _resources(template, "AWS::IAM::Policy").items():
            if fragment not in logical_id:
                continue
            for statement in policy["Properties"]["PolicyDocument"]["Statement"]:
                acts = statement["Action"]
                out.update([acts] if isinstance(acts, str) else acts)
        return out

    api, worker = actions("ApiTaskTaskRole"), actions("WorkerTaskTaskRole")
    assert "sqs:SendMessage" in api and "sqs:ReceiveMessage" not in api
    assert not any(a.startswith("s3:DeleteObject") for a in api)
    assert "sqs:ReceiveMessage" in worker and "sqs:DeleteMessage" in worker
    assert any(a.startswith("s3:DeleteObject") for a in worker)


def test_teardown_script_parses_and_requires_confirmation() -> None:
    script = CDK_DIR / "teardown.sh"
    assert os.access(script, os.X_OK)
    # Syntax check only: `bash -n` never executes the script.
    subprocess.run(["bash", "-n", str(script)], check=True)
    text = script.read_text()
    assert '"$CONFIRM" != "--yes"' in text


def test_tasks_run_on_arm64_and_chaos_outputs_exist(template: Template) -> None:
    for task in _resources(template, "AWS::ECS::TaskDefinition").values():
        assert task["Properties"]["RuntimePlatform"]["CpuArchitecture"] == "ARM64"
    outputs = template.to_json()["Outputs"]
    for key in ("ClusterName", "WorkerServiceName", "DlqAlarmName", "QueueUrl", "BucketName"):
        assert key in outputs


def test_mock_delay_only_when_requested(template: Template) -> None:
    def worker_env(t: Template) -> set[str]:
        for task in t.find_resources("AWS::ECS::TaskDefinition").values():
            for c in task["Properties"]["ContainerDefinitions"]:
                if c["Name"] == "worker":
                    return {e["Name"] for e in c["Environment"]}
        raise AssertionError("no worker container")

    assert "MOCK_SCORER_DELAY_S" not in worker_env(template)
    app = App(context={"mock_scorer_delay_s": 20})
    trial = Template.from_stack(STACK.RyuzakiStack(app, "RyuzakiTrial"))
    assert "MOCK_SCORER_DELAY_S" in worker_env(trial)
