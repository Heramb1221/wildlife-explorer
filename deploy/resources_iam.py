import json
import time
import boto3
from botocore.exceptions import ClientError
from config import (
    REGION, LAMBDA_ROLE_NAME, EC2_ROLE_NAME, EC2_INSTANCE_PROFILE_NAME,
)

iam = boto3.client("iam", region_name=REGION)  # IAM is a global service, region is just for the client


def _assume_role_policy(service):
    return json.dumps({
        "Version": "2012-10-17",
        "Statement": [{
            "Effect": "Allow",
            "Principal": {"Service": service},
            "Action": "sts:AssumeRole",
        }],
    })


def _get_or_create_role(name, service):
    try:
        role = iam.create_role(
            RoleName=name,
            AssumeRolePolicyDocument=_assume_role_policy(service),
            Description=f"Wildlife Explorer role for {service}",
        )["Role"]
        print(f"[iam] created role {name}")
        time.sleep(8)  # IAM propagation delay
    except ClientError as e:
        if e.response["Error"]["Code"] == "EntityAlreadyExists":
            role = iam.get_role(RoleName=name)["Role"]
            print(f"[iam] role {name} already exists, reusing")
        else:
            raise
    return role


def create_lambda_role(bucket, detections_table_arn, leaderboard_table_arn,
                        stats_table_arn, sqs_arn, sns_arn):
    role = _get_or_create_role(LAMBDA_ROLE_NAME, "lambda.amazonaws.com")

    iam.attach_role_policy(
        RoleName=LAMBDA_ROLE_NAME,
        PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole",
    )

    inline = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ReadCaptures",
                "Effect": "Allow",
                "Action": ["s3:GetObject"],
                "Resource": f"arn:aws:s3:::{bucket}/*",
            },
            {
                "Sid": "Rekognition",
                "Effect": "Allow",
                "Action": ["rekognition:DetectLabels"],
                "Resource": "*",
            },
            {
                "Sid": "DynamoDBAccess",
                "Effect": "Allow",
                "Action": ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:GetItem"],
                "Resource": [detections_table_arn, leaderboard_table_arn, stats_table_arn],
            },
            {
                "Sid": "Metrics",
                "Effect": "Allow",
                "Action": ["cloudwatch:PutMetricData"],
                "Resource": "*",
            },
            {
                "Sid": "PublishResults",
                "Effect": "Allow",
                "Action": ["sqs:SendMessage"],
                "Resource": sqs_arn,
            },
            {
                "Sid": "Alerts",
                "Effect": "Allow",
                "Action": ["sns:Publish"],
                "Resource": sns_arn,
            },
        ],
    }
    iam.put_role_policy(
        RoleName=LAMBDA_ROLE_NAME,
        PolicyName="WildlifeLambdaInlinePolicy",
        PolicyDocument=json.dumps(inline),
    )
    return role["Arn"]


def create_ec2_role(bucket, detections_table_arn, leaderboard_table_arn,
                     stats_table_arn, sqs_arn):
    role = _get_or_create_role(EC2_ROLE_NAME, "ec2.amazonaws.com")

    # SSM Run Command support -> no SSH needed
    iam.attach_role_policy(
        RoleName=EC2_ROLE_NAME,
        PolicyArn="arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore",
    )

    inline = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "UploadCapturesAndFetchDeployBundle",
                "Effect": "Allow",
                "Action": ["s3:PutObject", "s3:GetObject"],
                "Resource": f"arn:aws:s3:::{bucket}/*",
            },
            {
                "Sid": "ReadResults",
                "Effect": "Allow",
                "Action": ["dynamodb:Query", "dynamodb:Scan", "dynamodb:GetItem"],
                "Resource": [detections_table_arn, leaderboard_table_arn, stats_table_arn],
            },
            {
                "Sid": "PollResults",
                "Effect": "Allow",
                "Action": ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes"],
                "Resource": sqs_arn,
            },
        ],
    }
    iam.put_role_policy(
        RoleName=EC2_ROLE_NAME,
        PolicyName="WildlifeEC2InlinePolicy",
        PolicyDocument=json.dumps(inline),
    )

    try:
        iam.create_instance_profile(InstanceProfileName=EC2_INSTANCE_PROFILE_NAME)
        iam.add_role_to_instance_profile(
            InstanceProfileName=EC2_INSTANCE_PROFILE_NAME, RoleName=EC2_ROLE_NAME
        )
        print(f"[iam] created instance profile {EC2_INSTANCE_PROFILE_NAME}")
        time.sleep(8)  # profile propagation delay
    except ClientError as e:
        if e.response["Error"]["Code"] != "EntityAlreadyExists":
            raise
        print(f"[iam] instance profile {EC2_INSTANCE_PROFILE_NAME} already exists, reusing")

    return role["Arn"]


def delete_role(name, instance_profile=None):
    try:
        if instance_profile:
            try:
                iam.remove_role_from_instance_profile(
                    InstanceProfileName=instance_profile, RoleName=name
                )
                iam.delete_instance_profile(InstanceProfileName=instance_profile)
            except ClientError:
                pass
        for pol in iam.list_attached_role_policies(RoleName=name)["AttachedPolicies"]:
            iam.detach_role_policy(RoleName=name, PolicyArn=pol["PolicyArn"])
        for pol in iam.list_role_policies(RoleName=name)["PolicyNames"]:
            iam.delete_role_policy(RoleName=name, PolicyName=pol)
        iam.delete_role(RoleName=name)
        print(f"[iam] deleted role {name}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchEntity":
            print(f"[iam] could not delete role {name}: {e}")
