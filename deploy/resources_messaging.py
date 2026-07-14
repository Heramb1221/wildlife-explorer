import boto3
from botocore.exceptions import ClientError
from config import REGION, SNS_TOPIC_NAME, SQS_QUEUE_NAME


def create_sns_topic(alert_email=None):
    sns = boto3.client("sns", region_name=REGION)
    topic_arn = sns.create_topic(Name=SNS_TOPIC_NAME)["TopicArn"]
    print(f"[sns] topic ready: {topic_arn}")
    if alert_email:
        sns.subscribe(TopicArn=topic_arn, Protocol="email", Endpoint=alert_email)
        print(f"[sns] subscription request sent to {alert_email} (check inbox to confirm)")
    return topic_arn


def create_sqs_queue():
    sqs = boto3.client("sqs", region_name=REGION)
    try:
        queue_url = sqs.create_queue(
            QueueName=SQS_QUEUE_NAME,
            Attributes={"MessageRetentionPeriod": "3600"},  # 1 hour, this is just a live-results relay
        )["QueueUrl"]
    except sqs.exceptions.QueueNameExists:
        queue_url = sqs.get_queue_url(QueueName=SQS_QUEUE_NAME)["QueueUrl"]

    queue_arn = sqs.get_queue_attributes(
        QueueUrl=queue_url, AttributeNames=["QueueArn"]
    )["Attributes"]["QueueArn"]
    print(f"[sqs] queue ready: {queue_url}")
    return queue_url, queue_arn


def delete_sns_topic(topic_arn):
    sns = boto3.client("sns", region_name=REGION)
    try:
        sns.delete_topic(TopicArn=topic_arn)
        print("[sns] topic deleted")
    except ClientError as e:
        print(f"[sns] could not delete topic: {e}")


def delete_sqs_queue(queue_url):
    sqs = boto3.client("sqs", region_name=REGION)
    try:
        sqs.delete_queue(QueueUrl=queue_url)
        print("[sqs] queue deleted")
    except ClientError as e:
        print(f"[sqs] could not delete queue: {e}")
