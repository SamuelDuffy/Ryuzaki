"""Ryuzaki async pipeline stack (outline 11, 13). Synth-only until the deploy gate.

Cost posture: no NAT gateway (tasks run in public subnets with public IPs and reach
S3/DynamoDB through free gateway endpoints), no load balancer, on-demand DynamoDB,
services default to zero running tasks, short log retention, and a monthly budget alarm.
"""

from __future__ import annotations

from typing import Any

import aws_cdk as cdk
from aws_cdk import aws_budgets as budgets
from aws_cdk import aws_cloudwatch as cloudwatch
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_logs as logs
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_sqs as sqs
from constructs import Construct

MAX_RECEIVE_COUNT = 5
VISIBILITY_TIMEOUT_S = 300
LEASE_SECONDS = 240
WORKER_DRAIN_S = 90
WORKER_ABORT_GRACE_S = 15
# Fargate's maximum; must exceed drain + abort grace + flush (outline 14.4).
WORKER_STOP_TIMEOUT_S = 120
API_PORT = 8000

INCOMING_EXPIRY_DAYS = 1
REPORTS_EXPIRY_DAYS = 7
JOB_TTL_ATTRIBUTE = "expires_at"


def _ctx_int(scope: Construct, key: str, default: int) -> int:
    value: Any = scope.node.try_get_context(key)
    return default if value is None else int(value)


class RyuzakiStack(cdk.Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs: Any) -> None:
        super().__init__(scope, construct_id, **kwargs)

        budget_usd = _ctx_int(self, "budget_usd", 10)
        api_desired = _ctx_int(self, "api_desired_count", 0)
        worker_desired = _ctx_int(self, "worker_desired_count", 0)
        # Only the chaos trial raises this, so a SIGTERM can land while a job is in flight.
        mock_delay_s = _ctx_int(self, "mock_scorer_delay_s", 0)

        api_image = cdk.CfnParameter(
            self, "ApiImageUri", type="String", description="Container image URI for the API"
        )
        worker_image = cdk.CfnParameter(
            self, "WorkerImageUri", type="String", description="Container image URI for workers"
        )
        budget_email = cdk.CfnParameter(
            self, "BudgetEmail", type="String", description="Where budget alerts are sent"
        )
        api_ingress_cidr = cdk.CfnParameter(
            self,
            "ApiIngressCidr",
            type="String",
            default="127.0.0.1/32",
            description="CIDR allowed to reach the API task directly (no load balancer)",
        )

        # ---- storage -----------------------------------------------------------------
        bucket = s3.Bucket(
            self,
            "Uploads",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            versioned=False,
            removal_policy=cdk.RemovalPolicy.DESTROY,
            lifecycle_rules=[
                # Backstop only: workers delete inputs when a job reaches a terminal state.
                s3.LifecycleRule(
                    id="expire-incoming",
                    prefix="incoming/",
                    expiration=cdk.Duration.days(INCOMING_EXPIRY_DAYS),
                ),
                s3.LifecycleRule(
                    id="expire-reports",
                    prefix="reports/",
                    expiration=cdk.Duration.days(REPORTS_EXPIRY_DAYS),
                ),
                s3.LifecycleRule(
                    id="abort-multipart",
                    abort_incomplete_multipart_upload_after=cdk.Duration.days(1),
                ),
            ],
        )

        table = dynamodb.Table(
            self,
            "ComparisonJobs",
            partition_key=dynamodb.Attribute(name="job_id", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            time_to_live_attribute=JOB_TTL_ATTRIBUTE,
            encryption=dynamodb.TableEncryption.AWS_MANAGED,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )

        dlq = sqs.Queue(
            self,
            "ComparisonDlq",
            retention_period=cdk.Duration.days(14),
            encryption=sqs.QueueEncryption.SQS_MANAGED,
            enforce_ssl=True,
        )
        queue = sqs.Queue(
            self,
            "ComparisonQueue",
            visibility_timeout=cdk.Duration.seconds(VISIBILITY_TIMEOUT_S),
            retention_period=cdk.Duration.days(1),
            encryption=sqs.QueueEncryption.SQS_MANAGED,
            enforce_ssl=True,
            dead_letter_queue=sqs.DeadLetterQueue(max_receive_count=MAX_RECEIVE_COUNT, queue=dlq),
        )

        # ---- network: public subnets only, no NAT ---------------------------------------
        vpc = ec2.Vpc(
            self,
            "Vpc",
            max_azs=2,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="public", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24
                )
            ],
            gateway_endpoints={
                "S3": ec2.GatewayVpcEndpointOptions(service=ec2.GatewayVpcEndpointAwsService.S3),
                "DynamoDb": ec2.GatewayVpcEndpointOptions(
                    service=ec2.GatewayVpcEndpointAwsService.DYNAMODB
                ),
            },
        )

        cluster = ecs.Cluster(self, "Cluster", vpc=vpc)
        shared_env = {
            "TABLE_NAME": table.table_name,
            "BUCKET_NAME": bucket.bucket_name,
            "QUEUE_URL": queue.queue_url,
        }

        # ---- worker service ------------------------------------------------------------
        # Graviton (ARM64): cheaper per vCPU-hour and native to the Apple-silicon build host.
        arm64 = ecs.RuntimePlatform(
            cpu_architecture=ecs.CpuArchitecture.ARM64,
            operating_system_family=ecs.OperatingSystemFamily.LINUX,
        )
        worker_task = ecs.FargateTaskDefinition(
            self, "WorkerTask", cpu=1024, memory_limit_mib=2048, runtime_platform=arm64
        )
        worker_task.add_container(
            "worker",
            image=ecs.ContainerImage.from_registry(worker_image.value_as_string),
            command=["python", "-m", "textstyle_workers"],
            stop_timeout=cdk.Duration.seconds(WORKER_STOP_TIMEOUT_S),
            environment={
                **shared_env,
                "DLQ_URL": dlq.queue_url,
                "MAX_INFLIGHT": "2",
                "MAX_RECEIVE_COUNT": str(MAX_RECEIVE_COUNT),
                "VISIBILITY_TIMEOUT_S": str(VISIBILITY_TIMEOUT_S),
                "LEASE_SECONDS": str(LEASE_SECONDS),
                "DRAIN_S": str(WORKER_DRAIN_S),
                "ABORT_GRACE_S": str(WORKER_ABORT_GRACE_S),
                **({"MOCK_SCORER_DELAY_S": str(mock_delay_s)} if mock_delay_s else {}),
            },
            logging=ecs.LogDrivers.aws_logs(
                stream_prefix="worker", log_group=self._log_group("WorkerLogs")
            ),
        )
        queue.grant_consume_messages(worker_task.task_role)
        dlq.grant_send_messages(worker_task.task_role)  # malformed messages
        table.grant_read_write_data(worker_task.task_role)
        bucket.grant_read(worker_task.task_role, "incoming/*")
        bucket.grant_delete(worker_task.task_role, "incoming/*")
        bucket.grant_put(worker_task.task_role, "reports/*")
        bucket.grant_read(worker_task.task_role, "reports/*")

        worker_sg = ec2.SecurityGroup(
            self, "WorkerSg", vpc=vpc, description="Workers: egress only", allow_all_outbound=True
        )
        worker_service = ecs.FargateService(
            self,
            "WorkerService",
            cluster=cluster,
            task_definition=worker_task,
            desired_count=worker_desired,
            assign_public_ip=True,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            security_groups=[worker_sg],
            min_healthy_percent=0,
            max_healthy_percent=200,
        )

        # ---- API service ---------------------------------------------------------------
        api_task = ecs.FargateTaskDefinition(
            self, "ApiTask", cpu=256, memory_limit_mib=512, runtime_platform=arm64
        )
        api_task.add_container(
            "api",
            image=ecs.ContainerImage.from_registry(api_image.value_as_string),
            port_mappings=[ecs.PortMapping(container_port=API_PORT)],
            environment=shared_env,
            logging=ecs.LogDrivers.aws_logs(
                stream_prefix="api", log_group=self._log_group("ApiLogs")
            ),
        )
        queue.grant_send_messages(api_task.task_role)
        table.grant_read_write_data(api_task.task_role)
        bucket.grant_put(api_task.task_role, "incoming/*")
        bucket.grant_read(api_task.task_role, "reports/*")

        api_sg = ec2.SecurityGroup(
            self, "ApiSg", vpc=vpc, description="API: one ingress port", allow_all_outbound=True
        )
        api_sg.add_ingress_rule(
            ec2.Peer.ipv4(api_ingress_cidr.value_as_string), ec2.Port.tcp(API_PORT)
        )
        ecs.FargateService(
            self,
            "ApiService",
            cluster=cluster,
            task_definition=api_task,
            desired_count=api_desired,
            assign_public_ip=True,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            security_groups=[api_sg],
            min_healthy_percent=0,
            max_healthy_percent=200,
        )

        # ---- alarms --------------------------------------------------------------------
        dlq_alarm = cloudwatch.Alarm(
            self,
            "DlqNotEmpty",
            metric=dlq.metric_approximate_number_of_messages_visible(
                period=cdk.Duration.minutes(5)
            ),
            threshold=1,
            evaluation_periods=1,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
            alarm_description="Poison or retry-exhausted comparison jobs reached the DLQ",
        )

        budgets.CfnBudget(
            self,
            "MonthlyBudget",
            budget=budgets.CfnBudget.BudgetDataProperty(
                budget_type="COST",
                time_unit="MONTHLY",
                budget_limit=budgets.CfnBudget.SpendProperty(amount=budget_usd, unit="USD"),
            ),
            notifications_with_subscribers=[
                budgets.CfnBudget.NotificationWithSubscribersProperty(
                    notification=budgets.CfnBudget.NotificationProperty(
                        notification_type=kind,
                        comparison_operator="GREATER_THAN",
                        threshold=threshold,
                        threshold_type="PERCENTAGE",
                    ),
                    subscribers=[
                        budgets.CfnBudget.SubscriberProperty(
                            subscription_type="EMAIL", address=budget_email.value_as_string
                        )
                    ],
                )
                for kind, threshold in (("ACTUAL", 50), ("ACTUAL", 100), ("FORECASTED", 100))
            ],
        )

        cdk.CfnOutput(self, "QueueUrl", value=queue.queue_url)
        cdk.CfnOutput(self, "DlqUrl", value=dlq.queue_url)
        cdk.CfnOutput(self, "BucketName", value=bucket.bucket_name)
        cdk.CfnOutput(self, "TableName", value=table.table_name)
        cdk.CfnOutput(self, "ClusterName", value=cluster.cluster_name)
        cdk.CfnOutput(self, "WorkerServiceName", value=worker_service.service_name)
        cdk.CfnOutput(self, "DlqAlarmName", value=dlq_alarm.alarm_name)

    def _log_group(self, construct_id: str) -> logs.LogGroup:
        # An explicit group avoids the log-retention custom-resource Lambda.
        return logs.LogGroup(
            self,
            construct_id,
            retention=logs.RetentionDays.ONE_WEEK,
            removal_policy=cdk.RemovalPolicy.DESTROY,
        )
