# Build only from a reviewed, allowlisted git-archive context. Require the
# operator to supply a vetted locally available Python Debian-based image.
# No package downloads, runtime provider tools, or source repository mounts.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ARG SOURCE_REVISION
LABEL org.opencontainers.image.title="Agent HQ" \
      org.opencontainers.image.source="https://github.com/romanov-d/agent-hq" \
      org.opencontainers.image.revision="${SOURCE_REVISION}" \
      org.opencontainers.image.licenses="MIT"
WORKDIR /opt/agent-hq
COPY agenthq/ agenthq/
COPY bin/agent-hq bin/agent-hq
COPY skills/ skills/
COPY hooks/ hooks/
COPY .agents/ .agents/
COPY docs/examples/jinja-markupsafe/ docs/examples/jinja-markupsafe/
COPY docs/examples/toolchain/ docs/examples/toolchain/
COPY toolchain/ toolchain/
COPY plugin.json mcp.json LICENSE CONTRIBUTORS.md ./
# Use numeric non-root UID/GID; volumes receive these private directories on
# first mount. No secrets passed as ARG or ENV.
RUN install -d -m 0700 -o 10001 -g 10001 /var/lib/agenthq /var/lib/agenthq-archives \
    && test -x /opt/agent-hq/bin/agent-hq
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/var/lib/agenthq \
    AGENTHQ_DB=/var/lib/agenthq/workspace.sqlite3
USER 10001:10001
CMD ["python3", "/opt/agent-hq/bin/agent-hq", "ui", "--no-open", "--port", "7788"]
