# Replaying room speech

Run `room_replay.py clips --generate` with FFmpeg built with libflite, then `room_replay.py clips --url http://127.0.0.1:10900` against a local test instance. It submits synthetic PCM through the same websocket protocol Home Assistant uses. The two negative runs must end before transcription. The addressed run, paused shopping command and subsequent unaddressed follow-up must end while the input socket is still open.

To regenerate the decoder archive, check out OHF-Voice/app-voice-support at `e8529c5cd41e8a9cc09f6f9ea9dde606a1c56f1c`, stage the rhasspy tools and model as described in its Dockerfile, and from its `voice_support` directory run `PYTHONPATH=. python /path/to/belmelo_voice_support/build_graph.py --archive /path/to/belmelo_voice_support/hey_belle_graph.tar.xz`. The graphs use the upstream acoustic model and a published phrase grammar. No household audio is present in the archive.

## Soundtrack replay, 11 December 2026

For a separate two-detector check, we synthesised two continuous sentences with Piper's `en_GB-alan-medium` voice: “Hey Belle turn off the living room lights” and “Hey Belle add milk to the shopping list”. We mixed the sentences over the 16 kHz mono downmix of Blender Foundation's [Tears of Steel](https://mango.blender.org/production/tears-of-steel-download-watch/) at offsets of 90, 180, 300, 450 and 600 seconds, at 5 and 10 dB speech-to-background ratios. Each mix went through the released int8 Belle model and ESPHome feature scaling, then the real Voice Support service with the actual first detection timestamp and 1.5 seconds of preceding audio.

Of the same 20 mixes, 12 reached the end of speech at the earlier cutoff of 247/255 and 19 at the verified-mode cutoff of 210/255. The film alone produced two candidates at 210 over 12 minutes 14 seconds. The Green-side model rejected both. These are digital replays with one synthetic speaker, without a physical microphone, room acoustics, transcription, action execution or reply playback.

We also held back a second UK voice (`en_GB-alba-medium`) and five different film excerpts. It requested the living room TV and shopping list at the same two noise levels. With the new Atom setting, 10 of 20 reached the end of speech using Kaldi alone and 16 of 20 with Parakeet loaded. Parakeet can revisit uncertain sounds and place the command boundary. A rejection for a soundalike stands.
