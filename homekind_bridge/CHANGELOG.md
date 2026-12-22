## 0.27.0 pilot · 22 December 2026

Install this pilot update manually after a backup. Home shows local report times and Zigbee availability for selected devices. Restored readings wait for confirmation. An optional watchdog checks local work, including while the internet is unavailable. Existing pairings and device choices carry over.

## 0.26.8 — 22 December 2026

Belmelo Home keeps the same installation, saved devices and local permissions. First-time installers can start from Belmelo Care and complete the device choices here. Home can still run independently.

## 0.26.7 — 21 December 2026

A verified household manager can check a device in Belmelo and request one connection repair. The connector confirms the affected device locally, refreshes a reading or reloads a supported connection, then looks for fresh reports. No new pairing or setup choices are needed. The repair sends no appliance commands.

## 0.26.6

After Belle accepts a room light or TV power request, the Green can check its command queue immediately. The connector uses the same device permissions and confirmation checks as other controls.

## 0.26.5

Belle can ask an eligible, selected Android TV to turn on or off through Home Assistant. The connector checks the TV’s supported actions and reports when Home Assistant confirms its power state.

## 0.26.4

TV buttons reuse the local control connection and verified TV pairing during rapid presses. A registry change or reconnect invalidates the pairing.

## 0.26.3

TV remotes support volume, mute, play, pause, back and home keys on a selected Android TV.

## 0.26.2 — 6 December 2026

- Use the Belmelo TV remote to move up, down, left or right and select OK on a connected Android or Google TV. The connector uses the remote paired with the selected TV and the household’s existing media permissions.

## 0.26.1 — 6 December 2026

- Play a private routine voice message on a selected announcement speaker at the chosen volume.

## 0.26.0 — 2 December 2026

- Keep selected household sensor changes on this hub while the internet is unavailable. After reconnection, check permissions again and send delayed readings using the original Home Assistant times. Current device status continues separately.
- Keep up to 50,000 unsent changes for seven days. Report readings dropped at the limit or on expiry. Recovery requires a running connector and compatible Belmelo service.
- Support a requested, read-only check of selected sensors in Home Assistant History. Each request covers up to 24 hours. Only recorded changes can be recovered. Personal readings, images and device actions are excluded.
- Keep the existing installation, pairing and permissions. The reported software version now matches the installed release.

## 0.25.11 — 25 November 2026

- Reuse the pending entity lookup during heartbeats and keep the existing reading order and queue limit.

## 0.25.10 — 25 November 2026

- Reduce repeated catalogue serialisation when adding devices. Keep the same discovery order and payload limit.

## 0.25.7 — 22 November 2026

- Apply a light’s colour and brightness together in a single routine action and confirm both reported values.

## 0.25.5 — 16 November 2026

- Match a selected Zigbee2MQTT device’s friendly name to its main Belmelo reading name. Related temperature, humidity and other reading labels stay separate.
- Verify the local Home Assistant device, unique ID, IEEE address and actual MQTT discovery route before changing a label. Keep Home Assistant entity IDs, routines and history intact.
- Confirm rename responses, avoid duplicate labels and retain local overrides until the Belmelo name changes. Optional naming failures leave normal readings and controls running.
- Preserve pairing, selections, settings, local opt-out, app slug and data directory. No additional privilege is required. The matching Belmelo backend is required.

## 0.25.4 — 16 November 2026

- Refresh idle command connections before reuse and recover one failed connection before authorisation, within the original command deadline.
- Keep service calls single-attempt when their outcome is uncertain. Current permissions, leases and local controls remain authoritative.
- Record stage timings even when preparation or authorisation fails.
- Preserve pairing, selections, settings, local opt-out, app slug and data directory. No additional access is required.

## 0.25.3 — 14 November 2026

- Read selected P100 object events, orientation and mounting status through Home Assistant. Preserve event types, timestamps and rapid separate actions.
- Keep detection switches as settings, and object falls distinct from any human-health interpretation.
- Preserve existing credentials, entity selections, local opt-out, feature choices, app slug and permissions. No new privilege or automatic mode change.
- Object events need the matching Belmelo backend and Home Assistant’s native MQTT device actions. Actual sensor mode, calibration and physical checks remain separate.

## 0.25.1 - 11 November 2026

Belmelo name, approved logo and setup wording. Existing app slug, pairing, saved device selections, local opt-out and permissions are retained. No new device access is introduced.

## 0.25.0 — 26 October 2026

- Optional person-owned Out and about location sharing through Belmelo.
- GPS device discovery requires an explicit two-minute search.
- Private reports follow each person’s chosen source, recipients and summary preference.
- Home/away mode sends no coordinates; approximate mode shares only a rounded latest point.
- Reuses the existing settings poll; no additional idle worker or HTTP polling.
- Preserves the app slug, credentials, selections, local opt-out and settings revision.
- Software checks are separate from physical phone/Green commissioning.

## 0.24.0 — 26 October 2026

- Uses existing Home Assistant network discoveries for a person-confirmed, input-free integration setup. No brand-specific connectors, Wi-Fi provisioning or credential forwarding.
- Additional sign-in, QR, key or hardware approval pauses setup. Controls, cameras, personal sharing and selected readings keep their own existing confirmation.
- Requests expire with the current authorised search. Dispatch is recorded before the one local configuration write; uncertain outcomes and restarts never replay it.
- Runs only during an active connected-device search, with no extra idle polling. Existing credentials, selections, settings and opt-out are retained.
- Software checks are separate from physical Green, phone and device commissioning.

# 0.23.1

- Preserve selected media app and audio input labels without treating app menus as playback.
- Clear context when off or unavailable; reject URLs and control characters.
- Retain 0.23.0 monitoring, local selections, sharing choices and control timing.

# 0.23.0 · 25 October 2026

- Add isolated, read-only system checks every five minutes and during updates.
- Report Home Assistant and available firmware versions, integration health and missing selected entities without device names, values, network details or credentials.
- Preserve all existing enrolment, selections, settings, permissions and controls. No additional connector privilege or feature checkbox.
- Requires the deployed Belmelo system-health endpoint for enhanced monitoring. Physical Green and Zigbee commissioning remains separate.

## 0.22.1

- Preserve the 30-second group capability renewal required by the existing 90-second server lease, independently of the push channel. Group controls remain available throughout quiet periods.
- Retain the event-driven command optimisation and usage counters introduced in 0.22.0.

## 0.22.0

- Use the authenticated command push channel without repeated empty HTTP polls. The server recovers missed events within two seconds; loss of the channel restores half-second polling.
- Keep sensor upload, alert and media update timings unchanged. Stop repeat empty media publications and reduce repeated light capability advertisements only on a healthy channel.
- Piggyback cumulative numeric HTTP usage counters on existing uploads once a minute. No device values, headers, URLs, recordings or credentials are retained by the meter.
- Preserve local device selection, opt-outs, stored credentials and feature settings across upgrades.

# 0.21.0 — shared light controls, 23 October 2026

- Report bounded colour and white-temperature capabilities and current settings alongside brightness.
- Negotiate grouped-light protocol v2 for shared brightness, colour and white-tone adjustments. Recheck every member and send one exact Home Assistant light action.
- Preserve legacy group on/off, v1 journal receipts, pairing, selections, permissions, local opt-out and settings. Never replay an uncertain action.
- Requires the matched shared-light-controls app/backend; physical checks remain separate.

# 0.20.0 — control response, 23 October 2026

- Reuse outbound HTTP connections and add a separate persistent Home Assistant action socket. Never resend an action after an uncertain socket or HTTP response.
- Collect only available command slots and let independent device/media requests progress without waiting for an earlier batch to finish.
- Receive private, paired-connector wake-up hints as soon as durable commands are queued. Keep recovery polling and existing final permission checks; no credentials or command parameters travel in hints.
- Prefer the connected Home Assistant state stream for local checks, preserve assumed-state distinctions, and report bounded numeric stage timings.
- Keep existing pairing, selected devices, permissions, management opt-out, feature choices, app slug and data directory. Older backends retain legacy polling.
- Requires the matched control-response backend. Publishing does not install this update on a home or establish physical response timing.

# 0.19.0 — integration discovery, 23 October 2026

- Project Home Assistant’s pending integration discoveries into the authorised, expiring device setup session in Belmelo.
- Send only an opaque discovery key, display name and integration name. No forms, addresses, credentials or source readings are included.
- Use the fixed read-only `config_entries/flow/progress` command. Finish initial integration and account setup in Home Assistant; never configure a discovery from a cloud directive.
- Preserve the existing pairing, selected entities, permissions, management opt-out, feature choices and settings revision. Older Belmelo backends and optional discovery failures leave existing readings and controls working.
- Local software and permission checks are separate from physical commissioning. Publishing this version does not install it on a home.

# 0.18.1 — maintenance release candidate, 19 October 2026

- Version alignment for the existing 0.18.0 grouped-light connector. No new device features or physical behaviour changes are claimed.
- Keep the existing slug, /data/homekind, pairing, selected entities, permissions, management opt-out and settings revision unchanged.
- Requires successful connector software checks and both architecture builds before publication; physical grouped-light behaviour and pilot installation remain separate verification steps.

# 0.18.0 — grouped-light release candidate, 18 October 2026

- Add an optional negotiated, one-use coordinated light lane. Check every locally selected member before one Home Assistant light action and keep partial or uncertain results distinct from confirmation.
- Persist intent and scoped receipts before authorisation; lost responses and restarts cannot repeat physical dispatch. Existing readings, individual controls and settings continue if this optional backend is unavailable.
- Retain the same app slug, data directory, pairing, local selection, settings revision and opt-out. No new routine Home Assistant checkbox or privileges.
- Requires the matched authorised Belmelo group backend and current room permissions. This candidate is not evidence of an installed pilot update, native radio broadcast, physical simultaneity or voice commissioning. The separate voice-light adapter remains unstarted pending the complete voice setup/pipeline release.

## 0.17.0 — 17 October 2026

- Send changed readings promptly without re-uploading every quiet device for each event. Keep a separate ten-second observation heartbeat so quiet readings stay current during busy periods.
- Reduce the upload burst floor from one second to half a second, within the existing 120 requests/minute bound.
- Separate media playback uploads, commands and favourite discovery. Live media changes wake the publisher; slow browsing or a control request cannot block playback readings.
- Reset Home Assistant reconnect backoff after a healthy session so later brief outages do not inherit an older thirty-second retry delay.
- Preserve the app slug, pairing, selected devices, settings revision, management opt-out and all existing permissions. No new feature checkbox or device reporting-rate change.
- P1 five-second detection/seven-second clearing is a separate local commissioning setting. Publishing this update does not configure or wake a physical sensor.

## 0.16.1 — 17 October 2026

- Offer the actual integer fan speed levels derived from its reported percentage step, including three-speed fans. Use the same levels in manual controls, routines and local dispatch validation.
- Retain the device families and consent/permission boundaries introduced in 0.16.0.

## 0.16.0 — 17 October 2026

- Added a guided Wi-Fi/network setup path and an in-app device support guide. Reuse confirmed discovery for devices already integrated through Wi-Fi, Ethernet, Bluetooth, Z-Wave, Matter or Thread; initial network/vendor commissioning remains integration-specific.
- Added curtains/blinds, fans and heating/cooling displays, supported controls and routine actions. Devices advertise their actual actions, modes, ranges, steps and units. Curtain position is 0% closed to 100% open. Stop remains available during a pending movement.
- Added light brightness where supported, and expanded environmental, utility and safety sensor classes. Added status and routine conditions for locks, access covers, valves, humidifiers, water heaters, alarm panels, sirens and mowers.
- Added routine reading fields for position, tilt, brightness, fan speed, current/target temperature, humidity, HVAC activity and recent button/doorbell events. Health remains excluded from household routines.
- New actions use the same expiring, single-dispatch leases and room permissions as existing controls. Validate actual local capabilities after authorisation; never retry an uncertain physical request or label stop physically confirmed.
- Preserve pairing, selections, management enrolment and feature choices. No extra Home Assistant feature checkbox. Bound richer upload batches to the existing API limits.
- Automated app, database, connector and architecture checks remain separate from physical commissioning.

## 0.15.0 — 17 October 2026

- Add supported devices from Belmelo: discover existing Home Assistant devices, or open a bounded joining window on a locally verified ZHA or Zigbee2MQTT network.
- Require explicit reading, name and room confirmation before expanding the local selection; preserve existing pairing and feature choices without another routine HA checkbox.
- Verify current sign-in, home administration, identity fingerprints and local settings again before pairing or enrolment. Cancelled or expired additions are paused and rejected completions roll back new local selections.
- Keep controls, camera viewers and personal health consent separate. Metadata contains no state values, media addresses or credentials.
- Keep the optional onboarding worker independent from ordinary readings. Recover interrupted enrolment receipts without repeating a pairing request.
- Automated UI, API, database, upgrade and container checks are separate from the required physical commissioning.

## 0.14.0 — 17 October 2026

- Added one-time local enrolment for managing feature choices in Belmelo.
- Retains pairing, sensor selections and existing permissions through upgrades.
- Validates bounded feature changes against the local selection and settings revision. Local changes invalidate pending requests.
- A separate settings worker keeps configuration outages from interrupting home readings and controls.
- Legacy installations stay under local management until explicitly enrolled. Personal health consent and approved camera viewers are unchanged.
- Software migration and permission checks are automated. Physical Green commissioning remains required. Automatic fleet rollout and rollback are separate work.

## 0.12.0

## 0.13.0 — Free radio and household favourites

- Discover free Radio Browser stations through Home Assistant, using the home's country and Australian presets where available.
- Play a selected station on an explicitly opted-in compatible media player. Station identifiers and stream addresses stay local; Belmelo receives only public labels and opaque keys.
- Keep station discovery independent of sensor updates and playback commands. Missing radio setup or an unavailable directory leaves existing controls working.
- Share up to three radio favourites across the household; changes use verified owner access in Belmelo.
- Preserve existing pairing, selected devices, Sonos favourites, health imports and light/plug control mode.

- Added a separate local media-player control choice, off by default.
- Compact room panel supports now playing, play/pause, volume and up to three favourites where supported.
- Media addresses and artwork stay in Home Assistant; track names are not written to history.
- Commands use expiring, permission-checked, one-time leases; media failures do not block sensors.
- Existing pairing, light/plug mode, camera choices and sensor selections are preserved.

## 0.11.0

- Added Belmelo-owned local CSV and JSON health-report imports, with explicit column mapping, preview and confirmation before creating HA readings.
- Kept only selected daily steps, sleep duration and resting heart rate; preserved file provenance and original dates.
- Kept Garmin passwords out of the app. Automatic Garmin sync is unavailable until approved API access is configured.
- Retained existing personal consent gates; expired local copies and handled source removal through Home Assistant outages.

## 0.10.1

- Aqara/Zigbee2MQTT buttons connect to their existing Home Assistant action inputs without a forwarding automation.
- Added triple press and native button action-name normalisation.
- Kept rapid presses as separate observations; ignored retained MQTT messages and duplicate legacy forwarding.
- Added direct button connection feedback and corrected press readings inherited from battery diagnostics.

## 0.10.0 — 17 October 2026

- Read selected vacuum cleaning/docked states and normalised physical button events.
- Offer a separate, explicitly selected button press input; its battery remains maintenance.
- Support stable MQTT device triggers through a local Home Assistant automation, with a fixed action allowlist and replay checks.
- Keep existing pairing, selections, weather, camera settings and read-only controls.
- Belmelo guided commissioning now records starting state, action and return; actual household tests remain to be completed.

## 0.9.0 — 16 October 2026

- Separate, opt-in camera allowlist; existing sensor selection and pairing are retained.
- Independent WebRTC signalling worker; media and camera credentials stay out of cloud storage.
- Viewer permissions, resident pause, expiry and access revocation are enforced server-side and locally.
- The pilot camera database and endpoint are active. Physical camera and Green commissioning is still required.

# Changelog

## 0.8.0 — 16 October 2026

- Share locally selected Home Assistant weather sources, including BOM integrations.
- Show current conditions, temperature and humidity in Belmelo Local information.
- Keep forecast history, location attributes, media and provider tokens local.
- Retain pairing, device selections, light controls and fast updates.

## 0.7.0 — 16 October 2026

- Discover camera status, event and binary doorbells, and supported numeric health sensors.
- Strip camera/video access tokens and URLs; live video stays in Home Assistant.
- Report real doorbell rings without replaying old timestamps or repeated heartbeats.
- Upload personal health values only for an explicitly connected, consenting person.
- Keep personal health separate from household devices, history and summaries, with category sharing and seven-day latest-reading expiry.
- Retain existing media readings, light controls, pairing, selections and fast updates.

## 0.6.0 — 16 October 2026

- Include media players in discovery and selected readings: TVs, speakers, receivers and projectors.
- Share standard playback states for simple Belmelo room readings and activity summaries.
- Keep titles, artists, artwork and media URLs out of shared readings.
- Playback remains read-only and does not add a notification for every state change.
- Retain pairing, sensor selections, existing light controls and fast live updates.

## 0.5.0 — 16 October 2026

- Handle light commands independently from sensor uploads; up to three leased commands run together.
- Wake uploads on readings and coalesce bursts to at most one upload per second.
- Save each heartbeat as a batch, avoiding a disk flush for every cached device.
- Stop pending service calls when settings change or connector access ends.
- Retain pairing, device selections, read-only defaults and confirmation of actual device states.

## 0.4.0 — 16 October 2026

- Add an explicit local switch for light and plug controls; read-only remains the default.
- Keep current pairing and selected devices when changing control mode.
- Recommend useful readings, add bulk selection, and keep other supported settings optional.
- Include Home Assistant entity categories for Belmelo display defaults.


## 0.3.1 — 15 October 2026

- Restore the Supervisor environment when starting under s6 so the setup screen can open on Home Assistant Green.
- Verify the actual container entrypoint on ARM and amd64, including unauthorised Ingress rejection.

## 0.3.0 — 15 October 2026

- Home Assistant repository layout for installation from the App store.
- Branded, phone-friendly Ingress setup with sensor checkboxes and connection status.
- Setup starts without a pairing code, and preserves existing app credentials.
- Enforced read-only phone setup, bounded requests, CSRF checks and Supervisor-only Ingress access.
- Save an empty selection to pause; sensor selection and credentials remain local.
- Temporary outages retry automatically; refused pairing waits for a fresh code.

## 0.2.0 — 14 October 2026

- Explicit entity allowlist, live WebSocket readings, snapshots and bounded outage recovery.
- Read-only default and observation freshness.
