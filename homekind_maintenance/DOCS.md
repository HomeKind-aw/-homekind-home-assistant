# Belmelo Care

Care handles scheduled backups, approved updates and recovery. Existing Maintenance Companion installations update in place. Leave the pairing code and saved choices intact. For a new home, use the [one-code setup](../README.md). If Home is already paired, use the separate maintenance code and confirm the maintenance choices in Care’s Web UI.

## Optional support

Remote support is off by default. It requires separate local commissioning. The owner may approve a named technician for up to 30 minutes and end access at any time. An action already dispatched may finish. The staff view returns software versions and AirTouch zone counts only. Camera, microphone, thermostat, backup and arbitrary Home Assistant commands are outside this channel.

### Installer checklist

1. Confirm the household and its support choice. Use a separate Cloudflare Tunnel and a Workers VPC binding restricted to HTTP on the same container’s loopback address, port 8099. Leave public hostnames and private network routes disabled. Use an HTTP 404 catch-all. Keep tunnel management rights restricted. No user-facing Home Assistant URL is required.
2. Complete maintenance pairing first. In Care’s Configuration → Support, enter the verified household ID, the matching project publishable key and this installation’s tunnel token. Leave the project reference blank to use the fixed Belmelo service. Keep support off until registration is complete.
3. Generate a unique random pairing key locally as 64 lowercase hexadecimal characters. Store the key in the local configuration. Register only the SHA-256 digest of its exact text with the commissioning service. Keep credentials out of messages, logs and commissioning records. Protect backups containing app options.
4. For a health check, leave AirTouch reconnection off. If approved, confirm the exact local AirTouch 5 entry ID and enable the separate reconnect option. The local app requires an identified integration with all affected enabled devices unavailable for at least two minutes. A functioning sibling prevents a reload. After dispatch a 15-minute cooldown applies. Verify fresh measured temperatures in Belmelo before reporting recovery.
5. Enable support, save and restart Care outside a maintenance operation. Confirm the private tunnel, then check an owner-approved session and the support history. End the session and verify no new requests or late results pass through. Independently check expiry. A successful health check alone does not confirm working sensors.

### Operating boundaries

Home continues running independently during a Care restart. The tunnel and HTTP listener use distinct unprivileged accounts. The local handler is trusted with Home Assistant access and accepts only a single-use ticket. The household must also have a current staff assignment and consent. A failed support setup leaves the maintenance loop available.

To disable only remote support, turn off the Support option locally and stop the enrolment in Belmelo. For replacement or re-pairing, disable the old enrolment, rotate the tunnel and support keys and repeat the local checks. Never leave the previous standalone support app running alongside Care.
