# 07 — AWS SAM & CloudFormation (Infrastructure as Code)

## What It Is in One Sentence
AWS SAM is a shorthand YAML blueprint that turns into CloudFormation instructions so AWS builds, wires, updates, and deletes your entire cloud stack from one text file—never by clicking around in a web console.

## The Problem It Solves
If you click 40 buttons in the AWS Console to create 4 tables, 4 Lambdas, 2 schedules, a custom bus, an SNS topic, and IAM policies, you will forget a step, leak permissions, and never be able to reproduce or cleanly delete it. With `template.yaml`, your whole infrastructure lives in Git!

## How It Works Inside (Simply)
Think of **a Makefile or CMakeLists for the cloud**:
- You describe the **desired end state** in [`template.yaml`](../template.yaml) (declarative, not imperative steps).
- `sam build` packages your code into `.aws-sam/build`.
- `sam deploy` uploads it and asks **CloudFormation** to diff your template against what currently exists:
  - Create missing tables/Lambdas.
  - Update changed code/properties.
  - Wire ARNs automatically with `!Ref` and `!GetAtt` (zero copy-pasting IDs!).
- `sam delete --stack-name fogmode` tears **every single resource** down cleanly so nothing keeps billing you.

## Exactly How Fog Mode Uses It
[`template.yaml`](../template.yaml) defines:
- `Globals`: Python 3.12, `arm64`, 256 MB, 15 s timeout, shared env vars (`TRIPS_TABLE`, `EVENT_BUS_NAME`, etc.).
- 4 DynamoDB tables (with TTL + Stream on `TrainStatus`).
- `FogModeEventBus`, `FogModeAlertsTopic`, `FailureDLQ` + `FailureDLQPolicy`.
- 4 `AWS::Serverless::Function` resources with per-function least-privilege IAM, triggers, Function URL, and `OnFailure` destinations.
- 4 `AWS::Logs::LogGroup` resources with `RetentionInDays: 7` (stops unbounded log storage cost).
- `Outputs`: prints `TripApiUrl`, `EventBusName`, `SnsTopicArn`, `FailureDlqUrl`.

## Why Chosen Over Two Alternatives
1. **Manual AWS Console clicking**: error-prone, un-reviewable, impossible to reproduce for judges or tear down reliably.
2. **Terraform / AWS CDK**: both are awesome at big orgs; Terraform needs separate state storage (S3 + lock), and CDK adds a Node.js/TypeScript synthesis step. For a pure-Python 48h AWS hackathon, a 250-line readable SAM YAML is transparent and native.

## Limits, Costs, and Failure Modes
- **Cost**: CloudFormation and SAM are **free** (you only pay for the resources they create).
- **Circular dependency trap**: e.g., `Resource A` references `B` while `B` references `A`—CloudFormation fails validation.
- **Drift**: editing something in the console manually causes the stack state and `template.yaml` to disagree. Always edit YAML and re-deploy!

## 5 Interview Questions & Answers
1. **Q: What's the difference between SAM and CloudFormation?**
   *A:* SAM is a macro (`Transform: AWS::Serverless-2016-10-31`) that expands short serverless definitions (like `Events: Schedule`) into verbose raw CloudFormation resources during deploy.
2. **Q: What do `!Ref` and `!GetAtt` do?**
   *A:* `!Ref` returns a resource's primary ID/name (e.g., table name); `!GetAtt` returns a specific attribute (e.g., `StreamArn`, `FunctionUrl`).
3. **Q: Why set `RetentionInDays: 7` on every CloudWatch LogGroup?**
   *A:* By default Lambda log groups never expire, slowly piling up storage charges forever.
4. **Q: Why put `Globals` at the top of `template.yaml`?**
   *A:* DRY—sets Python 3.12, `arm64`, memory, timeout, and table names once for all four Lambdas.
5. **Q: How do you guarantee zero leftover resources after a hackathon?**
   *A:* Run `sam delete --stack-name fogmode`—CloudFormation deletes every resource it created in safe reverse dependency order.

## Mini-Exercise
Open [`template.yaml`](../template.yaml) and spot the 4 places where `!Ref` points to `TripsTable` vs `FailureDLQ`. Why does `FailureDLQ` use `!GetAtt FailureDLQ.Arn` for `Destination` instead of `!Ref FailureDLQ`?
