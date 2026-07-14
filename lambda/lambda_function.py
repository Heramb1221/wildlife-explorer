"""
WildlifeAnimalDetector
Triggered by S3 ObjectCreated events under captures/*.

For each uploaded photo:
  1. Calls Rekognition DetectLabels
  2. Keeps only labels that are animals (anything with "Animal" as a parent
     category, e.g. Lion, Elephant, Bird -- not the generic "Animal" label itself)
  3. Logs every detection to WildlifeDetections
  4. Bumps the running count for that species in WildlifeLeaderboard
  5. Bumps global counters in WildlifeStats
  6. Emits CloudWatch custom metrics (so CloudWatch shows the same picture the
     website does)
  7. Drops a summary message on SQS for the Flask app to pick up immediately
  8. Publishes an SNS alert the first time a species is ever seen
"""

import base64
import json
import os
import time
import uuid
from decimal import Decimal

import boto3

REGION = os.environ.get("AWS_REGION", "ap-south-1")
DETECTIONS_TABLE = os.environ["DETECTIONS_TABLE"]
LEADERBOARD_TABLE = os.environ["LEADERBOARD_TABLE"]
STATS_TABLE = os.environ["STATS_TABLE"]
QUEUE_URL = os.environ["QUEUE_URL"]
TOPIC_ARN = os.environ["TOPIC_ARN"]
METRIC_NAMESPACE = os.environ.get("METRIC_NAMESPACE", "WildlifeExplorer/Detections")
MIN_CONFIDENCE = float(os.environ.get("MIN_CONFIDENCE", "70"))

rekognition = boto3.client("rekognition", region_name=REGION)
dynamodb = boto3.resource("dynamodb", region_name=REGION)
cloudwatch = boto3.client("cloudwatch", region_name=REGION)
sqs = boto3.client("sqs", region_name=REGION)
sns = boto3.client("sns", region_name=REGION)

detections_table = dynamodb.Table(DETECTIONS_TABLE)
leaderboard_table = dynamodb.Table(LEADERBOARD_TABLE)
stats_table = dynamodb.Table(STATS_TABLE)


def is_animal_label(label):
    if label["Name"] == "Animal":
        return False  # too generic to log as a "species"
    parent_names = {p["Name"] for p in label.get("Parents", [])}
    return "Animal" in parent_names


def handler(event, context):
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = record["s3"]["object"]["key"]
        process_image(bucket, key)
    return {"statusCode": 200}


def process_image(bucket, key):
    response = rekognition.detect_labels(
        Image={"S3Object": {"Bucket": bucket, "Name": key}},
        MaxLabels=25,
        MinConfidence=MIN_CONFIDENCE,
    )
    labels = response.get("Labels", [])
    animal_labels = [l for l in labels if is_animal_label(l)]

    timestamp = int(time.time())
    detections = []
    total_animals_in_image = 0
    new_species_seen = []

    for label in animal_labels:
        species = label["Name"]
        confidence = Decimal(str(round(label["Confidence"], 2)))
        instances = label.get("Instances", [])
        instance_count = max(len(instances), 1)  # some labels have no bounding boxes
        total_animals_in_image += instance_count

        detection_id = str(uuid.uuid4())
        detections_table.put_item(Item={
            "detection_id": detection_id,
            "timestamp": timestamp,
            "image_key": key,
            "species": species,
            "confidence": confidence,
            "instance_count": instance_count,
        })

        existing = leaderboard_table.get_item(Key={"species": species}).get("Item")
        if not existing:
            new_species_seen.append(species)

        leaderboard_table.update_item(
            Key={"species": species},
            UpdateExpression=(
                "ADD total_count :inc "
                "SET last_seen = :ts, "
                "max_confidence = if_not_exists(max_confidence, :zero)"
            ),
            ExpressionAttributeValues={":inc": instance_count, ":ts": timestamp, ":zero": Decimal("0")},
        )
        # keep max_confidence accurate in a second pass (avoids clobbering with ADD)
        current = leaderboard_table.get_item(Key={"species": species})["Item"]
        if confidence > current.get("max_confidence", Decimal("0")):
            leaderboard_table.update_item(
                Key={"species": species},
                UpdateExpression="SET max_confidence = :c",
                ExpressionAttributeValues={":c": confidence},
            )

        cloudwatch.put_metric_data(
            Namespace=METRIC_NAMESPACE,
            MetricData=[{
                "MetricName": "AnimalDetected",
                "Dimensions": [{"Name": "Species", "Value": species}],
                "Value": instance_count,
                "Unit": "Count",
            }],
        )

        detections.append({
            "species": species,
            "confidence": float(confidence),
            "count": instance_count,
        })

    stats_table.update_item(
        Key={"stat_id": "global"},
        UpdateExpression="ADD total_images :one, total_animals :n",
        ExpressionAttributeValues={":one": 1, ":n": total_animals_in_image},
    )

    cloudwatch.put_metric_data(
        Namespace=METRIC_NAMESPACE,
        MetricData=[
            {"MetricName": "TotalDetections", "Value": 1, "Unit": "Count"},
            {"MetricName": "AnimalsPerImage", "Value": total_animals_in_image, "Unit": "Count"},
        ],
    )

    result = {
        "image_key": key,
        "timestamp": timestamp,
        "detections": detections,
        "total_animals_in_image": total_animals_in_image,
        "has_animals": len(detections) > 0,
    }
    sqs.send_message(QueueUrl=QUEUE_URL, MessageBody=json.dumps(result))

    for species in new_species_seen:
        sns.publish(
            TopicArn=TOPIC_ARN,
            Subject="Wildlife Explorer: new species spotted",
            Message=f"A new species was just logged for the first time: {species}\nImage: {key}",
        )

    print(json.dumps({"processed": key, "result": result}))
    return result
