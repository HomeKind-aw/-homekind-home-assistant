FROM ghcr.io/ohf-voice/app-voice-support:0.3.1@sha256:2b3b4093a93b00de7c09a0634b87def38479fcc281f3d66ef734a71fa6898952
WORKDIR /usr/src/voice
COPY hey_belle.yaml ./
ADD hey_belle_graph.tar.xz ./var/wake-train/en_US-rhasspy/hey_belle/
COPY build_graph.py /usr/src/voice/build_graph.py
# Keep the stock server and launch options. Register Belle for neural checks
# and placement as well as for the always-available Kaldi verifier.
RUN mv voice/__main__.py voice/upstream_main.py
COPY belle_main.py voice/__main__.py
# A matching manifest uses the bundled graphs. A stale archive fails this build
# because the released image deliberately omits the Kaldi trainer.
RUN python3 build_graph.py && python3 -m voice --build-graphs
