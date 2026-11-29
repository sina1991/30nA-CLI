# 30nA-CLI v1.0.0-rc.9

- Each standard root Ubuntu installation starts an authenticated HTTPS panel for its own VPS. The installer prints its URL and provisions a self-signed TLS certificate and a per-server password on first use.
- New panels select an available port starting at 9443. Existing panels retain their configured port unless the installer is given an explicit replacement.
- The dashboard shows registered hosts, ready tunnels, listeners, active services, and Telegram status. Dedicated pages expose the supported host, tunnel, service, and Telegram service operations.
- Telegram adds owner-only inline menus, readable reports, and an IP view that distinguishes assigned addresses, observed internet egress, and the Telegram route.
- Tunnel and port lists default to compact output. Use `-FULL` for the previous diagnostic format and `-json` for structured records.

See the [web panel guide](WEB_PANEL_GUIDE.md), [CLI guide](CLI_USER_GUIDE.md), and [acceptance evidence](RELEASE_ACCEPTANCE.md). To install this exact release, check out its tag and run `bash install.sh`. Bootstrap follows `main`.
