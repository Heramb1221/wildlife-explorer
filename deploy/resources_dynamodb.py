import boto3
import time
from botocore.exceptions import ClientError
from config import REGION, DETECTIONS_TABLE, LEADERBOARD_TABLE, STATS_TABLE


def _create_table(ddb, name, key_name, key_type="S"):
    try:
        ddb.create_table(
            TableName=name,
            KeySchema=[{"AttributeName": key_name, "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": key_name, "AttributeType": key_type}],
            BillingMode="PAY_PER_REQUEST",
        )
        print(f"[dynamodb] creating table {name} ...")
        ddb.get_waiter("table_exists").wait(TableName=name)
        print(f"[dynamodb] table {name} active")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ResourceInUseException":
            print(f"[dynamodb] table {name} already exists, reusing")
        else:
            raise


def create_tables():
    ddb = boto3.client("dynamodb", region_name=REGION)
    _create_table(ddb, DETECTIONS_TABLE, "detection_id")
    _create_table(ddb, LEADERBOARD_TABLE, "species")
    _create_table(ddb, STATS_TABLE, "stat_id")

    # seed the single stats row if missing
    res = boto3.resource("dynamodb", region_name=REGION)
    table = res.Table(STATS_TABLE)
    try:
        table.put_item(
            Item={"stat_id": "global", "total_images": 0, "total_animals": 0},
            ConditionExpression="attribute_not_exists(stat_id)",
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise


def delete_tables():
    ddb = boto3.client("dynamodb", region_name=REGION)
    for name in (DETECTIONS_TABLE, LEADERBOARD_TABLE, STATS_TABLE):
        try:
            ddb.delete_table(TableName=name)
            print(f"[dynamodb] deleted table {name}")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ResourceNotFoundException":
                print(f"[dynamodb] could not delete {name}: {e}")
