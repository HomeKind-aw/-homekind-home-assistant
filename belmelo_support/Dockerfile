FROM ghcr.io/home-assistant/base@sha256:8fde4170393bdf7a121ea4d6e34b417e1d0b90125948459f9f9f70cdf5d77c16 AS download
ARG BUILD_ARCH
RUN set -eu; \
    case "$BUILD_ARCH" in \
      amd64) platform=amd64; digest=758796d8fdea3c095a6899865e50a7a80b99d12d63a6e0e881ac14dcb1da51c2 ;; \
      aarch64) platform=arm64; digest=4dcab96c353485a9b7f3919c2762f2875560553469460c821a696b6f16e2d947 ;; \
      *) exit 1 ;; \
    esac; \
    apk add --no-cache curl ca-certificates; \
    curl -fLsS --proto '=https' --proto-redir '=https' --retry 2 -o /cloudflared \
      "https://github.com/cloudflare/cloudflared/releases/download/2026.12.2/cloudflared-linux-$platform"; \
    echo "$digest  /cloudflared" | sha256sum -c -; chmod 755 /cloudflared

FROM ghcr.io/home-assistant/base@sha256:8fde4170393bdf7a121ea4d6e34b417e1d0b90125948459f9f9f70cdf5d77c16
ARG BUILD_VERSION
ARG BUILD_ARCH
LABEL io.hass.version="${BUILD_VERSION}" io.hass.type="app" io.hass.arch="${BUILD_ARCH}"
RUN apk add --no-cache python3 py3-pip ca-certificates && \
    python3 -m venv /opt/support && /opt/support/bin/pip install --no-cache-dir --no-deps websockets==16.0
COPY --from=download /cloudflared /usr/local/bin/cloudflared
COPY support.py local_home.py /opt/support/
WORKDIR /opt/support
CMD ["/command/with-contenv", "/opt/support/bin/python", "-u", "support.py"]
