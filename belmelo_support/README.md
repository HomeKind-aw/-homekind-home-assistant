# Belmelo Remote Support 0.1.0

Pilot app for Home Assistant Green and amd64. This app runs separately from the Home Connector and Maintenance Companion. It requires local commissioning, a compatible Belmelo support service and an internet connection. Existing readings, maintenance choices and controls are unchanged.

A household owner chooses a support session of up to 30 minutes with their assigned technician. Ending support stops new requests. A reconnect already sent to Home Assistant may finish. The technician sees software versions and AirTouch 5 zone counts only. No room names, temperatures, raw logs, camera or microphone data are returned.

## What runs on the Green

The app accepts an opaque, one-use ticket at its loopback endpoint. Home Assistant supplies an administrator-level Core API token to this app. The local process uses it to inspect registry metadata and AirTouch climate and cover availability. It can request a reload of the locally selected AirTouch 5 integration only if separately enabled. The default Supervisor API role supplies version information. These credentials stay local. No general-purpose Home Assistant route, installation, backup, appliance controls or terminal is provided.

Each request requires a fresh authority check against the enrolled household over TLS. The app sends the outcome to the audit service and requires an explicit release decision before returning technical details. A service interruption, revoked grant or unconfirmed result withholds the response. Support can be disabled locally by stopping this app.

## Installer checklist

1. Confirm the household and permission to enrol with the resident. Create one private Cloudflare Tunnel for this Green. Restrict the Workers VPC service to HTTP on `127.0.0.1` port `8099` and the designated support Worker. Leave public hostnames, private network routes and general proxying disabled. Set the tunnel catch-all to HTTP 404. Restrict rights to change tunnel routing. Use a separate token for each installation.
2. Install this app from the same repository as the Belmelo Connector. Record the verified project reference and its `sb_publishable_` key, the household ID and this home's tunnel token in the local options. Keep the app stopped until enrolment is ready.
3. Generate a new 256-bit pairing key in the installer's password manager as 64 lowercase hexadecimal characters. Set `pairing_key` locally. Register only the SHA-256 digest of the exact 64-character text against the household in the private support service. On a trusted workstation with Python, the command below prompts without echoing and prints only the digest. Keep secrets out of messages, issue trackers, screenshots and shell arguments.
4. Leave `allow_airtouch_reload` off for diagnostics. If several AirTouch 5 integrations exist, set `airtouch_entry_id` to the agreed local configuration entry ID. For reconnection, confirm the exact integration with the household, set its entry ID, then enable the separate local switch. The remote service cannot supply another entry ID.
5. Set `enabled` on, save and start the app. Enable start on boot after local enrolment. Confirm a private tunnel connection and check that a request without an active session is declined. Run an approved health check. End support and check that the session has closed and its history is visible.
6. Test expiry, stopping a session, loss of connectivity and independent support with the Home Connector stopped on pilot equipment. Verify any actual recovery against fresh readings in Belmelo. Keep unresolved checks open until physical testing passes.
7. When decommissioning, disable the enrolment, stop the app, remove the VPC binding, revoke the tunnel and pairing key, then remove the app. Rotate both credentials on equipment replacement. Protect local backups containing options.

```sh
python3 -c 'import getpass,hashlib,re,sys; k=getpass.getpass("Local pairing key "); re.fullmatch("[a-f0-9]{64}",k) or sys.exit("Invalid key"); print(hashlib.sha256(k.encode()).hexdigest())'
```

## Interpreting results

A diagnostic check reports version strings and counts where available. A missing value means unavailable. A successful check does not mean that every zone has a reading.

The reconnect operation requires a supported, enabled AirTouch 5 entry. Every enabled entity in scope must be a recognised climate or cover entity and must have reported unavailable for at least two minutes. A working sibling, a changed entry or missing evidence prevents an integration-wide reload. The app records a 15-minute cooldown before attempting the operation. It reports success only after the same zones return fresh measured temperatures. An unknown result requires a fresh health check. Never repeat the operation just because a result is missing.
