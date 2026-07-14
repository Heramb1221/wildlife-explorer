import boto3
import json
from botocore.exceptions import ClientError
from config import REGION, BUCKET_PREFIX, CAPTURE_PREFIX


def get_account_id():
    return boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]


def bucket_name():
    return f"{BUCKET_PREFIX}-{get_account_id()}"


def create_bucket():
    s3 = boto3.client("s3", region_name=REGION)
    name = bucket_name()
    try:
        s3.create_bucket(
            Bucket=name,
            CreateBucketConfiguration={"LocationConstraint": REGION},
        )
        print(f"[s3] created bucket {name}")
    except ClientError as e:
        if e.response["Error"]["Code"] in ("BucketAlreadyOwnedByYou",):
            print(f"[s3] bucket {name} already exists, reusing")
        else:
            raise

    s3.put_public_access_block(
        Bucket=name,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )
    s3.put_bucket_encryption(
        Bucket=name,
        ServerSideEncryptionConfiguration={
            "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
        },
    )
    return name


def wire_lambda_trigger(bucket, lambda_arn, lambda_function_name):
    """Grants S3 permission to invoke the Lambda, then wires the ObjectCreated
    notification, scoped to the captures/ prefix only (so uploading webapp.zip
    to _deploy/ never triggers detection)."""
    lam = boto3.client("lambda", region_name=REGION)
    try:
        lam.add_permission(
            FunctionName=lambda_function_name,
            StatementId="AllowS3Invoke",
            Action="lambda:InvokeFunction",
            Principal="s3.amazonaws.com",
            SourceArn=f"arn:aws:s3:::{bucket}",
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceConflictException":
            raise

    s3 = boto3.client("s3", region_name=REGION)
    s3.put_bucket_notification_configuration(
        Bucket=bucket,
        NotificationConfiguration={
            "LambdaFunctionConfigurations": [
                {
                    "LambdaFunctionArn": lambda_arn,
                    "Events": ["s3:ObjectCreated:*"],
                    "Filter": {
                        "Key": {
                            "FilterRules": [{"Name": "prefix", "Value": CAPTURE_PREFIX}]
                        }
                    },
                }
            ]
        },
    )
    print(f"[s3] wired ObjectCreated({CAPTURE_PREFIX}*) -> {lambda_function_name}")


def empty_bucket(bucket):
    s3 = boto3.resource("s3", region_name=REGION)
    try:
        s3.Bucket(bucket).objects.all().delete()
    except ClientError:
        pass


def delete_bucket(bucket):
    s3 = boto3.client("s3", region_name=REGION)
    empty_bucket(bucket)
    try:
        s3.delete_bucket(Bucket=bucket)
        print(f"[s3] deleted bucket {bucket}")
    except ClientError as e:
        print(f"[s3] could not delete bucket {bucket}: {e}")
