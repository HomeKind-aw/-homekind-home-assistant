# Hey Belle for the M5Stack Atom VoiceS3R

7 December 2026 · Opt-in firmware pilot

## Install on an existing microphone

In ESPHome Device Builder, edit the existing Atom VoiceS3R device. Under its existing `packages:` heading, place this line at the same indentation as `atom_voice:`. Replace any earlier `hey_belle:` line.

```yaml
  hey_belle: {url: https://github.com/HomeKind-aw/-homekind-home-assistant.git, ref: belle-voices3r-pilot, file: firmware/atom-voices3r-hey-belle.yaml, refresh: always}
```

Save and select **Update → Wirelessly**. This line checks for the latest pilot firmware each time you build. The microphone keeps its Wi-Fi and pairing settings. After the 8 December update, its log includes `ready chime firmware 2026-12-08`. A detection produces a separate log event. Fresh satellites default to Belle. Saved selections, including muting the microphone, continue to apply.

## Asking a question and making a second request

With the 8 December responsiveness update, say “Hey Belle”. The short chime means Home Assistant has started listening. Then say your command. If Belle is speaking, say “Hey Belle” again. The microphone can stop the spoken reply and will chime when ready for the next command. If it is still processing the first command, it briefly waits for that command before taking the next one. The wake sound follows the device’s existing preference.

## Detector and replay results

The detector uses the signed feature values produced by ESPHome. It corrects the input scale in the original classifier and adds classifiers trained on short calls and on speech mixed with other voices. The background-trained classifier requires corroboration from the other classifiers. Detection uses the satellite's voice activity gate. Household recordings were excluded from training.

The default averages eight outputs at a threshold of 247 out of 255. Local TensorFlow Lite Micro replay of the exported weights produced the following results.

| Test | Result |
| --- | --- |
| Standalone calls from 12 synthetic test voices | 45 of 48 detected |
| Commands immediately following the phrase, same voices | 32 of 36 detected |
| Similar and unrelated spoken phrases | 4 false detections in 168 attempts |
| Film soundtracks outside the training portion | 0 false detections in 154 minutes |
| Two radio plays | 1 false detection in 58 minutes |
| Audiobook readers outside the training set | 2 false detections in 80 minutes |

These figures describe offline replays. Speech competing with nearby dialogue is still harder to detect. Testing a physical microphone in a room includes acoustic placement, its audio processing and the command path to Home Assistant.

To replay a local 16 kHz mono PCM WAV, use `firmware/replay_wake_word.py` with the wake manifest and the VAD manifest from the device build. Include room tone before the first phrase to allow normal startup. The script uses NumPy, `pymicro-features==2.0.2` and the TensorFlow Lite Micro Python runtime. It runs locally without sending the recording anywhere.

Model SHA-256: `c92b3a4ffd9d19a0f3a2fd8d2a64f76c68866a6388adc09613b23671776124a0`.

## Credits

- The original Belmelo weights, microWakeWord software, and earlier data sources are documented in [the original model notices](../../../belmelo_voice_setup/wake_words/NOTICES.md). These weights are released under the [Apache 2.0 licence](../../../belmelo_voice_setup/wake_words/LICENSE.model.txt).
- Synthetic speech for the additional detector used the [Piper LibriTTS-R medium voice](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_US/libritts_r/medium) and [Piper VCTK medium voice](https://huggingface.co/rhasspy/piper-voices/tree/main/en/en_GB/vctk/medium). Source corpora include [LibriTTS-R](https://openslr.org/141/) and [VCTK](https://doi.org/10.7488/ds/2645).
- Background speech included [LibriSpeech](https://www.openslr.org/12/) by Panayotov, Chen, Povey and Khudanpur, used under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Audio was resampled, augmented and converted into acoustic features.

- Mixed-background training used the first portion of the 1968 film *Night of the Living Dead*. Acoustic testing excluded those 48 minutes and the two additional audiobook readers used to identify false triggers.
