# Wildlife Explorer

A camera-trap style web app: open your laptop camera, capture a photo,
and AWS Rekognition identifies any animals in it. Every sighting is logged
to DynamoDB, tallied into a live top-5 leaderboard, and mirrored into
CloudWatch as custom metrics.

## Architecture

```
Browser (camera)
      │  POST /api/capture (base64 JPEG)
      ▼
Flask on EC2 (t2.micro) ──put_object──▶ S3 (captures/*.jpg)
      ▲                                      │ ObjectCreated event
      │ poll /api/latest, /api/leaderboard,  ▼
      │ /api/stats                     Lambda (WildlifeAnimalDetector)
      │                                      │
      │                          ┌───────────┼───────────────┬─────────────┐
      │                          ▼           ▼               ▼             ▼
      │                    Rekognition  DynamoDB         CloudWatch      SNS
      │                    DetectLabels (Detections,      PutMetricData  (new-species
      │                                  Leaderboard,                     alert email)
      │                                  Stats tables)
      │                          │
      └──────── SQS (WildlifeResultsQueue) ◀──── send_message after processing
```

- **S3** stores every captured frame (`captures/`) and the zipped webapp
  bundle (`_deploy/`) the EC2 instance pulls on boot.
- **Lambda** is the only thing that talks to Rekognition. It filters
  Rekognition's labels down to real animals (anything under the "Animal"
  parent category), logs each detection, updates a running per-species
  count, and drops a summary on SQS.
- **DynamoDB** has three on-demand tables: `WildlifeDetections` (full log),
  `WildlifeLeaderboard` (species → running count, used for the top-5), and
  `WildlifeStats` (global image/animal counters).
- **SQS** decouples the website from Lambda: Flask long-polls the queue in a
  background thread so a capture shows a result within ~1-2 seconds instead
  of the site having to poll DynamoDB constantly.
- **SNS** sends an email the first time a brand-new species is ever logged
  (optional, pass `--alert-email` at deploy time).
- **CloudWatch** gets a custom metric namespace (`WildlifeExplorer/Detections`)
  plus a dashboard showing total detections, animals-per-image, per-species
  volume, and Lambda health - the same picture the website shows.
- **EC2** (t2.micro) runs the Flask app as a systemd service. It's reached
  entirely through **SSM Run Command** - no SSH key, no open port 22.

## Prerequisites

- An AWS account with Rekognition available in `ap-south-1`
- AWS credentials configured locally (`aws configure`) with permissions to
  create S3/DynamoDB/IAM/Lambda/SNS/SQS/EC2/CloudWatch resources
- Python 3.9+ locally, with `pip install -r deploy/requirements.txt`
- A default VPC in `ap-south-1` (nearly all accounts have one; if yours
  doesn't, create one first)

## Deploy

```bash
cd deploy
pip install -r requirements.txt
python deploy.py deploy
# or, to get an email the first time each new species is spotted:
python deploy.py deploy --alert-email you@example.com
```

This takes 5-10 minutes (most of it is EC2 boot + SSM agent check-in). At
the end it prints your website URL and CloudWatch dashboard URL.

```bash
python deploy.py status            # reprint URLs / resource IDs any time
python deploy.py redeploy-webapp   # after editing webapp/, push + restart without recreating EC2
python deploy.py cleanup           # delete every resource this created
```

State is tracked in `deploy/wildlife_state.json` - don't delete it between
`deploy` and `cleanup`, or cleanup won't know what to remove.

## Using the site

1. Open `https://<public-ip>:5000` (note **https**, not http).
2. The browser will warn about a self-signed certificate — this is expected
   (Flask's `ssl_context='adhoc'` generates one on the fly so the camera API
   is allowed to run at all; browsers require a secure context for camera
   access). Click through the warning to proceed.
3. Click **Open Camera**, allow camera permissions, then **Capture Specimen**.
4. Within a couple of seconds you'll see: the species detected, how many
   animals were in that frame (if more than one), the specimen card added to
   the Recent Sightings feed, and the top-5 leaderboard update.
5. Check the CloudWatch dashboard link from `status` for the same data as
   graphs.

## Free-tier notes

- **EC2 t2.micro**: 750 hrs/month free for 12 months on a new account. Stop
  or terminate it when you're done for the day if you're not on free tier.
- **Lambda**: 1M free requests + 400,000 GB-seconds/month, always-free.
- **DynamoDB**: on-demand billing, 25 GB storage always-free — this project
  will use a tiny fraction of that.
- **Rekognition**: 5,000 images/month free for the first 12 months, then
  billed per image — this is usually the first thing to watch if you demo
  a lot.
- **S3 / SNS / SQS / CloudWatch**: all comfortably inside free-tier limits
  for a project like this.

Run `python deploy.py cleanup` when you're done to avoid any ongoing charges.

## Project layout

```
wildlife-explorer/
├── deploy/                  # boto3 automation CLI (deploy / status / cleanup)
│   ├── config.py
│   ├── deploy.py            # entry point
│   ├── resources_s3.py
│   ├── resources_dynamodb.py
│   ├── resources_iam.py
│   ├── resources_messaging.py   # SNS + SQS
│   ├── resources_lambda.py
│   ├── resources_cloudwatch.py
│   ├── resources_ec2.py
│   └── state.py
├── lambda/
│   └── lambda_function.py   # Rekognition -> DynamoDB -> CloudWatch -> SQS/SNS
└── webapp/                  # Flask app deployed to EC2
    ├── app.py
    ├── requirements.txt
    ├── templates/index.html
    └── static/{css,js}/
```
