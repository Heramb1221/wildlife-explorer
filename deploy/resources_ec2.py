import io
import os
import time
import zipfile
import boto3
from botocore.exceptions import ClientError
from config import (
    REGION, EC2_INSTANCE_TYPE, EC2_SG_NAME, EC2_INSTANCE_PROFILE_NAME,
    FLASK_PORT, AMI_SSM_PARAM, AMI_SSM_PARAM_ARM64, DEPLOY_PREFIX, CAPTURE_PREFIX,
)

WEBAPP_DIR = os.path.join(os.path.dirname(__file__), "..", "webapp")


def instance_is_running(instance_id):
    ec2 = boto3.client("ec2", region_name=REGION)
    try:
        resp = ec2.describe_instances(InstanceIds=[instance_id])
        state = resp["Reservations"][0]["Instances"][0]["State"]["Name"]
        return state in ("running", "pending")
    except ClientError:
        return False


def get_public_ip(instance_id):
    ec2 = boto3.client("ec2", region_name=REGION)
    resp = ec2.describe_instances(InstanceIds=[instance_id])
    return resp["Reservations"][0]["Instances"][0].get("PublicIpAddress")


def ensure_security_group_open():
    """Idempotently make sure FLASK_PORT is open on the security group, useful
    when the port changes (e.g. 5000 -> 443) after the SG already exists."""
    vpc_id, _ = _default_vpc_subnet()
    _get_or_create_security_group(vpc_id)


def _zip_webapp():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, files in os.walk(WEBAPP_DIR):
            for f in files:
                full = os.path.join(root, f)
                arcname = os.path.relpath(full, WEBAPP_DIR)
                z.write(full, arcname=arcname)
    buf.seek(0)
    return buf.read()


def upload_webapp_bundle(bucket):
    s3 = boto3.client("s3", region_name=REGION)
    zip_bytes = _zip_webapp()
    key = f"{DEPLOY_PREFIX}webapp.zip"
    s3.put_object(Bucket=bucket, Key=key, Body=zip_bytes)
    print(f"[ec2] uploaded webapp bundle to s3://{bucket}/{key}")
    return key


def _default_vpc_subnet():
    ec2 = boto3.client("ec2", region_name=REGION)
    vpcs = ec2.describe_vpcs(Filters=[{"Name": "is-default", "Values": ["true"]}])["Vpcs"]
    if not vpcs:
        raise RuntimeError("No default VPC found in ap-south-1 - create one or a subnet manually.")
    vpc_id = vpcs[0]["VpcId"]
    subnets = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}])["Subnets"]
    return vpc_id, subnets[0]["SubnetId"]


def _get_or_create_security_group(vpc_id):
    ec2 = boto3.client("ec2", region_name=REGION)
    existing = ec2.describe_security_groups(
        Filters=[{"Name": "group-name", "Values": [EC2_SG_NAME]}, {"Name": "vpc-id", "Values": [vpc_id]}]
    )["SecurityGroups"]

    if existing:
        sg_id = existing[0]["GroupId"]
        already_open = any(
            p.get("FromPort") == FLASK_PORT and p.get("ToPort") == FLASK_PORT
            for p in existing[0].get("IpPermissions", [])
        )
        if not already_open:
            ec2.authorize_security_group_ingress(
                GroupId=sg_id,
                IpPermissions=[{
                    "IpProtocol": "tcp", "FromPort": FLASK_PORT, "ToPort": FLASK_PORT,
                    "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "Wildlife Explorer web app"}],
                }],
            )
            print(f"[ec2] security group {EC2_SG_NAME} ({sg_id}) existed but lacked port "
                  f"{FLASK_PORT} - added it")
        return sg_id

    sg = ec2.create_security_group(
        GroupName=EC2_SG_NAME, Description="Wildlife Explorer Flask app", VpcId=vpc_id
    )
    sg_id = sg["GroupId"]
    ec2.authorize_security_group_ingress(
        GroupId=sg_id,
        IpPermissions=[{
            "IpProtocol": "tcp", "FromPort": FLASK_PORT, "ToPort": FLASK_PORT,
            "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "Wildlife Explorer web app"}],
        }],
    )
    print(f"[ec2] created security group {EC2_SG_NAME} ({sg_id}), opened port {FLASK_PORT}")
    return sg_id


def _latest_al2023_ami(arm64=False):
    ssm = boto3.client("ssm", region_name=REGION)
    param = AMI_SSM_PARAM_ARM64 if arm64 else AMI_SSM_PARAM
    return ssm.get_parameter(Name=param)["Parameter"]["Value"]


def _pick_free_tier_instance_type():
    """AWS's free-tier-eligible instance type varies by account (older accounts
    get t2.micro, most accounts created since ~2023 get t3.micro or t4g.micro
    instead). Ask the account what it's actually eligible for rather than
    hardcoding one and hitting InvalidParameterCombination."""
    ec2 = boto3.client("ec2", region_name=REGION)
    eligible = []
    paginator = ec2.get_paginator("describe_instance_types")
    for page in paginator.paginate(Filters=[{"Name": "free-tier-eligible", "Values": ["true"]}]):
        eligible.extend(t["InstanceType"] for t in page["InstanceTypes"])

    if not eligible:
        print(f"[ec2] no free-tier-eligible types reported, falling back to {EC2_INSTANCE_TYPE}")
        return EC2_INSTANCE_TYPE

    # prefer x86_64 micro types (webapp/pip wheels are simplest there); t4g is
    # ARM (Graviton) and still works fine if it's the only option offered.
    preferred_order = ["t3.micro", "t2.micro", "t3a.micro", "t4g.micro"]
    for pref in preferred_order:
        if pref in eligible:
            print(f"[ec2] using free-tier-eligible instance type: {pref}")
            return pref

    chosen = eligible[0]
    print(f"[ec2] using free-tier-eligible instance type: {chosen}")
    return chosen


def launch_instance(bucket, detections_table, leaderboard_table, stats_table, queue_url):
    ec2 = boto3.client("ec2", region_name=REGION)
    vpc_id, subnet_id = _default_vpc_subnet()
    sg_id = _get_or_create_security_group(vpc_id)
    instance_type = _pick_free_tier_instance_type()
    is_arm = instance_type.startswith("t4g")
    ami_id = _latest_al2023_ami(arm64=is_arm)

    resp = ec2.run_instances(
        ImageId=ami_id,
        InstanceType=instance_type,
        MinCount=1, MaxCount=1,
        SubnetId=subnet_id,
        SecurityGroupIds=[sg_id],
        IamInstanceProfile={"Name": EC2_INSTANCE_PROFILE_NAME},
        TagSpecifications=[{
            "ResourceType": "instance",
            "Tags": [{"Key": "Name", "Value": "wildlife-explorer-webapp"}],
        }],
        # Wait for SSM agent (bundled with AL2023) rather than doing setup here -
        # keeps all app-deploy logic in one place (deploy_webapp below) and SSH-free.
    )
    instance_id = resp["Instances"][0]["InstanceId"]
    print(f"[ec2] launched instance {instance_id}, waiting for it to enter 'running' state...")
    ec2.get_waiter("instance_running").wait(InstanceIds=[instance_id])

    public_ip = ec2.describe_instances(InstanceIds=[instance_id])["Reservations"][0]["Instances"][0].get("PublicIpAddress")
    print(f"[ec2] instance running at {public_ip}")

    _wait_for_ssm(instance_id)
    deploy_webapp(instance_id, bucket, detections_table, leaderboard_table, stats_table, queue_url)

    return instance_id, public_ip


def _wait_for_ssm(instance_id, timeout=300):
    ssm = boto3.client("ssm", region_name=REGION)
    print("[ec2] waiting for SSM agent to check in...")
    start = time.time()
    while time.time() - start < timeout:
        info = ssm.describe_instance_information(
            Filters=[{"Key": "InstanceIds", "Values": [instance_id]}]
        )["InstanceInformationList"]
        if info and info[0]["PingStatus"] == "Online":
            print("[ec2] SSM agent online")
            return
        time.sleep(10)
    raise TimeoutError("SSM agent never came online - check the instance role/network.")


def _run_ssm_command(instance_id, commands, timeout=600):
    ssm = boto3.client("ssm", region_name=REGION)
    cmd_id = ssm.send_command(
        InstanceIds=[instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": commands},
        TimeoutSeconds=timeout,
    )["Command"]["CommandId"]

    waiter_ok = False
    start = time.time()
    while time.time() - start < timeout:
        time.sleep(5)
        inv = ssm.get_command_invocation(CommandId=cmd_id, InstanceId=instance_id)
        if inv["Status"] in ("Success", "Failed", "Cancelled", "TimedOut"):
            waiter_ok = inv["Status"] == "Success"
            if not waiter_ok:
                print("[ec2] SSM command output (stdout):\n", inv.get("StandardOutputContent", ""))
                print("[ec2] SSM command output (stderr):\n", inv.get("StandardErrorContent", ""))
            return waiter_ok
    raise TimeoutError("SSM command timed out")


def deploy_webapp(instance_id, bucket, detections_table, leaderboard_table, stats_table, queue_url):
    # NOTE: systemd's EnvironmentFile format is plain KEY=VALUE per line -
    # no "export" keyword. Lines it can't parse are silently skipped, which
    # previously meant Flask started with none of its env vars and crash-looped.
    env_lines = (
        f"AWS_REGION={REGION}\n"
        f"WILDLIFE_BUCKET={bucket}\n"
        f"CAPTURE_PREFIX={CAPTURE_PREFIX}\n"
        f"DETECTIONS_TABLE={detections_table}\n"
        f"LEADERBOARD_TABLE={leaderboard_table}\n"
        f"STATS_TABLE={stats_table}\n"
        f"QUEUE_URL={queue_url}\n"
        f"FLASK_PORT={FLASK_PORT}\n"
    )

    env_file_write = "cat > /opt/wildlife/wildlife.env << 'EOF'\n" + env_lines + "EOF\n"

    commands = [
        "set -e",
        "sudo dnf install -y python3-pip unzip",
        "sudo mkdir -p /opt/wildlife",
        f"aws s3 cp s3://{bucket}/{DEPLOY_PREFIX}webapp.zip /opt/wildlife/webapp.zip --region {REGION}",
        "cd /opt/wildlife && sudo unzip -o webapp.zip -d /opt/wildlife/app",
        "cd /opt/wildlife/app && sudo pip3 install -r requirements.txt",
        f"sudo bash -c \"{env_file_write}\"",
        # systemd unit so the app survives reboots / crashes
        "sudo bash -c \"cat > /etc/systemd/system/wildlife.service << 'EOF'\n"
        "[Unit]\nDescription=Wildlife Explorer Flask app\nAfter=network.target\n\n"
        "[Service]\nType=simple\nWorkingDirectory=/opt/wildlife/app\n"
        "EnvironmentFile=/opt/wildlife/wildlife.env\n"
        "ExecStart=/usr/bin/python3 /opt/wildlife/app/app.py\nRestart=always\nUser=root\n\n"
        "[Install]\nWantedBy=multi-user.target\nEOF\"",
        "sudo systemctl daemon-reload",
        "sudo systemctl enable wildlife",
        "sudo systemctl restart wildlife",
        # `systemctl restart` returns immediately - it doesn't tell us if the
        # process then crashed. Give it a moment and actually check.
        "sleep 5",
        "sudo systemctl is-active wildlife || (sudo journalctl -u wildlife -n 60 --no-pager; exit 1)",
        f"curl -sk --max-time 5 https://localhost:{FLASK_PORT}/ > /dev/null "
        f"|| (sudo journalctl -u wildlife -n 60 --no-pager; exit 1)",
    ]

    ok = _run_ssm_command(instance_id, commands)
    if ok:
        print("[ec2] webapp deployed, verified running, and listening on port "
              f"{FLASK_PORT} (systemd service: wildlife.service)")
    else:
        raise RuntimeError(
            "Webapp deployment via SSM failed, or the service crashed right after "
            "starting - see the journalctl output printed above for the real error."
        )


def redeploy_webapp_only(instance_id, bucket, detections_table, leaderboard_table, stats_table, queue_url):
    """Use this after editing webapp/ locally to push the new bundle + restart,
    without recreating the EC2 instance."""
    upload_webapp_bundle(bucket)
    deploy_webapp(instance_id, bucket, detections_table, leaderboard_table, stats_table, queue_url)


def terminate_instance(instance_id):
    ec2 = boto3.client("ec2", region_name=REGION)
    try:
        ec2.terminate_instances(InstanceIds=[instance_id])
        print(f"[ec2] terminating instance {instance_id}")
    except ClientError as e:
        print(f"[ec2] could not terminate instance: {e}")


def delete_security_group():
    ec2 = boto3.client("ec2", region_name=REGION)
    try:
        vpc_id, _ = _default_vpc_subnet()
        existing = ec2.describe_security_groups(
            Filters=[{"Name": "group-name", "Values": [EC2_SG_NAME]}, {"Name": "vpc-id", "Values": [vpc_id]}]
        )["SecurityGroups"]
        for sg in existing:
            ec2.delete_security_group(GroupId=sg["GroupId"])
            print(f"[ec2] deleted security group {sg['GroupId']}")
    except ClientError as e:
        print(f"[ec2] could not delete security group (may still be attached): {e}")
