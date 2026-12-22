FROM ghcr.io/ohf-voice/app-voice-support:0.3.1@sha256:2b3b4093a93b00de7c09a0634b87def38479fcc281f3d66ef734a71fa6898952
WORKDIR /usr/src/voice
COPY hey_belle.yaml belle.py voice_check.py ./
ADD hey_belle_graph.tar.xz ./var/wake-train/en_US-rhasspy/hey_belle/
COPY --chmod=755 voice-run /etc/s6-overlay/s6-rc.d/voice/run
COPY custom_components /opt/belmelo/custom_components
COPY installer.py /opt/belmelo/installer.py
COPY wake_words /opt/belmelo/wake_words
WORKDIR /
