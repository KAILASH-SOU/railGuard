"""DynamoDB repository adapters implementing Fog Mode storage ports.

Key highlights:
- Conditional write on `TrainStatus` rejects out-of-order and duplicate updates atomically.
- `TripWatch` reverse index lets a train update find affected trips via Query (O(watchers)).
- `Alerts` uses `TransactWriteItems` with a sentinel dedupe row inside the same table so
  at-least-once EventBridge/Lambda delivery never sends duplicate alerts.
- TTL epoch attributes (`expiresAt`) let DynamoDB reap finished trips automatically at $0.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import ClientError

from fogmode.config import DEFAULT_CONFIG, EngineConfig
from fogmode.domain.models import AlertRecord, RiskState, TrainObservation, Trip
from fogmode.serialization import (
    alert_from_dict,
    alert_to_dict,
    dt_to_iso,
    observation_from_dict,
    observation_to_dict,
    risk_state_to_dict,
    trip_from_dict,
    trip_to_dict,
)


def _ttl_days(days: int) -> int:
    return int(time.time()) + days * 86_400


def _ttl_hours(hours: int) -> int:
    return int(time.time()) + hours * 3_600


@dataclass
class DynamoTripRepo:
    """Trips table adapter (PK: `tripId`)."""

    table: Any
    config: EngineConfig = DEFAULT_CONFIG

    def save_trip(self, trip: Trip) -> None:
        item = {
            "tripId": trip.trip_id,
            "active": trip.active,
            "payload": json.dumps(trip_to_dict(trip)),
            "expiresAt": _ttl_days(self.config.trip_ttl_days),
        }
        self.table.put_item(Item=item)

    def get_trip(self, trip_id: str) -> Trip | None:
        resp = self.table.get_item(Key={"tripId": trip_id})
        item = resp.get("Item")
        if not item:
            return None
        return trip_from_dict(json.loads(str(item["payload"])))

    def delete_trip(self, trip_id: str) -> bool:
        resp = self.table.delete_item(Key={"tripId": trip_id}, ReturnValues="ALL_OLD")
        return "Attributes" in resp

    def list_active_trips(self) -> list[Trip]:
        # Acceptable for hackathon/commuter demo scale; see DESIGN.md ADR-004 for GSI upgrade.
        items: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {}
        while True:
            resp = self.table.scan(**kwargs)
            items.extend(resp.get("Items", []))
            last_key = resp.get("LastEvaluatedKey")
            if not last_key:
                break
            kwargs["ExclusiveStartKey"] = last_key
        trips = [trip_from_dict(json.loads(str(i["payload"]))) for i in items if i.get("active", True)]
        return [t for t in trips if t.active]

    def update_risk_state(self, trip_id: str, risk_state: RiskState) -> None:
        existing = self.get_trip(trip_id)
        if existing is None:
            return
        updated = Trip(
            trip_id=existing.trip_id,
            service_date=existing.service_date,
            leg1=existing.leg1,
            leg2=existing.leg2,
            transfer_profile=existing.transfer_profile,
            walking_pace=existing.walking_pace,
            email=existing.email,
            active=existing.active,
            created_at=existing.created_at,
            risk_state=risk_state,
        )
        # Keep risk_state serialized in payload alongside a top-level riskLevel for visibility.
        self.table.update_item(
            Key={"tripId": trip_id},
            UpdateExpression="SET payload = :p, riskLevel = :l, riskStateJson = :rs",
            ExpressionAttributeValues={
                ":p": json.dumps(trip_to_dict(updated)),
                ":l": risk_state.level.value,
                ":rs": json.dumps(risk_state_to_dict(risk_state)),
            },
        )


@dataclass
class DynamoTrainStatusRepo:
    """TrainStatus table adapter (PK: `trainKey = trainId#serviceDate`)."""

    table: Any
    config: EngineConfig = DEFAULT_CONFIG

    def put_if_newer(self, observation: TrainObservation) -> bool:
        item = {
            "trainKey": observation.train_key,
            "observedAt": dt_to_iso(observation.observed_at),
            "observedAtEpochMs": observation.observed_at_epoch_ms,
            "delayMinutes": str(observation.delay_minutes),
            "cancelled": observation.cancelled,
            "payload": json.dumps(observation_to_dict(observation)),
            "expiresAt": _ttl_hours(self.config.status_ttl_hours),
        }
        try:
            self.table.put_item(
                Item=item,
                # Numeric comparison prevents ISO offset/fraction formatting pitfalls.
                ConditionExpression=(
                    "attribute_not_exists(observedAtEpochMs) OR observedAtEpochMs < :new_obs"
                ),
                ExpressionAttributeValues={":new_obs": observation.observed_at_epoch_ms},
            )
            return True
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                return False
            raise

    def get_latest(self, train_key: str) -> TrainObservation | None:
        resp = self.table.get_item(Key={"trainKey": train_key})
        item = resp.get("Item")
        if not item:
            return None
        return observation_from_dict(json.loads(str(item["payload"])))


@dataclass
class DynamoTripWatchRepo:
    """TripWatch reverse index (PK: `trainKey`, SK: `tripId`)."""

    table: Any
    config: EngineConfig = DEFAULT_CONFIG

    def add_watch(self, train_key: str, trip_id: str, leg: int) -> None:
        self.table.put_item(
            Item={
                "trainKey": train_key,
                "tripId": trip_id,
                "leg": leg,
                "expiresAt": _ttl_days(self.config.trip_ttl_days),
            }
        )

    def remove_watches_for_trip(self, trip_id: str, train_keys: list[str]) -> None:
        for key in train_keys:
            self.table.delete_item(Key={"trainKey": key, "tripId": trip_id})

    def find_trip_ids_for_train(self, train_key: str) -> list[str]:
        from boto3.dynamodb.conditions import Key

        resp = self.table.query(KeyConditionExpression=Key("trainKey").eq(train_key))
        return sorted(str(item["tripId"]) for item in resp.get("Items", []))


@dataclass
class DynamoAlertRepo:
    """Alerts table (PK: `tripId`, SK: `alertTimestamp`).

    Uses a sentinel dedupe row inside the same table (`PK = DEDUPE#<tripId>#<idempotencyKey>`,
    `SK = "0"`) committed atomically with `TransactWriteItems` so retries never duplicate alerts.
    """

    table: Any
    dynamodb_client: Any
    config: EngineConfig = DEFAULT_CONFIG

    @property
    def table_name(self) -> str:
        return str(self.table.name)

    def put_idempotent(self, alert: AlertRecord) -> bool:
        short_hash = hashlib.sha256(alert.idempotency_key.encode("utf-8")).hexdigest()[:8]
        sort_key = f"{dt_to_iso(alert.created_at)}#{short_hash}"
        dedupe_pk = f"DEDUPE#{alert.trip_id}#{alert.idempotency_key}"
        ttl = _ttl_days(self.config.alert_ttl_days)

        try:
            self.dynamodb_client.transact_write_items(
                TransactItems=[
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": {
                                "tripId": {"S": dedupe_pk},
                                "alertTimestamp": {"S": "0"},
                                "expiresAt": {"N": str(ttl)},
                            },
                            "ConditionExpression": "attribute_not_exists(tripId)",
                        }
                    },
                    {
                        "Put": {
                            "TableName": self.table_name,
                            "Item": {
                                "tripId": {"S": alert.trip_id},
                                "alertTimestamp": {"S": sort_key},
                                "idempotencyKey": {"S": alert.idempotency_key},
                                "level": {"S": alert.level.value},
                                "payload": {"S": json.dumps(alert_to_dict(alert))},
                                "expiresAt": {"N": str(ttl)},
                            },
                        }
                    },
                ]
            )
            return True
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code == "TransactionCanceledException":
                reasons = exc.response.get("CancellationReasons", [])
                if reasons and reasons[0].get("Code") == "ConditionalCheckFailed":
                    return False
            raise

    def list_alerts(self, trip_id: str) -> list[AlertRecord]:
        from boto3.dynamodb.conditions import Key

        resp = self.table.query(
            KeyConditionExpression=Key("tripId").eq(trip_id),
            ScanIndexForward=False,
        )
        return [alert_from_dict(json.loads(str(item["payload"]))) for item in resp.get("Items", [])]
