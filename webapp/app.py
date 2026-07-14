"""
Wildlife Explorer web app.

Runs on the EC2 instance. Talks to AWS only through boto3 (the instance role
grants exactly what's needed: put images in S3, read the DynamoDB tables,
poll the results queue). Rekognition/DynamoDB writes happen entirely inside
the Lambda function - this app never touches Rekognition directly.
"""

import base64
import json
import os
import threading
import time
import uuid
from decimal import Decimal

import boto3
from flask import Flask, jsonify, render_template, request

REGION = os.environ.get("AWS_REGION", "ap-south-1")
BUCKET = os.environ["WILDLIFE_BUCKET"]
CAPTURE_PREFIX = os.environ.get("CAPTURE_PREFIX", "captures/")
DETECTIONS_TABLE = os.environ["DETECTIONS_TABLE"]
LEADERBOARD_TABLE = os.environ["LEADERBOARD_TABLE"]
STATS_TABLE = os.environ["STATS_TABLE"]
QUEUE_URL = os.environ["QUEUE_URL"]

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10MB raw request body (base64 inflates ~33%)

s3 = boto3.client("s3", region_name=REGION)
sqs = boto3.client("sqs", region_name=REGION)
dynamodb = boto3.resource("dynamodb", region_name=REGION)
leaderboard_table = dynamodb.Table(LEADERBOARD_TABLE)
detections_table = dynamodb.Table(DETECTIONS_TABLE)
stats_table = dynamodb.Table(STATS_TABLE)

# in-memory cache, refreshed by the SQS poller thread below.
# Flask on a single t2.micro instance -> one process, so a plain dict + lock is enough.
_lock = threading.Lock()
_state = {
    "latest_result": None,   # most recent processed capture
    "pending": {},            # image_key -> True, while we wait for Lambda to finish
}


def _decimal_to_native(obj):
    if isinstance(obj, list):
        return [_decimal_to_native(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _decimal_to_native(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        return float(obj) if obj % 1 else int(obj)
    return obj


def sqs_poller():
    """Long-polls the results queue so the site reflects a capture within
    ~1-2 seconds of Rekognition finishing, without hammering DynamoDB."""
    while True:
        try:
            resp = sqs.receive_message(
                QueueUrl=QUEUE_URL, MaxNumberOfMessages=5, WaitTimeSeconds=15
            )
            for msg in resp.get("Messages", []):
                body = json.loads(msg["Body"])
                with _lock:
                    _state["latest_result"] = body
                    _state["pending"].pop(body.get("image_key"), None)
                sqs.delete_message(QueueUrl=QUEUE_URL, ReceiptHandle=msg["ReceiptHandle"])
        except Exception as exc:  # keep the poller alive no matter what
            print(f"[sqs_poller] error: {exc}")
            time.sleep(5)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/capture", methods=["POST"])
def capture():
    """Accepts a base64 JPEG/PNG (from the camera capture or the file-upload
    control), uploads it to S3 under captures/, which is what fires the
    Lambda -> Rekognition pipeline. Both entry points share this one endpoint."""
    data = request.get_json(force=True, silent=True) or {}
    image_data_url = data.get("image", "")
    if "," not in image_data_url:
        return jsonify({"error": "no image data"}), 400

    header, encoded = image_data_url.split(",", 1)
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except Exception:
        return jsonify({"error": "could not decode image data"}), 400

    if not image_bytes:
        return jsonify({"error": "empty image"}), 400

    content_type = "image/png" if "image/png" in header else "image/jpeg"
    ext = "png" if content_type == "image/png" else "jpg"

    key = f"{CAPTURE_PREFIX}{uuid.uuid4()}.{ext}"
    s3.put_object(Bucket=BUCKET, Key=key, Body=image_bytes, ContentType=content_type)

    with _lock:
        _state["pending"][key] = True

    return jsonify({"status": "uploaded", "image_key": key})


@app.errorhandler(413)
def too_large(_e):
    return jsonify({"error": "image too large (max 10MB)"}), 413


@app.route("/api/latest")
def latest():
    """Frontend polls this after a capture to see if Rekognition has finished."""
    with _lock:
        result = _state["latest_result"]
        pending = bool(_state["pending"])
    return jsonify({"result": result, "pending": pending})


@app.route("/api/leaderboard")
def leaderboard():
    """Top 5 most-frequently-detected species, all time."""
    items = leaderboard_table.scan().get("Items", [])
    items = _decimal_to_native(items)
    items.sort(key=lambda i: i.get("total_count", 0), reverse=True)
    return jsonify({"leaderboard": items[:5]})


@app.route("/api/stats")
def stats():
    item = stats_table.get_item(Key={"stat_id": "global"}).get("Item", {})
    return jsonify(_decimal_to_native(item))


@app.route("/api/recent")
def recent():
    """Last 12 logged detections, newest first, for the field-log feed."""
    resp = detections_table.scan(Limit=200)
    items = _decimal_to_native(resp.get("Items", []))
    items.sort(key=lambda i: i.get("timestamp", 0), reverse=True)
    return jsonify({"recent": items[:12]})


if __name__ == "__main__":
    threading.Thread(target=sqs_poller, daemon=True).start()
    # ssl_context='adhoc' gives a self-signed cert so the browser treats this
    # as a secure context -> getUserMedia (camera access) will actually work.
    # Browsers will show an untrusted-certificate warning once; that's expected.
    app.run(host="0.0.0.0", port=int(os.environ.get("FLASK_PORT", 5000)), ssl_context="adhoc")
