#!/usr/bin/env bash
# Start a throw-away InfluxDB 1.x with HTTPS (own CA), authentication and synthetic data.
#
# Usage: setup_influx.sh <path-to-influxd> <workdir> [port]
# Writes <workdir>/it.env with the variables expected by tests/integration.
# Only for tests - never run against a production InfluxDB.
set -euo pipefail

INFLUXD="$1"
WORK="$2"
PORT="${3:-18086}"
HERE="$(cd "$(dirname "$0")" && pwd)"

mkdir -p "$WORK"
WORK="$(cd "$WORK" && pwd)"
if [ -f "$WORK/influxd.pid" ] && kill -0 "$(cat "$WORK/influxd.pid")" 2>/dev/null; then
  kill "$(cat "$WORK/influxd.pid")"; sleep 2
fi
rm -rf "$WORK/meta" "$WORK/data" "$WORK/wal"

cd "$WORK"
# Test CA + server certificate for localhost / 127.0.0.1
openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=InfluxDBMCP Test CA" \
  -addext "basicConstraints=critical,CA:TRUE" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -keyout ca.key -out ca.crt >/dev/null 2>&1
openssl req -newkey rsa:2048 -nodes -subj "/CN=localhost" -keyout server.key -out server.csr >/dev/null 2>&1
printf "subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n" > san.ext
openssl x509 -req -in server.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 30 -extfile san.ext \
  -out server.crt >/dev/null 2>&1
# An unrelated CA to test verification failures
openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=Wrong CA" -keyout wrong.key -out wrong-ca.crt >/dev/null 2>&1

cat > influxdb.conf <<EOF
reporting-disabled = true
bind-address = "127.0.0.1:$((PORT + 2))"
[meta]
  dir = "$WORK/meta"
[data]
  dir = "$WORK/data"
  wal-dir = "$WORK/wal"
  query-log-enabled = false
[coordinator]
  query-timeout = "30s"
[http]
  enabled = true
  bind-address = "0.0.0.0:$PORT"
  auth-enabled = true
  # like Stats4Lox: /ping also requires authentication
  ping-auth-enabled = true
  log-enabled = false
  https-enabled = true
  https-certificate = "$WORK/server.crt"
  https-private-key = "$WORK/server.key"
[monitor]
  store-enabled = false
EOF

nohup "$INFLUXD" -config influxdb.conf > influxd.log 2>&1 &
echo $! > influxd.pid
for _ in $(seq 1 50); do
  curl -s --cacert ca.crt "https://localhost:$PORT/ping" >/dev/null && break
  sleep 0.3
done

Q() { curl -sS --cacert ca.crt -u "admin:adminpw" -XPOST "https://localhost:$PORT/query" --data-urlencode "q=$1" >/dev/null; }
curl -sS --cacert ca.crt -XPOST "https://localhost:$PORT/query" \
  --data-urlencode "q=CREATE USER admin WITH PASSWORD 'adminpw' WITH ALL PRIVILEGES" >/dev/null
Q "CREATE DATABASE stats4lox"
Q "CREATE DATABASE otherdb"
Q "CREATE USER mcp_readonly WITH PASSWORD 'readonlypw'"
Q "GRANT READ ON stats4lox TO mcp_readonly"
Q "CREATE USER writer WITH PASSWORD 'writerpw'"
Q "GRANT ALL ON stats4lox TO writer"

python3 "$HERE/gen_data.py" > data.lp
curl -sS --cacert ca.crt -u "admin:adminpw" -XPOST "https://localhost:$PORT/write?db=stats4lox" --data-binary @data.lp
echo 'secret value=42 1767571200000000000' | \
  curl -sS --cacert ca.crt -u "admin:adminpw" -XPOST "https://localhost:$PORT/write?db=otherdb" --data-binary @-

cat > it.env <<EOF
INFLUXDBMCP_IT_HOST=localhost
INFLUXDBMCP_IT_PORT=$PORT
INFLUXDBMCP_IT_CA=$WORK/ca.crt
INFLUXDBMCP_IT_WRONG_CA=$WORK/wrong-ca.crt
EOF
echo "InfluxDB test instance ready on https://localhost:$PORT (workdir $WORK)"
