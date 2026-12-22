# Belmelo Care

Care handles scheduled backups, approved updates and recovery. Existing Maintenance Companion installations update in place. Leave the pairing code and saved choices intact. For a new home, use the [one-code setup](../README.md). If Home is already paired, use the separate maintenance code and confirm the maintenance choices in Care’s Web UI.

## Recovery and health checks · 0.3.1 pilot · 22 December 2026

Start with a [verified recovery copy](BACKUPS.md). Under **Open Web UI**, use **Check backups, updates and system health**. This checks the Green locally, including Supervisor repairs, Core, operating system, storage and backup evidence. Open **Settings → System → Repairs** for the full list in Home Assistant. For an enrolled support connection, the local check covers the private tunnel and listener. Test an owner-approved session separately.

In **Set up automatic recovery and updates**, choose recovery for the updated Home and Care apps and optionally Voice. Check the Watchdog setting for each in Home Assistant. Recovery checks local progress. An internet outage alone should leave the apps running. Test stalled services and loss of connectivity on spare equipment before wider use.

For centrally approved Home updates, check the household’s **Automatic connection checks** settings under **Devices → Device health** in Belmelo. Confirm the connector choice, current schedule acknowledgement and release approval with the installer. Only then use Care to turn off Home’s separate Auto update. If any step fails, check the switches in Home Assistant before trying again. A window by itself does not approve a version. Leave other apps’ settings unchanged. Verify the pre-update backup, installed version, readings and one agreed control after the first scheduled update.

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
