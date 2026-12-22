# Backup and recovery on a Green

22 December 2026 · Pilot installation

Belmelo Care keeps local recovery points before system updates. A separate Home Assistant automatic backup protects against loss of the Green itself. A second destination needs the household’s approval and its own storage connection. Care never chooses a provider, buys storage, downloads an archive or sends recovery keys to staff.

## Set up once at the home

1. **Choose independent storage.** Use an existing household network share on another machine if available. In Home Assistant, go to **Settings → System → Storage → Add network storage** and choose **Backup** as the usage. Confirm the share is available. Alternatively, select an existing approved backup provider in Home Assistant. Home Assistant Link holds one encrypted copy up to 5 GB. No new subscription is required to use a network share.
2. **Keep the emergency kit safe.** Go to **Settings → System → Backups → Set up backups** and download the emergency kit. Keep it somewhere private that you can access if the Green fails, separate from the archive. A Care system-update backup has its own password in **Belmelo Care → Open Web UI → Backup recovery**. Keep that matching password separately if relying on that copy. Never put either key in a support message.
3. **Set the schedule.** Choose **Custom**, or use **Automatic backup → Configure backup settings** for an existing schedule. A suggested pilot setting is daily at 12.30 am local time, outside the 2–5 am update window, with three local and seven remote copies where capacity and provider retention allow. Allow enough time for the upload to finish before maintenance.
4. **Select the data and locations.** Include settings, history, the required apps and their data. Confirm the household’s choice about any media and shared folders. A full archive includes all folders, which may hold private files. If only some folders are authorised, keep the limited backup and record its scope. In **Locations**, keep a local copy and turn on the separate destination. Check **Encryption** on each location.
5. **Prove delivery.** Select **Save and create backup**. After the upload finishes, inspect the copy at the second destination and confirm its time, size, encryption and contents in Home Assistant. Check again after the next scheduled run. For an encrypted export, choose the encrypted download option explicitly. A normal download can be decrypted in transit to your browser.
6. **Check Care.** In **Belmelo Care → Open Web UI → Check backups, updates and system health**, review the full backup age, independent copy, next scheduled run and any failed backup event. Keep using **Backups** to check an individual destination.

Care checks the two most recent eligible independent full archives reported by Supervisor. It requires matching identity and time, Home Assistant and its history, a non-empty protected copy and an active CIFS/NFS backup share or Link location. A newer local maintenance backup does not hide an earlier network copy. A daily copy older than 36 hours prompts review in the pilot. Care only sees what Supervisor and the standard backup sensors report. A renamed sensor, a provider outside Supervisor, a partial archive or a local USB drive needs manual confirmation. These checks are local and on demand. They provide no proof of a successful restore.

## Optional local reminder

To show one notification in Home Assistant when a backup fails, create an empty automation, open **Edit in YAML**, paste the following and save. Confirm that the event entity matches this installation. This listens to automatic, manual and pre-update backup failures and creates no extra backup schedule.

```yaml
alias: Belmelo backup review
description: Let the home administrator know when Home Assistant reports a failed backup
triggers:
  - trigger: event.received
    target:
      entity_id: event.backup_automatic_backup
    options:
      event_type:
        - failed
actions:
  - action: persistent_notification.create
    data:
      notification_id: belmelo_backup_review
      title: Check your last backup
      message: Open Settings → System → Backups and check the destination before relying on this copy.
mode: single
```

## Rehearse recovery with an installer

Use a spare Green and a fictional test household first. Keep the working Green unchanged. Restoring a real home can restart automations, restore tunnel credentials or trigger cloud connections. Only use a copy of a real home with approval, separate from its devices, radio network, live services and staff support. Allow the spare access to required system and app downloads. Stop if that isolation cannot be maintained.

- Check that the spare is healthy in Observer and has more capacity than the source, including at least 2 GB free after upload. Record the test start time.
- Retrieve the encrypted copy from independent storage. At onboarding choose **Restore from backup**, supply the matching key locally and wait for completion. Keep power connected. Check Observer for progress if necessary.
- Confirm the expected Core and app versions, a normal start, the test configuration, history, rooms and devices. Exercise a test sensor and one permitted local routine. Check that a previously withdrawn sharing choice stays withdrawn before reconnecting any service. A restore can bring back earlier settings.
- Record the backup time, destination type, restore duration and outcomes. Omit passwords, household activity and private identifiers. Keep the spare isolated until duplicate registrations and restored credentials have been dealt with. If a check fails, retain the source and investigate before replacing hardware.

[Home Assistant backups](https://www.home-assistant.io/common-tasks/general/backups/) · [Automatic backup events](https://www.home-assistant.io/integrations/backup/) · [Supervisor backup metadata](https://contributors.home-assistant.io/apps/supervisor-api/backups/)
