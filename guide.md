# AIRRIGATE PROJECT – BUILD, RUN & API TESTING GUIDE

Project folder:
D:\airrigate_with_bonus\airrigate

==================================================
1. OPEN PROJECT IN POWERSHELL
==================================================

cd D:\airrigate_with_bonus\airrigate

==================================================
2. BUILD AND START DOCKER
==================================================

docker compose up -d --build

This starts:
- FastAPI
- PostgreSQL
- Redis

==================================================
3. CHECK CONTAINERS
==================================================

docker compose ps

All three services should be running.

==================================================
4. CHECK API LOGS
==================================================

docker compose logs api --tail 50

Swagger URL:
http://127.0.0.1:8000/docs

==================================================
5. FARM IDs
==================================================

Green Acres:
9dc94ad7-c0c0-424a-8827-29f6d1153eaf

Hill Orchard:
c9ca61b0-8c77-46ea-b096-ae2a30a6a0d0

==================================================
6. ZONE IDs
==================================================

Green Acres – Zone 1:
3392fe05-442e-41ae-bb27-64601143a950

To find all zone IDs:

docker compose exec db psql -U airrigate -d airrigate -P pager=off -c "SELECT id, name, farm_id FROM zones;"

==================================================
7. DEVICE IDs
==================================================

Green Acres – Zone 1:
Flow Meter: GA-Z1-FLOW
Soil Moisture: GA-Z1-MOIST

Green Acres – Zone 2:
Flow Meter: GA-Z2-FLOW
Soil Moisture: GA-Z2-MOIST

Hill Orchard – Zone A:
Flow Meter: HO-ZA-FLOW

==================================================
8. GATEWAY KEYS
==================================================

Green Acres:
ga-gw-7f3c91

Hill Orchard:
ho-gw-22b8e0

IMPORTANT:
Use the Gateway Key in the X-GatewayKey header.
Use the Device ID in the JSON request body.

==================================================
9. TEST POST /telemetry
==================================================

Swagger endpoint:
POST /telemetry

Header:

X-GatewayKey: ga-gw-7f3c91

Example JSON body:

{
  "readings": [
    {
      "device_id": "GA-Z1-FLOW",
      "seq": 103,
      "ts": "2026-12-09T19:10:00+05:30",
      "value": 25.5
    },
    {
      "device_id": "GA-Z1-MOIST",
      "seq": 103,
      "ts": "2026-12-09T19:10:00+05:30",
      "value": 45.5
    }
  ]
}

IMPORTANT:
- Use a timestamp close to the current time.
- Do not use a timestamp more than 5 minutes in the future.
- Use a new sequence number if the same device and sequence have already been accepted.

Expected response:

{
  "accepted": 2,
  "duplicates": 0,
  "rejected": []
}

==================================================
10. TEST GET /zones/{zone_id}/daily
==================================================

Swagger endpoint:
GET /zones/{zone_id}/daily

zone_id:
3392fe05-442e-41ae-bb27-64601143a950

from_date:
2026-12-09

to_date:
2026-12-09

This endpoint returns:
- Daily water consumption
- Average soil moisture
- Minimum soil moisture
- Device completeness

==================================================
11. TEST GET /zones/{zone_id}/irrigation-events
==================================================

Swagger endpoint:
GET /zones/{zone_id}/irrigation-events

zone_id:
3392fe05-442e-41ae-bb27-64601143a950

from_date:
2026-12-09

to_date:
2026-12-09

include_over_irrigation:
true

This endpoint returns:
- Irrigation event start time
- Irrigation event end time
- Number of readings
- Total litres
- Over-irrigation status

Over-irrigation rule in current code:
- Soil moisture >= 40: true
- Soil moisture < 40: false
- No previous moisture reading: null

==================================================
12. USEFUL DOCKER COMMANDS
==================================================

Build and start everything:
docker compose up -d --build

Rebuild API only:
docker compose up -d --build api

Check containers:
docker compose ps

View API logs:
docker compose logs api --tail 50

Follow live API logs:
docker compose logs -f api

Stop containers:
docker compose down

IMPORTANT:
Never use docker compose down -v unless you intentionally want to delete the database volume and its stored data.

==================================================
13. CHECK DATABASE READINGS
==================================================

docker compose exec db psql -U airrigate -d airrigate -P pager=off -c "SELECT device_id, seq, ts, value FROM readings ORDER BY ts DESC LIMIT 20;"

==================================================
14. RECOMMENDED TESTING ORDER
==================================================

1. Start Docker.
2. Check containers.
3. Open Swagger.
4. Test POST /telemetry.
5. Confirm accepted readings.
6. Test daily rollup.
7. Test irrigation events.
8. Check database readings if results are unexpected.

END OF GUIDE
