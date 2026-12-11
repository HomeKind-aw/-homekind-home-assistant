# Replaying room speech

Run `room_replay.py clips --generate` with FFmpeg built with libflite, then `room_replay.py clips --url http://127.0.0.1:10900` against a local test instance. It submits synthetic PCM through the same websocket protocol Home Assistant uses. The two negative runs must end before transcription. The addressed run, paused shopping command and subsequent unaddressed follow-up must end while the input socket is still open.

To regenerate the decoder archive, check out OHF-Voice/app-voice-support at `e8529c5cd41e8a9cc09f6f9ea9dde606a1c56f1c`, stage the rhasspy tools and model as described in its Dockerfile, and from its `voice_support` directory run `PYTHONPATH=. python /path/to/belmelo_voice_support/build_graph.py --archive /path/to/belmelo_voice_support/hey_belle_graph.tar.xz`. The graphs use the upstream acoustic model and a published phrase grammar. No household audio is present in the archive.
