# Hey Belle on December Voice Support

This pilot is for a Home Assistant Green running Core 2026.12 and an M5Stack Atom VoiceS3R. The Green checks the sound of “Hey Belle” a second time, locates the end of the wake phrase and listens through short pauses in the command. Home Assistant's **Finished speaking detection** setting controls the pause length. Approved actions and the Belle conversation agent still use your existing room pipeline.

## Set up once on the Green

1. Install and start **Belmelo Voice Support (preview)** from the Belmelo app repository. In its log check that the **Verifying** line includes `hey_belle`.
2. In **Settings → System → Labs**, enable **Next generation voice**. Home Assistant uses one Voice Support service per household. If the official Voice Support integration is already connected, switching the whole household to the pilot is a commissioning choice. Keep Labs enabled, remove the existing **Voice Support** integration entry under **Devices & services**, then restart the Belmelo Voice Support app to announce it. Removing an automatically provisioned entry backs up and uninstalls the managed official app. Wait for any official installation in progress to finish before switching.
3. If discovery does not connect, add the **Voice Support** integration, clear the option to use its managed app and enter the hostname shown on the Belmelo Voice Support app's Info page and port **10900**. Keep the service on the internal Supervisor network.

## Update the room microphone

In the device's existing ESPHome `packages:` block replace the `hey_belle:` line with the line below. Keep the existing M5Stack package and device credentials. The package includes the Voice Preview Edition wake-audio components for ESPHome Device Builder 2026.11.2.

```yaml
  hey_belle: github://HomeKind-aw/-homekind-home-assistant/firmware/atom-voices3r-hey-belle-preview.yaml@main
```

Install wirelessly on the intended Atom. Each paired compatible microphone negotiates support with the same Green. Existing wake-word and mute choices persist. At the default sensitivity the Atom passes quieter candidates to the Green when verification is available. It restores the earlier threshold when that connection closes. An unrecognised active wake phrase on a satellite turns off verification for that satellite. The previous Belle capture path remains available when the Green has not requested wake audio.

## Check in your room

Say “Hey Belle, turn off the living room lights” as one sentence. The microphone log should report **Home Assistant accepted the wake word**. In the Assist trace, check that speech-to-text includes the first word of the command, that the light changes, and that the spoken acknowledgement plays. Then use a granted follow-up, such as “and turn them on again”. Also try a short pause halfway through “add milk … to the shopping list”. Household verification still needs a real microphone and speaker. The two detectors can both mistake similar TV dialogue for a wake word.

Wake verification runs on the Green. The normal setting keeps recordings off. The inherited Voice Support debug page lets a household choose to retain wake audio locally for diagnosis. Command transcription still uses the selected Belmelo speech service.

On its first start the app downloads Home Assistant's roughly 174 MB English neural speech model. Until the download finishes, the bundled verifier can already check Belle. A log entry saying **Second opinion and placement ready** shows the extra check is available. When two paired microphones hear the same request, the service coordinates which room answers.

## Return to the earlier setup

Reinstall the previous `hey_belle:` package on the microphone. To restore the official service, stop the Belmelo Voice Support app, disable its start on boot, remove its Voice Support integration entry, then turn the Labs feature off and on to provision the official service. The existing Belmelo pairing, pipelines and device permissions are separate.
