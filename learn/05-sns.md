# 05 — Amazon SNS (Simple Notification Service)

## What It Is in One Sentence
SNS is a managed megaphone: you publish a message once to a **Topic**, and SNS delivers copies to every matching subscriber (email, SQS, Lambda, HTTP webhook, SMS).

## The Problem It Solves
You don't want your Python code running an SMTP server, retrying bounced emails, or hard-coding a new API client every time someone wants alerts on Slack instead of email. SNS separates *publishing an alert* from *delivering it to people*.

## How It Works Inside (Simply)
Think of a **radio tower with frequency filters**:
- You create **one Topic** (`fogmode-alerts`).
- Each traveller's email subscribes to that topic with a **Filter Policy**: `{"tripId": ["trip-abc123"]}`.
- When `alert_dispatcher` calls `sns.publish(TopicArn=..., Message=..., MessageAttributes={"tripId": "trip-abc123"})`, SNS checks every subscriber's filter policy and sends the email **only** to the matching traveller!
- New subscribers via email receive a **Subscription Confirmation** email once (anti-spam protection by AWS).

## Exactly How Fog Mode Uses It
Implemented in [`src/fogmode/adapters/aws/sns.py`](../src/fogmode/adapters/aws/sns.py):
- `ensure_email_subscription(trip_id, email)` attaches `FilterPolicy: {"tripId": [trip_id]}`.
- `publish_alert(alert, email)` sends a plain-text summary (with numbers, freshness, what would change this, and next catchable services) with `MessageAttributes` (`tripId`, `level`, `alertKind`).
- Subject lines are trimmed to `[:100]` because SNS email subjects reject >100 characters!
- **Why Email instead of SMS**:
  - New AWS accounts start in the **SMS Sandbox** (max 10 verified phone numbers, 24h deletion cool-down).
  - Sending local SMS to **India** requires **TRAI DLT registration** (Principal Entity ID, Template ID, approved Sender ID) and only works from `ap-south-1` (Mumbai) or `ap-south-2` (Hyderabad).

## Why Chosen Over Two Alternatives
1. **SNS SMS**: sandbox limits, no free tier, India DLT regulatory hurdles kill a 48h hackathon demo.
2. **Amazon SES direct**: great for branded HTML marketing emails, *but* requires domain/sender verification, sandbox exit, and doesn't give instant pub/sub fan-out to SQS/Lambda/webhooks via filter policies.

## Limits, Costs, and Failure Modes
- **Always Free Tier**: **1M publishes/month** + **1,000 email deliveries/month**. (SMS has no free tier.)
- **Max message size**: 256 KB.
- **Unconfirmed subscriptions**: until the user clicks "Confirm subscription" in their inbox, SNS skips delivering messages to that email silently.
- **Email subject limit**: 100 ASCII characters.

## 5 Interview Questions & Answers
1. **Q: Why use ONE SNS topic with filter policies instead of creating one topic per trip?**
   *A:* Cleaner ops, avoids hitting account topic quotas (default 100,000), simplifies IAM (one `TopicArn`), and follows the Open/Closed Principle.
2. **Q: What happens if you forget `MessageAttributes` when publishing?**
   *A:* Every subscriber with a `FilterPolicy` on `tripId` silently drops the message!
3. **Q: Why not use SMS for a hackathon in India?**
   *A:* AWS SMS sandbox limits (10 verified numbers) plus TRAI DLT registration (PE-ID, Template-ID, Sender Header) restricted to `ap-south-1`/`ap-south-2`.
4. **Q: How does SNS prevent someone from spamming a stranger's email?**
   *A:* Email subscriptions start in `PendingConfirmation` until the inbox owner explicitly clicks the confirmation link.
5. **Q: How would you add a mobile push or webhook channel later?**
   *A:* Subscribe that endpoint to the same `FogModeAlertsTopic` (with an optional filter policy)—zero edits to `alert_dispatcher.py`.

## Mini-Exercise
A friend signs up for `trip-xyz`, gets the confirmation email, ignores it, and triggers a cancellation. Why doesn't the alert email arrive, and where *can* they still see the alert immediately?
