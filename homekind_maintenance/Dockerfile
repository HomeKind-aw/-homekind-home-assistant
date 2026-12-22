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
# Use one hash-pinned pure-Python wheel on both architectures. Keep the manager's
# code, support code and tunnel binary root-owned and read-only to both helpers.
RUN apk add --no-cache python3 py3-pip ca-certificates tzdata && \
    python3 -m venv /opt/care && \
    /opt/care/bin/pip install --disable-pip-version-check --no-cache-dir --no-deps \
      'https://files.pythonhosted.org/packages/6f/28/258ebab549c2bf3e64d2b0217b973467394a9cea8c42f70418ca2c5d0d2e/websockets-16.0-py3-none-any.whl#sha256=1637db62fad1dc833276dded54215f2c7fa46912301a24bd94d45d46a011ceec' && \
    chmod -R a+rX,go-w /opt/care
COPY --from=download /cloudflared /usr/local/bin/cloudflared
COPY maintenance.py pairing.py windows.py window_sync.py window_runtime.py system_updates.py update_activity.py update_diagnostics.py recovery_ui.py care_health.py local_setup.py /opt/homekind/homekind_maintenance/
COPY support/*.py /opt/homekind/homekind_maintenance/support/
RUN chmod -R a+rX,go-w /opt/homekind && chmod 0755 /usr/local/bin/cloudflared
WORKDIR /opt/homekind
CMD ["/command/with-contenv", "/opt/care/bin/python", "-u", "-m", "homekind_maintenance.support.launcher"]
