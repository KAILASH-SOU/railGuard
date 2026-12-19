# Deployment Guide — AWS SAM (`DEPLOY.md`)

This deploys **Fog Mode** to your AWS account with one `sam deploy` command. No secrets are stored in code.

## Prerequisites
- Python 3.12
- [AWS CLI v2](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html) configured (`aws configure`)
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html)
- Recommended region: `us-east-1` (or `ap-south-1` if nearest to you)

Verify your setup:
```bash
aws sts get-caller-identity
sam --version
```
Expected output: your AWS `Account`, `Arn`, and `SAM CLI, version 1.x.x`.

---

## Step 1: Build with SAM

```bash
sam build
```
Expected output (tail):
```text
Build Succeeded

Built Artifacts  : .aws-sam/build
Built Template   : .aws-sam/build/template.yaml
```

> **Note:** `fogmode` has zero third-party runtime dependencies (`boto3` is bundled in the AWS Lambda Python 3.12 runtime), so `sam build` completes quickly without Docker.

## Step 2: Deploy (First Time Guided)

```bash
sam deploy --guided
```
Recommended answers:
- **Stack Name**: `fogmode`
- **AWS Region**: `us-east-1` (or `ap-south-1`)
- **Parameter SimulatorSeed**: `42`
- **Parameter AllowedOrigin**: `*` (tighten to your domain after the demo)
- **Confirm changes before deploy**: `Y`
- **Allow SAM CLI IAM role creation**: `Y`
- **Save arguments to configuration file**: `Y`

Expected output (tail):
```text
Outputs
-------------------------------------------------------------------------
Key                 TripApiUrl
Description         HTTPS endpoint serving both the Fog Mode UI and REST API.
Value               https://<id>.lambda-url.<region>.on.aws/
Key                 EventBusName
Value               fogmode-bus
Key                 SnsTopicArn
Value               arn:aws:sns:<region>:<account>:fogmode-alerts
Key                 FailureDlqUrl
Value               https://sqs.<region>.amazonaws.com/<account>/fogmode-failure-dlq
-------------------------------------------------------------------------
Successfully created/updated stack - fogmode in <region>
```

## Step 3: Smoke-Test Live Stack

```bash
API_URL="https://<id>.lambda-url.<region>.on.aws"
curl -s "${API_URL}/health"
```
Expected output:
```json
{"status": "ok", "at_risk_threshold": 0.3333, "watch_threshold": 0.14, "cost_ratio": 2.0}
```

Open `${API_URL}` in your browser to use the full Fog Simulator UI. When you enter your email and click **Start Watching Trip**, AWS SNS sends a **Subscription Confirmation** email — click **Confirm subscription** once to start receiving alert emails.

## Step 4: Observe Logs & Custom Metrics

```bash
sam logs -n RiskEvaluatorFunction --stack-name fogmode --tail
```
You will see structured JSON log lines (`risk_evaluator.completed`) and CloudWatch Embedded Metric Format lines publishing `RiskEvaluations`, `RiskEventsPublished`, and `DataStalenessMinutes` under namespace `FogMode`.

---

## Verified Cost Estimate (Hackathon / Prototype Workload)

Pricing checked against current AWS documentation (prices vary slightly by region; figures below reflect standard `us-east-1` rates where cited):

| Service | Free Tier / Rate (Checked) | Estimated Hackathon Usage (48h) | Est. Cost |
|---|---|---|---|
| **Lambda** (4 functions, arm64, 256 MB) | **Always Free:** 1M requests + 400,000 GB-s/mo | ~6,000 invocations (two 1-min timers + API + streams) | **\$0.00** |
| **EventBridge Scheduler / Rules** | Scheduler: **14M free invocations/mo**; Custom Event Bus: **\$1.00 / million events** (64 KB chunks) | ~5,760 schedule ticks + <200 custom `RiskChanged` events | **< \$0.01** |
| **DynamoDB** (`PAY_PER_REQUEST`, 4 tables) | No free request allowance on On-Demand (**~\$0.625/M WRUs**, **~\$0.125/M RRUs** in `us-east-1`). *Provisioned Always Free offers 25 WCU/RCU + 25 GB storage.* | <20,000 reads/writes, <1 MB storage | **< \$0.02** |
| **DynamoDB Streams** | **2.5M free read requests/mo** (standard Lambda event source mapping has no extra stream-read charge) | <5,000 stream reads | **\$0.00** |
| **SNS** (Email) | **Always Free:** 1M publishes + **1,000 email deliveries/mo** (SMS has no free tier) | <50 emails | **\$0.00** |
| **SQS DLQ** | **1M free requests/mo** | <10 messages | **\$0.00** |
| **CloudWatch Logs** (7-day retention) | 5 GB ingestion free/mo | <10 MB | **\$0.00** |

**Estimated total for a 48-hour hackathon:** **under \$0.05** (typically **\$0.00** with rounding).

> **Could not verify live from this environment:** Exact regional rates for your chosen AWS region (`ap-south-1` vs `us-east-1`) and whether your account is still inside any new-account credits — double-check the [AWS Pricing Calculator](https://calculator.aws/) and set a \$1 AWS Budgets alert before leaving the stack running.

---

## Step 5: Teardown (Zero Ongoing Cost)

When finished, delete the entire stack (tables, streams, Lambdas, rules, bus, SNS topic, DLQ, log groups):

```bash
sam delete --stack-name fogmode --no-prompts
```
Expected output:
```text
Deleted successfully
```

Remember: the two `rate(1 minute)` schedules continue firing while the stack exists (~86,400 invocations/month total, still well inside Lambda & Scheduler free tiers, though DynamoDB On-Demand reads will accumulate pennies/month). Delete the stack after your demo if you don't need it running.
