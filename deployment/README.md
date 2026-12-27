# Isolated deployment manifest

See [Self-hosting](../docs/self-hosting.md). The Compose manifest intentionally
has no network, published ports, container socket, host repository mounts,
or runtime credentials. This is a private SQLite/dashboard packaging foundation,
not remote deployment or a full runner. Do not edit the manifest to expose
the old local dashboard over a network. Use the separately provisioned TLS
private service at host loopback where available and follow its own boundaries.

This directory is part of the Agent HQ source distribution under its existing
license; local source attribution is retained in the image.
