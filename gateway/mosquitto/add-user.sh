#!/bin/sh
# Add (or reset) an MQTT user in the broker's password file.
#   ./gateway/mosquitto/add-user.sh nimbus-server
#   ./gateway/mosquitto/add-user.sh node1          # a station: user name = station id
# Prompts for the password; nothing is written to the shell history or to git.
set -eu
user="${1:?usage: add-user.sh <user>}"
case "$user" in
  nimbus-server) ;;
  *) echo "$user" | grep -Eq '^[a-z0-9-]{3,32}$' || { echo "station id must match ^[a-z0-9-]{3,32}\$" >&2; exit 1; } ;;
esac
dir="$(cd "$(dirname "$0")" && pwd)"
touch "$dir/passwd"
docker run --rm -it -v "$dir:/m" eclipse-mosquitto:2 mosquitto_passwd /m/passwd "$user"
chmod 600 "$dir/passwd" 2>/dev/null || true
echo "user '$user' set. Restart the broker: docker compose restart mosquitto"
