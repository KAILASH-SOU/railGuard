# 03 — Amazon DynamoDB

## What It Is in One Sentence
DynamoDB is a fully managed, serverless key-value and document database that stores data as JSON-like items inside tables and scales reads/writes in single-digit milliseconds without managing servers or SQL schemas.

## The Problem It Solves
Relational databases (like Postgres) are awesome for complex joins, *but* they usually need an always-on instance, connection pools (which explode with Lambda scaling!), and VPC networking. DynamoDB speaks plain HTTPS, scales to zero idle traffic, and supports **atomic conditional writes**—perfect for rejecting stale train updates.

## How It Works Inside (Simply)
Think of a **giant distributed `unordered_map` (hash table) sorted inside each bucket**:
- **Partition Key (PK)**: hashed to choose which server stores the item (`tripId` or `trainKey`). Lookups by PK are $O(1)$.
- **Sort Key (SK)** (optional): items with the same PK are kept **sorted** by SK (`alertTimestamp` or `tripId` inside `TripWatch`). Range queries inside one PK are blazing fast!
- **Access-pattern-first design**: No `JOIN`s! Instead of joining `Trips` to `TrainStatus` on every train ping, we build a **reverse index** table `TripWatch (PK=trainKey, SK=tripId)`.
- **Conditional Writes**: Like C++ `compare_exchange` (CAS)! `PutItem` only succeeds if `observedAtEpochMs < :new_obs`. If an older/duplicate update arrives 5 seconds later, DynamoDB rejects it atomically inside the database engine.
- **Transactions (`TransactWriteItems`)**: All-or-nothing across multiple items—if the dedupe sentinel already exists, the alert row isn't written either.
- **TTL (`expiresAt`)**: Attach a Unix timestamp; DynamoDB automatically deletes expired items later **for free**.

## Exactly How Fog Mode Uses It
Implemented in [`src/fogmode/adapters/aws/dynamo.py`](../src/fogmode/adapters/aws/dynamo.py) and defined in [`template.yaml`](../template.yaml):

| Table | PK | SK | Why It Exists |
|---|---|---|---|
| `Trips` | `tripId` | — | Stores trip legs, transfer profile, email, and Schmitt-trigger `riskState` |
| `TrainStatus` | `trainKey` (`EX101#2026-12-19`) | — | Latest observation only; conditional write rejects stale/duplicate updates |
| `TripWatch` | `trainKey` | `tripId` | Reverse index: when Train X changes, `Query` finds every trip watching Train X in $O(\text{watchers})$ |
| `Alerts` | `tripId` | `alertTimestamp` | Chronological alert log + atomic `DEDUPE#<tripId>#<key>` sentinel inside `TransactWriteItems` |

## Why Chosen Over Two Alternatives
1. **Amazon RDS (Postgres)**: always-on cost (~$15+/mo minimum for tiny instance), Lambda connection-pool headaches (needs RDS Proxy), overkill for 4 simple key lookups.
2. **In-memory dict / SQLite on Lambda `/tmp`**: wiped whenever containers scale or recycle, never shared across concurrent Lambdas—completely broken for real state.

## Limits, Costs, and Failure Modes
- **Billing mode**: we use `PAY_PER_REQUEST` (On-Demand): **~$0.625 / million WRUs** and **~$0.125 / million RRUs** in `us-east-1` (no free request allowance on On-Demand, though tiny demo usage is pennies). *Provisioned mode* has an **Always Free** tier of 25 WCU/RCU + 25 GB Standard storage.
- **Max item size**: **400 KB** (our items are ~1–2 KB).
- **Avoid `Scan` at scale**: `list_active_trips()` uses `Scan` today for demo simplicity (<1,000 trips). At production scale, add a GSI (`GSI1PK = "ACTIVE"`, `GSI1SK = tripId`) so you `Query` instead of scanning finished/inactive rows (documented in `DESIGN.md` ADR-004).
- **ConditionalCheckFailedException**: *not* a bug—it's our normal signal that an out-of-order or duplicate observation was safely dropped!

## 5 Interview Questions & Answers
1. **Q: Why store `observedAtEpochMs` as a Number for conditional writes instead of comparing ISO strings?**
   *A:* Numeric comparison avoids subtle string bugs if one feed sends `+00:00`, another sends `Z`, or fractional-second precision differs.
2. **Q: Why does `TripWatch` exist as a separate table?**
   *A:* It's a reverse index (`trainKey → [tripId...]`). When Train `EX101` updates, we query only trips watching `EX101` instead of scanning the entire `Trips` table.
3. **Q: How does `Alerts` prevent duplicate emails under concurrent retries without a 5th table?**
   *A:* `TransactWriteItems` atomically puts a sentinel item (`PK = DEDUPE#<tripId>#<idempotencyKey>`, `SK = "0"`) with `attribute_not_exists(tripId)` alongside the chronological alert item. Only the first writer wins.
4. **Q: What is the difference between `Query` and `Scan`?**
   *A:* `Query` jumps straight to one Partition Key ($O(\text{matching items})$); `Scan` reads every single item in the entire table ($O(N)$).
5. **Q: Does TTL delete items at the exact second `expiresAt` passes?**
   *A:* No—DynamoDB deletes expired items asynchronously (typically within hours/up to ~48h), so never rely on TTL for exact security expiration. It's for cost-free cleanup.

## Mini-Exercise
Two identical updates for `EX101#2026-12-19` with `observedAt = 18:05:00` hit `feed_ingest` at the exact same millisecond on two different containers. Trace what DynamoDB returns to Container A and Container B.
