import json
import boto3
from botocore.exceptions import ClientError
from config import REGION, METRIC_NAMESPACE, DASHBOARD_NAME, LAMBDA_FUNCTION_NAME


def create_dashboard():
    cw = boto3.client("cloudwatch", region_name=REGION)

    body = {
        "widgets": [
            {
                "type": "metric",
                "x": 0, "y": 0, "width": 12, "height": 6,
                "properties": {
                    "title": "Total detections over time",
                    "region": REGION,
                    "metrics": [[METRIC_NAMESPACE, "TotalDetections", {"stat": "Sum", "period": 300}]],
                    "view": "timeSeries",
                },
            },
            {
                "type": "metric",
                "x": 12, "y": 0, "width": 12, "height": 6,
                "properties": {
                    "title": "Animals detected per image",
                    "region": REGION,
                    "metrics": [[METRIC_NAMESPACE, "AnimalsPerImage", {"stat": "Sum", "period": 300}]],
                    "view": "timeSeries",
                },
            },
            {
                "type": "metric",
                "x": 0, "y": 6, "width": 24, "height": 6,
                "properties": {
                    "title": "Animal detections by species (search metrics)",
                    "region": REGION,
                    "metrics": [
                        [{"expression": f"SEARCH('{{{METRIC_NAMESPACE},Species}} MetricName=\"AnimalDetected\"', 'Sum', 300)",
                          "id": "e1", "period": 300, "label": ""}]
                    ],
                    "view": "timeSeries",
                    "stat": "Sum",
                },
            },
            {
                "type": "metric",
                "x": 0, "y": 12, "width": 12, "height": 6,
                "properties": {
                    "title": "Lambda invocations & errors",
                    "region": REGION,
                    "metrics": [
                        ["AWS/Lambda", "Invocations", "FunctionName", LAMBDA_FUNCTION_NAME, {"stat": "Sum"}],
                        ["AWS/Lambda", "Errors", "FunctionName", LAMBDA_FUNCTION_NAME, {"stat": "Sum"}],
                    ],
                    "view": "timeSeries",
                },
            },
            {
                "type": "metric",
                "x": 12, "y": 12, "width": 12, "height": 6,
                "properties": {
                    "title": "Lambda duration (ms)",
                    "region": REGION,
                    "metrics": [["AWS/Lambda", "Duration", "FunctionName", LAMBDA_FUNCTION_NAME, {"stat": "Average"}]],
                    "view": "timeSeries",
                },
            },
        ]
    }

    cw.put_dashboard(DashboardName=DASHBOARD_NAME, DashboardBody=json.dumps(body))
    print(f"[cloudwatch] dashboard ready: {DASHBOARD_NAME}")
    url = (f"https://{REGION}.console.aws.amazon.com/cloudwatch/home"
           f"?region={REGION}#dashboards:name={DASHBOARD_NAME}")
    print(f"[cloudwatch] view it at: {url}")
    return url


def delete_dashboard():
    cw = boto3.client("cloudwatch", region_name=REGION)
    try:
        cw.delete_dashboards(DashboardNames=[DASHBOARD_NAME])
        print("[cloudwatch] dashboard deleted")
    except ClientError as e:
        print(f"[cloudwatch] could not delete dashboard: {e}")
