import io
import os
import time
import zipfile
import boto3
from botocore.exceptions import ClientError
from config import (
    REGION, LAMBDA_FUNCTION_NAME, LAMBDA_RUNTIME, LAMBDA_TIMEOUT, LAMBDA_MEMORY,
    METRIC_NAMESPACE, MIN_CONFIDENCE,
)

LAMBDA_SRC = os.path.join(os.path.dirname(__file__), "..", "lambda", "lambda_function.py")


def _build_zip_bytes():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(LAMBDA_SRC, arcname="lambda_function.py")
    buf.seek(0)
    return buf.read()


def deploy_lambda(role_arn, detections_table, leaderboard_table, stats_table,
                   queue_url, topic_arn):
    lam = boto3.client("lambda", region_name=REGION)
    zip_bytes = _build_zip_bytes()

    env = {
        "Variables": {
            "DETECTIONS_TABLE": detections_table,
            "LEADERBOARD_TABLE": leaderboard_table,
            "STATS_TABLE": stats_table,
            "QUEUE_URL": queue_url,
            "TOPIC_ARN": topic_arn,
            "METRIC_NAMESPACE": METRIC_NAMESPACE,
            "MIN_CONFIDENCE": str(MIN_CONFIDENCE),
        }
    }

    try:
        resp = lam.create_function(
            FunctionName=LAMBDA_FUNCTION_NAME,
            Runtime=LAMBDA_RUNTIME,
            Role=role_arn,
            Handler="lambda_function.handler",
            Code={"ZipFile": zip_bytes},
            Timeout=LAMBDA_TIMEOUT,
            MemorySize=LAMBDA_MEMORY,
            Environment=env,
            Publish=True,
        )
        print(f"[lambda] created function {LAMBDA_FUNCTION_NAME}")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ResourceConflictException":
            lam.update_function_code(FunctionName=LAMBDA_FUNCTION_NAME, ZipFile=zip_bytes)
            time.sleep(3)
            lam.update_function_configuration(
                FunctionName=LAMBDA_FUNCTION_NAME, Environment=env, Timeout=LAMBDA_TIMEOUT,
                MemorySize=LAMBDA_MEMORY,
            )
            resp = lam.get_function(FunctionName=LAMBDA_FUNCTION_NAME)["Configuration"]
            print(f"[lambda] updated existing function {LAMBDA_FUNCTION_NAME}")
        else:
            raise

    lam.get_waiter("function_active_v2").wait(FunctionName=LAMBDA_FUNCTION_NAME)
    return resp["FunctionArn"]


def delete_lambda():
    lam = boto3.client("lambda", region_name=REGION)
    try:
        lam.delete_function(FunctionName=LAMBDA_FUNCTION_NAME)
        print(f"[lambda] deleted function {LAMBDA_FUNCTION_NAME}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceNotFoundException":
            print(f"[lambda] could not delete function: {e}")
