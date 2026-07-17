# Wildlife Explorer

A cloud-native wildlife detection application that transforms your laptop into a camera trap. Capture an image directly from the browser, upload it to AWS, detect animals using Amazon Rekognition, and visualize sightings through live leaderboards and CloudWatch dashboards.

---

# Architecture

```text
Browser (Camera)
      │
      │ POST /api/capture
      ▼
Flask Application (EC2)
      │
      ├──────────────► Amazon S3
      │                     │
      │                     │ ObjectCreated Event
      │                     ▼
      │              AWS Lambda
      │                     │
      │      ┌──────────────┼──────────────┐
      │      ▼              ▼              ▼
      │ Amazon Rekognition DynamoDB   CloudWatch
      │      │              │              │
      │      ▼              │              │
      │  Animal Labels      │              │
      │                     │              │
      │                     ▼              ▼
      │                  Amazon SQS      Amazon SNS
      │
      └──────── Poll latest results
```

---

## AWS Architecture Overview

### Amazon EC2

Hosts the Flask web application responsible for:

- Camera interface
- REST APIs
- Recent sightings
- Live leaderboard
- Dashboard integration

The instance runs as a **systemd service** and is managed through **AWS Systems Manager (SSM)** without requiring SSH.

---

### Amazon S3

Stores:

- Captured wildlife images
- Deployment bundle for the web application

Each uploaded image automatically triggers the Lambda function using an ObjectCreated event.

---

### AWS Lambda

Processes every uploaded image.

Responsibilities include:

- Calling Amazon Rekognition
- Filtering only wildlife labels
- Counting detected animals
- Updating statistics
- Sending notifications
- Publishing CloudWatch metrics
- Sending processed results to SQS

---

### Amazon Rekognition

Analyzes captured images and detects labels.

Only labels belonging to the **Animal** category are retained before being stored.

---

### Amazon DynamoDB

Three on-demand tables are maintained.

### WildlifeDetections

Stores every detection event.

### WildlifeLeaderboard

Maintains running counts for every species.

### WildlifeStats

Stores application-wide statistics including:

- Images processed
- Animals detected
- Total sightings

---

### Amazon SQS

Acts as an asynchronous communication layer between Lambda and Flask.

Instead of continuously polling DynamoDB, Flask polls SQS for completed processing results, reducing database reads and improving responsiveness.

---

### Amazon SNS

Optionally sends an email notification whenever a completely new animal species is detected for the first time.

---

### Amazon CloudWatch

Provides complete monitoring through:

- Custom Metrics
- CloudWatch Dashboard
- Lambda Logs
- Operational Metrics
- Detection Statistics

---

# Prerequisites

- AWS Account
- Python 3.9+
- AWS CLI configured

```bash
aws configure
```

Required permissions include:

- EC2
- IAM
- Lambda
- Rekognition
- S3
- DynamoDB
- CloudWatch
- SNS
- SQS

---

# Deployment

Install deployment dependencies.

```bash
cd deploy

pip install -r requirements.txt
```

Deploy infrastructure.

```bash
python deploy.py deploy
```

Deploy with email alerts.

```bash
python deploy.py deploy --alert-email you@example.com
```

Useful commands:

```bash
python deploy.py status
```

```bash
python deploy.py redeploy-webapp
```

```bash
python deploy.py cleanup
```

Deployment state is stored inside

```
deploy/wildlife_state.json
```

Do not delete this file before cleanup.

---

# Using the Application

1. Open the generated HTTPS URL.
2. Accept the self-signed certificate.
3. Allow browser camera access.
4. Click **Open Camera**.
5. Capture an image.
6. Wait approximately 2 seconds.
7. View:

- Detected species
- Animal count
- Recent sightings
- Live leaderboard

CloudWatch dashboards update simultaneously.

---

# Screenshots

> Replace the placeholders below with screenshots from your deployed application.

| Preview | Description |
|----------|-------------|
| ![Home Page](images/home.png) | <img width="778" height="1067" alt="image" src="https://github.com/user-attachments/assets/1c72f0f9-521e-4d7e-ae24-78f27b19c1d2" />  |
| ![Detection Result](images/detection.png) | <img width="765" height="348" alt="image" src="https://github.com/user-attachments/assets/20f741a1-1b2d-45e0-8117-dcf7b5417c2e" /> |]

---

# Free Tier Considerations

| Service | Notes |
|----------|------|
| EC2 t2.micro | 750 hours/month |
| Lambda | 1M requests/month |
| DynamoDB | 25 GB Always Free |
| Rekognition | 5000 images/month (12 months) |
| S3 | Free Tier eligible |
| SNS | Free Tier eligible |
| SQS | Free Tier eligible |
| CloudWatch | Suitable for project-scale usage |

Always execute:

```bash
python deploy.py cleanup
```

after demonstrations to prevent unnecessary AWS charges.

---

# Project Structure

```text
wildlife-explorer/
│
├── deploy/
│   ├── deploy.py
│   ├── config.py
│   ├── state.py
│   ├── resources_s3.py
│   ├── resources_dynamodb.py
│   ├── resources_lambda.py
│   ├── resources_cloudwatch.py
│   ├── resources_ec2.py
│   ├── resources_messaging.py
│   └── resources_iam.py
│
├── lambda/
│   └── lambda_function.py
│
└── webapp/
    ├── app.py
    ├── requirements.txt
    ├── templates/
    │   └── index.html
    └── static/
        ├── css/
        └── js/
```

---

# Technologies Used

| Layer | Technology |
|--------|------------|
| Frontend | HTML, CSS, JavaScript |
| Backend | Flask |
| Cloud | AWS |
| Compute | Amazon EC2 |
| Serverless | AWS Lambda |
| Image Recognition | Amazon Rekognition |
| Storage | Amazon S3 |
| Database | Amazon DynamoDB |
| Queue | Amazon SQS |
| Notifications | Amazon SNS |
| Monitoring | Amazon CloudWatch |
| Deployment | Python + boto3 |

---

# Key Features

- Browser camera integration
- Wildlife image recognition
- Live leaderboard
- Detection history
- CloudWatch dashboard
- Serverless processing pipeline
- Automatic AWS deployment
- Email alerts for new species
- Event-driven architecture
- Fully automated cleanup
