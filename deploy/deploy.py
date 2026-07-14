#!/usr/bin/env python3
"""
Wildlife Explorer - AWS deployment CLI

Usage:
    python deploy.py deploy                 # provisions everything, ap-south-1
    python deploy.py deploy --alert-email you@example.com
    python deploy.py status                 # prints URLs + resource state
    python deploy.py redeploy-webapp         # push local webapp/ changes to EC2
    python deploy.py cleanup                 # tears down every resource created

Requires AWS credentials with permission to create S3 / DynamoDB / IAM / Lambda /
SNS / SQS / EC2 / CloudWatch resources, and Rekognition access enabled in ap-south-1.
"""

import argparse
import sys

import boto3
import config
import resources_cloudwatch as cw
import resources_dynamodb as ddb
import resources_ec2 as ec2mod
import resources_iam as iammod
import resources_lambda as lambdamod
import resources_messaging as msg
import resources_s3 as s3mod
from state import load_state, save_state, update_state


def cmd_deploy(args):
    print(f"=== Deploying Wildlife Explorer to {config.REGION} ===\n")
    state = load_state()

    account_id = s3mod.get_account_id()
    bucket = s3mod.create_bucket()
    ddb.create_tables()

    detections_arn = f"arn:aws:dynamodb:{config.REGION}:{account_id}:table/{config.DETECTIONS_TABLE}"
    leaderboard_arn = f"arn:aws:dynamodb:{config.REGION}:{account_id}:table/{config.LEADERBOARD_TABLE}"
    stats_arn = f"arn:aws:dynamodb:{config.REGION}:{account_id}:table/{config.STATS_TABLE}"

    topic_arn = msg.create_sns_topic(alert_email=args.alert_email)
    queue_url, queue_arn = msg.create_sqs_queue()

    lambda_role_arn = iammod.create_lambda_role(
        bucket, detections_arn, leaderboard_arn, stats_arn, queue_arn, topic_arn
    )
    ec2_role_arn = iammod.create_ec2_role(
        bucket, detections_arn, leaderboard_arn, stats_arn, queue_arn
    )

    lambda_arn = lambdamod.deploy_lambda(
        lambda_role_arn, config.DETECTIONS_TABLE, config.LEADERBOARD_TABLE,
        config.STATS_TABLE, queue_url, topic_arn,
    )
    s3mod.wire_lambda_trigger(bucket, lambda_arn, config.LAMBDA_FUNCTION_NAME)

    dashboard_url = cw.create_dashboard()

    ec2mod.upload_webapp_bundle(bucket)

    existing_instance_id = state.get("instance_id")
    if existing_instance_id and ec2mod.instance_is_running(existing_instance_id):
        print(f"[ec2] instance {existing_instance_id} already exists - reusing it "
              "(ensuring security group + webapp are up to date)")
        ec2mod.ensure_security_group_open()
        ec2mod.deploy_webapp(
            existing_instance_id, bucket, config.DETECTIONS_TABLE,
            config.LEADERBOARD_TABLE, config.STATS_TABLE, queue_url,
        )
        instance_id = existing_instance_id
        public_ip = ec2mod.get_public_ip(instance_id)
    else:
        instance_id, public_ip = ec2mod.launch_instance(
            bucket, config.DETECTIONS_TABLE, config.LEADERBOARD_TABLE,
            config.STATS_TABLE, queue_url,
        )

    update_state(
        region=config.REGION,
        account_id=account_id,
        bucket=bucket,
        topic_arn=topic_arn,
        queue_url=queue_url,
        queue_arn=queue_arn,
        lambda_arn=lambda_arn,
        instance_id=instance_id,
        public_ip=public_ip,
        dashboard_url=dashboard_url,
    )

    print("\n=== Deployment complete ===")
    print(f"Website:   https://{public_ip}:{config.FLASK_PORT}")
    print("           (self-signed cert -> click through the browser warning once;")
    print("            HTTPS is required for camera access)")
    print(f"Dashboard: {dashboard_url}")
    print("\nGive the instance ~15-20 seconds after this script exits for the Flask")
    print("service to finish its first boot before you load the page.")


def cmd_status(args):
    state = load_state()
    if not state:
        print("No deployment found. Run `python deploy.py deploy` first.")
        return
    print(f"Region:     {state.get('region')}")
    print(f"Bucket:     {state.get('bucket')}")
    print(f"Lambda:     {state.get('lambda_arn')}")
    print(f"Queue:      {state.get('queue_url')}")
    print(f"SNS Topic:  {state.get('topic_arn')}")
    print(f"Instance:   {state.get('instance_id')}")
    print(f"Website:    https://{state.get('public_ip')}:{config.FLASK_PORT}")
    print(f"Dashboard:  {state.get('dashboard_url')}")


def cmd_redeploy_webapp(args):
    state = load_state()
    if not state.get("instance_id"):
        print("No EC2 instance in state - run `deploy` first.")
        sys.exit(1)
    ec2mod.redeploy_webapp_only(
        state["instance_id"], state["bucket"], config.DETECTIONS_TABLE,
        config.LEADERBOARD_TABLE, config.STATS_TABLE, state["queue_url"],
    )
    print("Redeployed. Refresh the website in a few seconds.")


def cmd_cleanup(args):
    state = load_state()
    if not state:
        print("Nothing to clean up.")
        return

    print("=== Tearing down Wildlife Explorer ===")

    if state.get("instance_id"):
        ec2mod.terminate_instance(state["instance_id"])
        boto3.client("ec2", region_name=config.REGION).get_waiter(
            "instance_terminated"
        ).wait(InstanceIds=[state["instance_id"]])
    ec2mod.delete_security_group()

    cw.delete_dashboard()
    lambdamod.delete_lambda()

    if state.get("bucket"):
        s3mod.delete_bucket(state["bucket"])

    ddb.delete_tables()

    if state.get("queue_url"):
        msg.delete_sqs_queue(state["queue_url"])
    if state.get("topic_arn"):
        msg.delete_sns_topic(state["topic_arn"])

    iammod.delete_role(config.LAMBDA_ROLE_NAME)
    iammod.delete_role(config.EC2_ROLE_NAME, instance_profile=config.EC2_INSTANCE_PROFILE_NAME)

    save_state({})
    print("=== Cleanup complete - all resources removed ===")


def main():
    parser = argparse.ArgumentParser(description="Wildlife Explorer AWS deployment CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_deploy = sub.add_parser("deploy", help="Provision every AWS resource and launch the site")
    p_deploy.add_argument("--alert-email", default=None, help="Email for new-species SNS alerts")
    p_deploy.set_defaults(func=cmd_deploy)

    p_status = sub.add_parser("status", help="Show current deployment state")
    p_status.set_defaults(func=cmd_status)

    p_redeploy = sub.add_parser("redeploy-webapp", help="Push local webapp/ changes to the running instance")
    p_redeploy.set_defaults(func=cmd_redeploy_webapp)

    p_cleanup = sub.add_parser("cleanup", help="Delete every resource this project created")
    p_cleanup.set_defaults(func=cmd_cleanup)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
