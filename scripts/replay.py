
"""
Replay script: reads telemetry.jsonl and posts to /telemetry in batches of 100.

Usage:
    python -m scripts.replay
    python -m scripts.replay --url http://localhost:8000
    python -m scripts.replay --batch-size 100

The gateway key for Green Acres is read from seed.json automatically.
"""

import argparse
import asyncio
import json
from collections import defaultdict
from pathlib import Path

import httpx


SEED_FILE = Path(__file__).parent.parent / "seed.json"
TELEMETRY_FILE = Path(__file__).parent.parent / "telemetry.jsonl"

DEFAULT_URL = "http://localhost:8000"
BATCH_SIZE = 100


def _get_gateway_key(farm_name: str = "Green Acres") -> str:
    """Read the gateway key for the specified farm from seed.json."""

    if not SEED_FILE.exists():
        raise FileNotFoundError(f"Seed file not found: {SEED_FILE}")

    seed = json.loads(SEED_FILE.read_text(encoding="utf-8"))

    for farm in seed["farms"]:
        if farm["name"] == farm_name:
            return farm["gateway_key"]

    raise ValueError(f"Farm '{farm_name}' not found in seed.json")


async def replay(base_url: str, batch_size: int) -> None:
    """Read telemetry data and send it to the API in batches."""

    if batch_size <= 0:
        raise ValueError("Batch size must be greater than zero.")

    if not TELEMETRY_FILE.exists():
        raise FileNotFoundError(
            f"Telemetry file not found: {TELEMETRY_FILE}"
        )

    gateway_key = _get_gateway_key()

    readings = [
        json.loads(line)
        for line in TELEMETRY_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    print(f"Loaded {len(readings)} readings from {TELEMETRY_FILE.name}")
    print(f"Gateway key: {gateway_key}")
    print(f"Posting in batches of {batch_size} to {base_url}/telemetry\n")

    total_accepted = 0
    total_duplicates = 0
    total_rejected = defaultdict(int)

    async with httpx.AsyncClient(timeout=30) as client:

        for i in range(0, len(readings), batch_size):

            batch = readings[i:i + batch_size]

            try:
                response = await client.post(
                    f"{base_url.rstrip('/')}/telemetry",
                    json={"readings": batch},
                    headers={"X-GatewayKey": gateway_key},
                )

                if response.status_code != 200:
                    print(
                        f"Batch {i // batch_size + 1}: "
                        f"HTTP {response.status_code} - {response.text}"
                    )
                    continue

                data = response.json()

                accepted = data["accepted"]
                duplicates = data["duplicates"]
                rejected = data["rejected"]

                total_accepted += accepted
                total_duplicates += duplicates

                for item in rejected:
                    total_rejected[item["reason"]] += 1

                print(
                    f"Batch {i // batch_size + 1:3d}: "
                    f"accepted={accepted:3d}  "
                    f"duplicates={duplicates:3d}  "
                    f"rejected={len(rejected):3d}"
                )

            except httpx.RequestError as exc:
                print(
                    f"Batch {i // batch_size + 1}: "
                    f"Request failed - {exc}"
                )

            except (KeyError, ValueError) as exc:
                print(
                    f"Batch {i // batch_size + 1}: "
                    f"Invalid API response - {exc}"
                )

    print("\n── Summary ──────────────────────────────────")
    print(f"  Total accepted:   {total_accepted}")
    print(f"  Total duplicates: {total_duplicates}")
    print("  Rejections by reason:")

    if total_rejected:
        for reason, count in sorted(total_rejected.items()):
            print(f"    {reason}: {count}")
    else:
        print("    (none)")

    print("─────────────────────────────────────────────")


if __name__ == "__main__":

    parser = argparse.ArgumentParser(
        description="Replay telemetry.jsonl to the API"
    )

    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help="API base URL",
    )

    parser.add_argument(
        "--batch-size",
        type=int,
        default=BATCH_SIZE,
        help="Number of readings per batch",
    )

    args = parser.parse_args()

    asyncio.run(replay(args.url, args.batch_size))
