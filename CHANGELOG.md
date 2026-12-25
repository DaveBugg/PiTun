# Changelog

All notable user-facing changes to PiTun. Full per-release detail lives in the
[GitHub Releases](https://github.com/DaveBugg/PiTun/releases); this file is the
committed summary.

## v1.9.8 — 2026-12-25

- Show provider announcements on subscription cards, including traffic
  limits sent in place of usable nodes. Refreshes keep the previous nodes
  when the provider returns only placeholders.
- Resume interrupted release image and frontend downloads from the last
  received byte, including after restarting the installer. Verify SHA-256
  before using a resumed file. Retry from scratch if the server ignores Range.
- Migration `045` adds an optional provider message to each subscription.
  The first refresh after upgrading populates it if the provider sends one.

## v1.9.7 — 2026-12-25

- Retry failed DHCP and Wi-Fi image builds up to twice using host networking. Existing
  images are kept and running containers are left alone by the build step.
- Refresh the active System DoH worker during upgrades to enforce TLS 1.2
  or newer. Preserve the resolver policy and roll back on startup failure.
- Allow the DNS diagnostic up to 20 seconds to load large routing lists.
  The panel waits up to 45 seconds for the complete result.

## v1.9.6 — 2026-12-25

PiTun detects lost connectivity sooner in Top by speed circles. The dashboard
now shows why a node changed, and the Latest first view shows which route a
device used most recently.

### Failover and monitoring

- Check the active tunnel in speed-ranked circles every six seconds and retry
  every four seconds on failure. Keep the three-check threshold and verify
  the backup before switching. Recovery time depends on standby availability.
- Start health checks after network initialization to avoid counting the
  startup traffic block as a node failure.
- Show the last observed route and device in the Latest first destination view.
  Expanded rows retain the full distribution for the selected period.
- Distinguish scheduled, manual and failover switches in connection history.
  Show failed active checks separately from TCP errors and include the cause
  and failed check count for newly recorded failovers.

### Security and maintenance

- Keep each backend log event on one line in the console, diagnostics and
  operator error log, including messages from child loggers and tracebacks.
- Mask credentials in URLs with multiple colons, preserve separators in pasted
  passwords and show local error hints instead of raw model provider responses.
- Validate the lengths in DNS route diagnostics and require TLS 1.2 or newer
  for new installations of the host DoH helper and its preflight check.
- Keep imported links and parser input out of logs. Use private temporary files
  for Naive configurations and clean up failed writes.
- Update backend and frontend dependencies, including Uvicorn, and CI actions.
  Repeating an artifact upload preserves manually edited release descriptions.

### Upgrading

Migration `044` runs automatically and preserves the existing switch history.
Earlier records have no check counts. No manual configuration changes are required.

## v1.9.5 — 2026-12-24

PiTun now routes a LAN device through a specific node by MAC address even when its IP changes. You can pick devices from a searchable list. This release also fixes a cause of UDP interruptions during Xray restarts.

### ✨ Device routing

- In **Routing → Add Rule → MAC Address**, search by name, IP or MAC. Combine online and offline devices with manually entered addresses. PiTun removes duplicates when saving. The same picker works when editing a rule.
- In Rules mode, transparent IPv4 traffic can follow a MAC rule to a specific node, the active proxy, a balancer or the block action. DIRECT still bypasses Xray. The route explainer now accounts for device exclusions and uses the same private ranges as Xray.
- Changes to the device filter mode and include/exclude policies take effect without restarting Xray. Changing routing set membership still rebuilds both layers.
- Fixed interception of replies before reverse NAT. This could interrupt established UDP sessions on DIRECT devices and separate SOCKS endpoints when the main Xray process restarted.

### 🛠️ Installation and updates

- The installer and updater check whether memory accounting is available. On supported Raspberry Pi OS installations, `--enable-memory-cgroup` backs up the boot configuration and prepares the change for the next manual reboot. PiTun preserves explicit opt-outs in `cmdline.txt`. Normal updates leave boot settings alone.
- Updated `axios` to `1.22.0` and `es-toolkit` to `1.53.1` for security fixes. Removed unused frontend lint dependencies and refreshed the English screenshots.

### ⚠️ Notes on upgrading

- **Review existing MAC rules before upgrading.** Previously ignored actions can now take effect. A missing or disabled node blocks matching traffic. Routing set rules run before global Xray rules.
- PiTun must see the device's MAC on the LAN. Use TPROXY or Both mode. Explicit HTTP and SOCKS connections do not carry the source MAC.
- No database migration is required. Xray stays at `26.11.9`. Expect a short interruption during the upgrade.

[Full comparison with v1.9.4](https://github.com/DaveBugg/PiTun/compare/v1.9.4...v1.9.5)

## v1.9.4 — 2026-12-20

PiTun now helps you choose a LAN subnet, change it with automatic rollback and check nearby Wi-Fi channels before changing your access point.

### ✨ Router and Wi-Fi

- The setup wizard checks for overlapping networks and suggests a free LAN subnet, starting with `192.168.42.1/24` when available. Upgrading keeps your current addresses.
- In **Router → Local network**, preview the new DHCP pool and reservations on supported static NetworkManager setups. PiTun updates the panel certificate under the existing CA. Open the new address and confirm within three minutes or the previous configuration returns automatically.
- Run the **Wi-Fi analyzer** on demand to see radio capabilities, available channel measurements and a recommendation. An optional scan counts nearby networks and can briefly interrupt Wi-Fi. You choose whether to apply the suggested channel.
- Broadcast on **2.4 and 5 GHz** with the same network name and password on compatible hardware. This requires two suitable LAN radios or a radio that supports two simultaneous APs on different channels. Unconfirmed band and channel changes on an existing access point roll back automatically.

### 🛟 PiTun Recovery

- **Home mode** is off by default. On a trusted LAN, an administrator can enable it over HTTPS after changing the default password. When the main panel is down, any device on that LAN can then start services without a key once every five minutes. Database restores always require the recovery key.
- Recovery on port 911 now explains in English and Russian what the owner can do if the panel is unavailable. Save the recovery key in Settings while the panel is working.

### ⚠️ Notes on upgrading

- No manual database migration is required. Xray stays at `26.11.9`. Expect a short interruption while network services restart.

[Full comparison with v1.9.3](https://github.com/DaveBugg/PiTun/compare/v1.9.3...v1.9.4)

## v1.9.3 — 2026-12-18

This release brings **DNS failover**, optional **System DoH** and a bilingual **Recovery** panel to users upgrading from v1.9.1. It also fixes a DNS privacy issue found during the v1.9.2 preview.

### 🛠️ DNS privacy fix

- With System DoH enabled, periodic node checks, speed tests and direct SSH lookups now use the local encrypted resolver. The preview could send server names directly over UDP port 53 even though ordinary system lookups were encrypted.
- Probes retry only configured local DoH listeners. If the service is unavailable, the lookup fails without sending the name to a plaintext resolver. Diagnostics report the path used for the probe.

### ✨ New since v1.9.1

- Choose a **NodeCircle** or **subscription** for DoH, or select a preferred node and a backup pool. PiTun verifies actual DoH responses and returns to a preferred node after two successful checks. Site routes stay independent.
- Trace a DNS lookup and compare it with the website route. Enable **System DoH** to protect supported public IPv4 resolvers on the host. This service connects directly over HTTPS and runs independently of Xray.
- Switch **PiTun Recovery** between English and Russian on port 911. Dashboard and Diagnostics now show host services and the active DNS tunnel. You can copy the default credentials on the sign-in page.

### ⚠️ Notes on upgrading

- No database migration or manual reactivation of System DoH is required. Xray stays at `26.11.9`. Existing LAN addresses and DNS selections are preserved.
- Both encrypted host DNS and client DNS failover are opt-in. Unsupported resolvers and custom domain exceptions can follow different routes. Some client lookups may time out during failure detection. Expect a brief interruption when services restart.

## v1.9.2 — 2026-12-18

PiTun can keep client **DNS over HTTPS** working when a proxy stops answering. You can also encrypt the box’s own DNS requests and see which route a domain lookup uses.

### ✨ DNS routing and failover

- Choose a **NodeCircle** or **subscription** for automatic DoH selection, or keep a preferred node and choose a backup pool. PiTun checks actual DoH responses and returns to the preferred node after two successful checks.
- During failover, the DNS tunnel stays within the selected pool. It does not silently switch to direct DNS. Site traffic and domain exceptions retain their own routes. Some requests can time out while PiTun detects a failure.
- The DNS page shows the current node and lets you trace a lookup. Diagnostics distinguish the DNS path from the route used to reach the website.
- **System DoH** is an optional host service for supported public IPv4 resolvers. It connects directly over HTTPS, independently of Docker and the client DNS tunnel.

### 🛠️ Recovery and monitoring

- Switch between English and Russian in **PiTun Recovery** on port 911. The selected language stays in the page URL when you refresh.
- Dashboard and Diagnostics show CPU and memory for Recovery, System DoH and the active DNS tunnel. Host services are counted separately from containers.
- Copy the default username or password from the sign-in page with one click.

### ⚠️ Notes on upgrading

- No database migration is required. Xray stays at `26.11.9`. Expect a short connection interruption while services restart.
- DNS failover and System DoH are opt-in. Review the primary resolver, fallback and domain exceptions on the DNS page. If you change the host’s DNS servers, check coverage and re-enable System DoH to update its rules.

## v1.9.1 — 2026-12-17

PiTun starts Wi-Fi in a predictable order after a reboot and keeps **Recovery** responsive when the host is slow to report network addresses. This release also brings **Recovery** and optional **LAN leak protection** to users upgrading from v1.8.7.

### ✨ What's new

- **Wi-Fi startup.** PiTun waits for the selected radio to leave client mode and prepares the LAN before starting the access point. It checks the channel, link state and bridge forwarding where applicable. A wireless-only LAN keeps its gateway address.
- **Recovery during a network fault.** A slow address check runs separately from the emergency page. Recovery stops listening on removed addresses and expires unverified bindings after 20 seconds. Confirming the network again restores access.
- **Coming from v1.8.7?** Repair invalid Xray configurations from the dashboard. If Docker or the panel fails, use the independent Recovery service at `https://<box-ip>:911/` on the trusted LAN. Settings also offers DNS redirection, IPv6 forwarding protection and optional controls for encrypted DNS.

### 🔧 Under the hood

- The backend starts the access point once during boot. Docker can retry a crashed `hostapd` up to three times. The router watchdog waits for the initial network attempt to finish.
- Background IPv6 checks wait for interface setup. LAN firewall rules apply immediately.

### ⚠️ Notes on upgrading

- No database migration or manual Wi-Fi driver changes are required. Expect a brief network interruption while router services restart.
- Download the recovery key from **Settings** over local HTTPS before an outage. Change the factory password first and keep the key offline.
- LAN leak protection is opt-in. It covers traffic that passes through PiTun, including devices excluded from proxying. Blocking port 853 can interrupt strict Private DNS. The optional DoH address list covers selected resolvers only.
- Xray stays at `26.11.9`.

## v1.9.0 — 2026-12-17

PiTun 1.9.0 adds **Recovery** and optional **LAN leak protection**. You can repair an invalid Xray configuration from the dashboard, reach a separate recovery page if Docker is down, and check whether clients are receiving IPv6 DNS settings from another router.

### ✨ What's new

- **Recover from a proxy failure.** The panel starts independently of Xray. See the failed check, disable an invalid rule, validate the configuration and restart the proxy. The kill switch continues to protect forwarded traffic while you repair the configuration.
- **Reach Recovery on port 911.** A separate host service can start Docker and repair the panel when the normal page is unavailable. Use `https://<box-ip>:911/` on a trusted LAN. The normal local address temporarily leads to Recovery during a sustained outage and returns to the panel after recovery.
- **Protect LAN clients.** Turn on leak protection in Settings to redirect ordinary IPv4 DNS to PiTun and stop forwarded IPv6. You can block DoT and DoQ on port 853 and separately block HTTPS to selected public resolver addresses.
- **Check the network.** Diagnostics and the network setup wizard check the actual IPv6 state and listen for router advertisements. Diagnostics also shows the host and container DNS servers, rule counters and possible unencrypted upstreams.

### 🛠️ Installation and recovery

- Download your per-box recovery key in **Settings** over local HTTPS before an outage. Change the factory password first. Keep the key offline. Recovery requires a working host, a reachable management address and LAN connectivity.
- The installer preserves an existing recovery key. Database restoration requires a usable local snapshot. Keep a separate backup of your database and the matching `.env` file.
- Recovery can check GeoData against the current configuration and help restore compatible local files. The updater distinguishes a proxy failure from an unavailable management service.

### 🔧 Under the hood

- The IPv6 switch checks individual interfaces and handles automatic NetworkManager profiles. A background check detects new interfaces and configuration drift.
- Dedicated firewall rules keep DNS protection independent of the proxy lifecycle. They prevent double interception by TPROXY and block stale DNS flows before a gateway can send a route redirect.

### ⚠️ Notes on upgrading

- LAN leak protection is off by default. When enabled it also applies to devices excluded from proxying. Strict Private DNS may stop working if you block port 853. The optional DoH IP list covers selected resolvers only.
- PiTun can enforce policy only on traffic that reaches the box. In a shared LAN, clients may reach another router directly. Check the dashboard for IPv6 gateway and DNS warnings.
- The bundled Xray version remains `26.11.9`.

## v1.8.7 — 2026-12-17

PiTun 1.8.7 replaces **Domains** with **Statistics**. See which destinations a device tried to reach, which route Xray selected and where connection errors occurred.

### ✨ What's new

- **Destinations** opens first. Filter the last 24 hours or 7 days by traffic source, device, route or destination. Expand a domain or IP to compare attempts and errors by device, node and port. Create or extend a routing rule from an observed destination.
- **Devices** links directly to the selected client's report. You can also search by name, IP or MAC in Statistics. The box's own connections appear separately. If the source is ambiguous, PiTun leaves it unidentified.
- **Overview** shows traffic by outbound route alongside DNS counts. **Connections** lists active public TCP peers of the main Xray process and shows possible node matches.
- **DNS filters** exclude exact node addresses by default, including nodes from subscriptions. Other names in the same zone remain visible. You can hide individual names or stop counting them.

### 🛠️ Install / UX polish

- Existing `/domains` bookmarks redirect to `/statistics`. The built-in guide explains how to read each report and how to enable collection.

### 🔧 Under the hood

- The main Xray process and each Proxy Endpoint have separate counters. The report counts routing attempts and recognized connection errors. A routing attempt alone cannot confirm that a site responded.
- PiTun retains up to 7 days or 50,000 hourly destination records on the box. Records contain the host or IP, port, transport and route. Device attribution adds a device identifier or source IP. Page paths and query strings are excluded.

### ⚠️ Notes on upgrading

- Database migrations `042` and `043` run on startup. Existing DNS history is preserved. Earlier destination records stay anonymous.
- Destination collection and device attribution start **off**. To see new activity by device, enable **Collect destinations** and then **By device**. Turning collection off preserves stored history. Use the clear action to remove it.
- Devices behind another router using NAT may appear as a single source. The bundled Xray version remains `26.11.9`.

## v1.8.6 — 2026-12-16

PiTun 1.8.6 keeps your selected **GeoData** files during upgrades, prevents repeated **NaiveProxy** restarts and shows when **Xray** has recovered after an update timeout.

### 🛠️ Install / UX polish

- Online and offline upgrades leave the active GeoIP and GeoSite files in place. Routing rules can keep using categories from the selected profile, even when the installer cache contains another provider's files.
- If an existing PiTun database is present and either file is missing or empty, setup stops before restarting services. Restore the matching files from your selected profile or backup and retry.
- After a startup timeout, **Settings → Updates** checks the running PiTun version and Xray status. When both confirm recovery, the panel explains that reinstalling is unnecessary. The original message remains available under details.

### 🔧 Under the hood

- A backend restart reuses the running NaiveProxy client when its image and configuration still match. Delayed Docker exit events for an old container can no longer restart its replacement or consume its retry budget.

### ⚠️ Notes on upgrading

- If an earlier upgrade already replaced your GeoData, refresh your chosen profile in **GeoData** or restore a matching backup. This release preserves the files currently on disk.
- Existing NaiveProxy clients may be recreated once to record the configuration they use. Subsequent backend restarts keep matching clients running.
- No breaking changes or new database migrations. Xray-core stays at `26.11.9`.

## v1.8.4 — 2026-12-16

PiTun 1.8.4 adds **Top by speed** to NodeCircle, shows TCP connection failures on the dashboard and individual proxy ports, and updates the **NaiveProxy** installer.

### ✨ What's new

- **NodeCircle** ranks up to five backups from linked subscriptions by average download speed over the last 24 hours. PiTun checks that a candidate can load a web page before switching. You can leave the manual fallback list empty in this mode.
- **Subscription filters** keep unwanted nodes out of a circle after a refresh, even if their IDs change. Exclude a country or part of a name. Name matching ignores case.
- **Connection monitoring** shows the last 15 seconds of TCP failures on the dashboard, node cards and Proxy Endpoints. Expand an indicator to see up to seven days of history. Each extra port keeps its own counts even when it shares a node with another port or the main proxy.

### 🛠️ Install / UX polish

- Search subscriptions in the circle editor. The fallback picker scrolls after three rows.
- The Servers page explains the connection types and where to start each installer after adding a server. The built-in guides and assistant knowledge base cover the new settings.
- The NaiveProxy installer verifies its build tools, builds Caddy `2.11.9` with a pinned forward proxy module and can restore the previous Caddy installation if replacement fails.

### 🔧 Under the hood

- With automatic failover enabled, a burst of failed TCP connections to several destinations can trigger an early check through the active tunnel. PiTun verifies the failure before looking for a replacement. Errors on extra proxy ports cannot trigger a switch on the main route or restart another port.
- NodeCircle checks that Xray actually switched to the selected node. The history records confirmed switches and aggregate error counts without destination addresses.
- NaiveProxy client archives now have per-architecture checksum checks. PiTun keeps the local SOCKS port in sync when starting the client.

### ⚠️ Notes on upgrading

- No breaking changes to existing configurations. Database migrations `039`–`041` run automatically. Connection history starts accumulating after the update.
- For speed ranking, enable regular speed tests under **Nodes → Auto-checks**. Enable **Automatic failover** in NodeCircle for recovery between scheduled rotations.
- TCP monitoring works at Xray log levels `warning`, `info` and `debug`. At `error` or `none`, scheduled checks still work. Restart an extra port after raising its log level to enable monitoring.
- Xray-core stays at `26.11.9` and the NaiveProxy client at `154.0.8037.49-5`. Updating PiTun leaves existing VPS installations unchanged.

## v1.8.3 — 2026-12-10

PiTun 1.8.3 bundles **Xray-core 26.11.9** and makes it easier to reorder nodes and routing rules on phones and desktops. Finishing or skipping network setup now applies to the whole box.

### ✨ What's new

- **Nodes and Routing** — Drag a row by its handle to see the whole row move and its neighbors make room. On a keyboard, use Space to pick up a row, the arrow keys to move it and Space to drop it. Escape cancels the move.
- **Network setup** — Skip or complete the wizard once and other browsers will go straight to the dashboard. You can reopen the wizard from Settings at any time.
- **OpenWrt** — The built-in guide shows how to reserve a stable PiTun address, set LAN DHCP options 3 (gateway) and 6 (DNS), verify the result and undo the change. The assistant and MCP use the same updated guide.

### 🛠️ Install / UX polish

- Routing has centered, theme-aware checkboxes for bulk selection. Error notifications are easier to read in the light theme.
- Reordering keeps hidden items in their relative order. If saving fails, the list returns to its previous order.

### 🔧 Under the hood

- The backend image and installation scripts use Xray-core 26.11.9, up from 26.10.31. Release builds verify the bundled binary's SHA-256, version and a minimal configuration on native amd64 and arm64 runners before packaging.
- The box stores the wizard preference in its existing settings database. Opening the dashboard in a browser that remembers an earlier skip or completion carries that choice over.

### ⚠️ Notes on upgrading

- No manual database migration is needed. Dismissing the wizard leaves network settings unchanged.
- The router guide has moved to `/kb#openwrt` in the PiTun panel. Update any saved links.

## v1.8.2 — 2026-12-10

PiTun 1.8.2 adds a skippable **network setup wizard**, connects the **AI assistant and MCP** to the built-in manual, and keeps lists up to date as you move between pages.

### 🌐 Network setup and Router mode

- Review the PiTun address, LAN subnet and upstream router together. The wizard shows link state for each port, checks for conflicting addresses and overlapping networks, and explains what to change on the main router. You can skip it and return from Settings.
- Router mode can bring up a Wi-Fi bridge with no wired clients when a suitable saved LAN profile supplies the address. The panel shows which ports have a link.
- Explicitly selecting DHCP for WAN now applies the host profile and checks for an IPv4 lease and a default route. A legacy DHCP default alone does not replace an existing static uplink.

### 📖 Knowledge base, assistant and MCP

- Search inside 45 bilingual articles, open direct links to sections, and find new guides for Gateway and Router mode. The assistant and the MCP `knowledge_base` tool use the same local manual.
- Prepare a question from the page you are on, review it and decide whether to send it. Diagnostic summaries are available on request.
- PiTun masks recognizable credentials in chat text before sending it to the provider. It encrypts stored plan data and redaction maps and rechecks MCP authorization before approval. Avoid pasting secrets into chat or screenshots.

### 🛠️ Panel improvements

- Returning to Nodes, Servers, Devices and other lists shows cached rows immediately and refreshes the data in the background. An X-ui export appears in Nodes without a page reload. Subscription refreshes continue to be tracked after navigation.
- Background updates preserve local edits in settings forms. Opening a list does not trigger a new SSH connectivity test.
- The **Custom** geo profile remembers your own source URLs when you switch to a preset. Select it to restore those sources. The panel updates file status when the download finishes.
- Updated the sidebar logo and browser icon.
- Improved light-theme contrast for the mobile menu, experimental balancer badges and DNS logging warning.

### ⚠️ Upgrading

Back up the database and keep the existing `SECRET_KEY`. On the first start, PiTun protects existing assistant records and rejects pending plans from revoked MCP tokens. The key is needed to read protected data. No manual database migration is required.

The setup wizard may appear once per browser after upgrading. You can skip it to keep your current network settings.

## v1.8.1 — 2026-12-09

PiTun 1.8.1 adds **PiTun's Group** for managing several boxes through one relay. It also brings searchable selectors across the panel, reorganized Settings and fixes for small screens.

### 🌐 PiTun's Group

- Open **PiTun's Group** under **Devices** to set up a controller on a Debian or Ubuntu VPS, or join an existing group with a one-time invitation file. The setup wizard checks the SSH host key, shows deployment progress and guards against overwriting an existing installation.
- Boxes connect outbound using WireGuard, with WSS as a fallback. Browser TLS ends on the selected box. The relay coordinates access and forwards the encrypted panel connection.
- Issue one browser credential for selected boxes in a group. Change its permissions or revoke access to close affected sessions. The panel still requires its usual login.
- Manage administrator roles separately in each group. The last administrator keeps access. Local panel DNS is configured on creation and enrollment, with overlapping zones rejected.

### 🛠️ Panel and networking

- Search single and multiple choices across the panel. Menus stay within the visible area beside the sidebar and on small screens.
- Settings now separates basic configuration from the optional AI assistant. Gateway mode can read the LAN interface address and subnet for review before saving.
- Fixed overlapping navigation and assistant buttons, clipped node filters, routing templates, subscription intervals, router status labels, log controls and metric periods. Updated Russian labels.
- X-ui now uses the selected route for inbound and version requests. After a timeout, retry manually. Selecting another panel resets direct mode.
- Nginx access logs omit query strings and referrers. Managed relay containers use bounded log rotation.
- Group requests use saved controller addresses and validated paths. The browser certificate worker accepts only local OpenSSL assets. React Router is updated to `7.18.7`.

### ⚠️ Upgrading

Group management is opt-in. Updating PiTun does not provision a VPS. Review firewall rules before deploying a relay. For private panel names, use PiTun DNS and install each box's panel CA from a trusted source. The browser credential and the panel CA serve different purposes.

See the [group setup and trust model](https://github.com/DaveBugg/PiTun/blob/v1.8.1/controller/README.md) for ports, DNS and certificate instructions.

## v1.8.0 — 2026-11-29

**AI assistant, independent SOCKS5 endpoints, safer routing and shared-panel chains — with the complete beta hardening batch.**

### Added

- Built-in AI assistant, off by default: OpenRouter, OpenAI, Anthropic and local OpenAI-compatible models; tool-based reads, approval-only change plans, undo, screenshots, memory, quick-action forms, diagnosis, web search, voice input and server access paste. Provider traffic can use the active node or go direct. Optional MCP server with separately issued tokens and panel-approved plans.
- Dashboard Proxy Endpoints: up to 9 independent SOCKS5 listeners, each with its own xray process and an assigned node or balancer. Global and routing-set modes, automatic port allocation, validation, crash recovery and boot synchronization.
- Searchable node pickers and hide-unreachable filtering, WireGuard peer egress through an upstream SOCKS5 proxy, and an HTTPS certificate re-issue action.

### Changed

- Invalid routing values are rejected or skipped safely; a config that fails `xray run -test` no longer replaces the working one or takes down the LAN.
- Chain templates merge with existing panel state and carry per-install ownership marks, so multiple PiTun boxes can share a panel without deleting each other's routes.
- Balancers using `leastPing` now generate the required xray `observatory` section for both the main flow and extra endpoints.

### Fixed

- Fixed assistant credential/token redaction, web-tool enforcement, microphone cancellation, concurrent undo, MCP-only UI, chat deletion with SQLite foreign keys, endpoint rename lifecycle and every automatic active-node assignment path.
- Fixed duplicate surviving-chain routes on delete, WireGuard SOCKS state persistence, safe `pitun-params` quoting and disabling SOCKS while `wg-quick` is stopped.
- Login tokens use PyJWT; backend and frontend tooling dependencies were updated.

## v1.8.0-beta.13 — 2026-11-26

**Fix xray startup for balancers using leastPing.**

### Fixed

- Main-flow and extra-endpoint configs now include the `observatory` section required by xray's `leastPing` strategy, with probes limited to the balancer's member outbounds. Without it, xray rejected the config with `core: not all dependencies are resolved`. Balancers using `random` are unchanged.

## v1.8.0-beta.12 — 2026-11-26

**Security and stability fixes across the assistant, extra proxy endpoints, shared-panel chains and WireGuard.**

### Security

- Pasting a bare hostname and an SSH password into the assistant now always takes the masked credentials path; the password no longer reaches the model. URLs with sensitive query parameters are redacted regardless of token length or hyphen count.
- Disabling web search now also blocks execution of `web_search` and `web_fetch`, not just their advertisement to the model. Cancelling or closing voice input while the browser is still requesting microphone permission no longer allows recording to start afterwards.

### Fixed

- Extra SOCKS endpoints work with balancers, survive renaming without orphaning the old xray process, keep the current node visible while editing, and validate the SOCKS port before submitting. Automatic active-node selection can no longer assign one node to both the main flow and an endpoint — including delete/boot/subscription recovery, health failover and circle rotation.
- Deleting one chain from a shared relay no longer duplicates the remaining chains' outbounds and routing rules.
- Assistant undo is atomically claimed, so concurrent requests cannot run the same revert twice. MCP-only mode keeps plan approval but hides chat and other model-dependent controls.
- WireGuard deployment now persists its outbound-SOCKS state, credentials with shell metacharacters round-trip safely through `pitun-params`, and disabling outbound SOCKS works when `wg-quick` is already stopped.

## v1.8.0-beta.11 — 2026-11-24

**Extra SOCKS5 endpoints: separate entry points, each pinned to its own node.**

### Added

- The Dashboard's Proxy Endpoints section now lets you add up to 9 extra SOCKS5 endpoints. Each endpoint is its own xray process with its own egress: either a node (global mode — everything goes there) or a routing set whose rules apply first, with the assigned node as the fallback. Ports auto-allocate from 1081 upward (or pick your own). The main flow (TPROXY + SOCKS5 1080 + HTTP 8080) is untouched.
- A node can drive only one flow at a time: the main flow's active node and every endpoint's node must be unique (balancers are exempt and can repeat). The API refuses double-assignment, and the pickers hide nodes already in use — plus unreachable ones by default.

## v1.8.0-beta.10 — 2026-11-24

**Safer chains on shared panels, WireGuard egress through your own SOCKS5, and friendlier node pickers.**

### Added

- WireGuard servers can route all peer traffic through an upstream SOCKS5 proxy (for example one already running on the same VPS): enable it during install (Deploy → WireGuard → "Route peer traffic through an upstream SOCKS5 proxy") or later from the clients modal. Only WireGuard peers are proxied — SSH and the server's own traffic are untouched, DNS is resolved through the proxy, and UDP is blocked unless the proxy supports it.
- Long node lists get search: the "Chain via" picker in the node form and the routing rule's target-node picker are now searchable dropdowns, the Dashboard active-node picker and NodeCircle membership lists filter as you type, and the chain picker hides unreachable nodes by default.
- Nodes page: a persistent "Hide unreachable" checkbox hides nodes whose last check failed (no ping / web unreachable); the choice survives reloads and also drives the chain picker.
- Settings → HTTPS: "Re-issue certificate" button (useful after the box's LAN IP changes) and a Knowledge Base article on trusting the PiTun CA.

### Fixed

- Two PiTun boxes sharing one x-ui panel no longer fight over chains: the relay config push merges with what is already on the panel instead of replacing it, chain inbounds carry an ownership mark so one install never deletes another install's rows, and tearing down your last chain no longer wipes a foreign install's routes. Reinstalling or uninstalling x-ui on a server that hosts chains now shows a warning first (including chains owned by a different PiTun install).
- Chain delete never removed its inbounds from the panel: the ownership guard crashed on an internal attribute error before every delete (since v1.6.8). Fixed; remote inbounds are removed again, still guarded against deleting someone else's rows.

## v1.8.0-beta.9 — 2026-11-20

**Fixes the broken v1.8.0-beta.8 backend image.** Use this instead of beta.8.

### Fixed

- The beta.8 backend image was built without its Python packages: a pinned `cryptography` version conflicted with `asyncssh`, and the image build ignored the failed install. The pin is gone (asyncssh decides the version again), and a failed package install now fails the image build. Everything listed under beta.8 is included.

## v1.8.0-beta.8 — 2026-11-20

**A wrong routing rule can no longer take the LAN offline; dependency security fixes.**

### Fixed

- A routing rule with values of the wrong kind (seen live: 16 domains saved as an IP rule) made xray refuse its config, xray died, and the gateway kept sending the whole LAN into it. Now:
  - the rule is refused when saved, with a hint ("these are domains, choose the rule type 'domain'"); ports, protocols, MAC addresses, geo tags and domains are checked the same way, and the error shows in the rule form;
  - values xray would refuse are skipped when the config is generated (rules already in the database, imports), with a warning in the log;
  - a new config that fails xray's check no longer replaces the working one: xray keeps running with the previous config, and the real xray error is shown instead of "empty stderr";
  - "Reload config" and rule changes bring back an xray that crashed (one stopped on purpose stays stopped).

### Security

- Login tokens now use PyJWT instead of python-jose, which has an open advisory with no fixed release (algorithm confusion with DER-encoded keys; PiTun's HS256 tokens were not exploitable, but the library is no longer used). Existing logins stay valid.
- Frontend build and test tooling updated to fixed versions: undici (via jsdom), follow-redirects (via axios), minimatch (via the TypeScript ESLint parser) and Vitest. None of these are part of the served web UI.

## v1.8.0-beta.6 — 2026-11-20

**Assistant beta: automatic cleanup.**

### Added

- Screenshots sent to the assistant are removed from stored chats after a retention period (Settings → Assistant → Keep screenshots: 1–90 days, default 7; checked hourly). The chat text stays and the message shows how many screenshots were removed.
- Internal per-chat locks of idle chats are cleaned up hourly.

## v1.8.0-beta.5 — 2026-11-20

**Assistant beta: MCP server for external agents, security and stability fixes from an audit.**

### Added

- MCP server at `/api/mcp` (Streamable HTTP) for Claude Code, Claude Desktop or any MCP client: the same lookups as the built-in assistant (search, read, find nodes and devices, diagnose) and, with a "can propose plans" token, the ready-made tasks and plans. Proposed changes never apply by themselves: they wait in the chat panel ("MCP: <token name>") until you approve them; the client checks the outcome with `plan_status`. Off by default; Settings → Assistant → MCP issues tokens (shown once, stored as a hash, read-only or plan scope) and shows ready-to-paste client commands. Secrets and server addresses are hidden from the client the same way as from the built-in model.
- Plans waiting for approval show as a badge on the assistant button and a strip at the top of the chat.
- Settings → HTTPS says whether the page is open over HTTPS and links to the https:// address of this box; the Windows steps name the right certificate store.

### Changed

- Facts the assistant wants to remember wait for your confirmation (Settings → Assistant) before they are used in later chats.
- After an update the gateway nginx is checked and restarted, so changes to `nginx.conf` take effect (they did not before).

### Fixed

- Security: the assistant's API calls are checked much more strictly — encoded or relative paths are refused, and backup/restore, exports with credentials, network apply/rollback, panel and PiTun self-updates, uninstall and uploads are off limits. More kinds of secrets are hidden from the model (Reality short ids, seeds, client uuids, panel passwords and tokens, Wi-Fi passphrase, proxy links and subscription URLs in text, WireGuard keys, IPv6 server addresses), including in your own messages. Web pages are fetched from the address that was checked (no DNS rebinding into the LAN), and diagnosis does not probe LAN addresses.
- Issuing nodes from x-ui failed at the export step.
- A plan could be applied twice by a fast double click, or stay "running" forever after an internal error; a plan that failed half-way can now be undone, and a retried undo skips the steps that already succeeded.
- Routing a device no longer takes over a rule shared with other devices.
- The result of an applied plan is no longer lost when the tab is closed during a long VPS install.
- Anthropic: a chat could break for good with "thinking block ... different conversation"; cut-off tool calls are no longer run; the whole conversation is cached.
- OpenAI-compatible: an empty reply no longer breaks the rest of the chat; local models whose server refuses tool calls fall back to JSON in the text.
- Chat panel: "New chat" and deleting a chat work as expected, the chat cannot be switched while an answer streams, Stop also stops approvals and forms, the microphone is released when the panel closes, forms keep their own values, and decimal commas are accepted in forms.

## v1.8.0-beta.4 — 2026-11-19

**Assistant beta: voice input, add a server by pasting its access.**

First published beta of the AI assistant (off by default: Settings → Assistant). It also contains everything listed under beta.3, beta.2 and beta.1 below, which were not released separately.

### Added

- Voice input: a mic button in the chat. The text lands in the input box for editing before it is sent. Settings → Assistant → Voice input: the browser's own recognition (default), the provider's speech-to-text (OpenAI, or a local server that has it), or an OpenAI-compatible whisper server in the LAN; speech language auto or fixed. Browsers allow the mic only over HTTPS or on localhost.
- Add a server by pasting its access into the chat, one value per line: IP (or `user@host:port`), password, then optionally user (default root) and port (default 22); `ip: … / password: …` lines work too. The box reads it itself and prepares a plan "save the server + test SSH" (or updates a server with the same address). The password never reaches the model and is not kept in the chat history; plan cards show secrets as dots.

## v1.8.0-beta.3 — 2026-11-19

**Assistant beta: VPS installs, issuing nodes, diagnosis, web search.**

### Added

- Install a panel on a VPS from chat: "put x-ui on the Frankfurt server" prepares a plan for a server already on the Servers page (with a domain: x-ui-pro with nginx and Let's Encrypt; without one: bare 3x-ui for Reality; naive and WireGuard too). After approval the chat follows the install and shows its progress; lines with credentials are hidden. SSH passwords and keys are never asked for in chat.
- Issue nodes from an x-ui panel: clients are added to an existing inbound (or a new one from a preset on a free port) and each becomes a PiTun node.
- Diagnosis: "why does example.com not open on the TV?" runs read-only checks (box health, xray, active node, the device's routing, where the site goes and whether it connects) and explains what it found.
- Web search: the assistant can search the web and open public pages, for example to find a service's domains before a site rule. Requests go out the same way as the provider's; private addresses cannot be opened. Can be switched off in Settings → Assistant.
- Quick actions (⚡ in the chat): every ready-made task as a form, no model needed. A small model that fails a task twice gets the same form, filled in with what it understood.
- Small-model mode: the task is picked by one short call with JSON-constrained output, then the model only phrases the answer.

## v1.8.0-beta.2 — 2026-11-19

**Assistant beta: screenshots, memory, undo, small local models.**

### Added

- Screenshots: paste, drop or attach up to 4 images to a message ("what does this error mean?"). They are shrunk in the browser and sent to the model as they are, so crop out anything private; older screenshots are not re-sent on later turns.
- Memory: the assistant can remember short facts about this install ("the TV is the Samsung in the living room") and uses them in every chat. Settings → Assistant lists them; add or delete there. Long chats are folded into a running summary instead of being cut off.
- Undo on an applied plan: changed fields get their old values back, created items are deleted, deleted items are re-created (with a new id). The card says which steps cannot be reverted.
- Ready-made tasks with plain-word arguments: route a device through a node, build a circle from a subscription without some countries, add a rule for a site (domains the LAN really looked up are added). The server finds the ids, reuses existing rules and circles, and asks back when a device name is ambiguous.
- Small-model mode (auto for local models): only the ready-made tasks, a short prompt and short history; a tool call written as JSON in the reply is understood too.
- Local model: "Find in LAN" probes the box and the devices on the network for Ollama, LM Studio, llama.cpp and vLLM servers and lists their models.

### Changed

- nginx: assistant requests accept bodies up to 16 MB and may stay silent for up to 10 minutes.

## v1.8.0-beta.1 — 2026-11-19

**Beta: an AI assistant inside PiTun.** Turned off by default (Settings → Assistant).

### Added

- A chat (the ✦ button) that turns requests into PiTun changes: "route the TV through the fastest German node", "build a best circle from my subscription without RU", "send chatgpt.com through a Dutch node". It finds nodes and devices from loose descriptions, reads the current state, and proposes every change as a **plan card**; nothing runs until you press Apply. After a plan runs, the assistant checks the results.
- Providers: OpenRouter (default), OpenAI, Anthropic, or a local model in the LAN through any OpenAI-compatible server (Ollama, LM Studio, llama.cpp, vLLM). "Test connection" checks that the model really calls tools. Requests to cloud providers can go through the active node or directly.
- Keys are stored encrypted and never returned by the API. Passwords, keys, UUIDs, subscription URLs and server addresses are replaced with placeholders before anything reaches the model, and put back only when a plan runs.
- Monthly token limit and a usage counter. Auth, updates, backups and the assistant's own settings are off limits to it.

## v1.7.14 — 2026-11-15

**An update badge in the header, and circles say what they decided.**

### Added

- PiTun checks GitHub for a new release once a day. When there is one, a badge with the version appears next to the logo and opens Settings → Updates with the update ready to install.
- Circles: "Rotate on schedule even when the current node is fine". Off (as before), a scheduled tick keeps an active node that is online and within the max latency; on, every tick picks the best node again.
- Each circle shows when it was last checked and what it decided ("kept 'X': healthy (61 ms)", "rotated to 'Y'", "all candidates failed…"), so a circle that keeps a good node no longer looks stuck behind an old "Last rotated".

## v1.7.13 — 2026-11-12

**Subscriptions accept encrypted client links.**

### Added

- A subscription can be added from an encrypted client link instead of a plain https URL: `happ://crypt/` … `happ://crypt5/`, `v2raytun://crypt/` and `incy://crypt1/`, plus the plain `happ://add/` and `incy://add/` / `incy://import/` wrappers. The link is stored as pasted and decoded on every refresh; the URL inside goes through the same checks as a typed one.
- Panels that encrypt the subscription body (`?key=keyNN` in the URL and an `Encrypt-Tag` response header) are decrypted transparently.
- Subscriptions → key button: add keys for encrypted links when a client starts using new ones, without waiting for a release. Key values are write-only; the list shows a fingerprint.
- Quick Add decodes the link first, names the subscription after it, and says plainly when a key is missing.

## v1.7.12 — 2026-11-12

**Circles stop falling back to dead nodes, and saving DNS settings no longer hangs.**

### Fixed

- A circle with a speed target could rotate onto a node that carried no traffic at all, because a node whose test could not connect was treated as "not measured yet" and used as the fallback. Such a node is now treated as offline.
- A node that just failed its internet check is skipped for a few minutes instead of being probed again on every rotation.
- Saving DNS settings could show "Network Error" and leave the button on "Saving...": the page waited for a refetch that the xray reload dropped. The save now completes as soon as the server answers, and the reload is deferred briefly.
- The "unreachable" message of a failed node test is no longer empty when the underlying error has no text.
- With failover on, the active node is now checked for real traffic (about every 3 minutes), not only an open port. A node that accepts connections but returns nothing — typically an account whose traffic ran out — triggers failover, and failover no longer picks such a node as the replacement. Only a tunnel that came up and carried nothing counts against a node — a check that could not start its own test tunnel never does — and the check follows the same Settings switch as the circle's internet check.
- A subscription whose panel answers with placeholder nodes now says why when the panel reports it: "traffic quota used up (601 of 600 GB)" or "subscription expired on <date>", instead of the unhelpful "Panel: proxy".
- "Test through a node" on the DNS page works when the saved upstream is DoT/DoQ/plain or a LAN resolver (it tests DoH against the same public host, or a public resolver), refuses disabled nodes, and names the node that was actually tested.

## v1.7.11 — 2026-11-12

**Choose which node DNS goes through, and test DoH through a node.**

### Added

- Settings → DNS → "DNS goes through": send queries to the DNS upstream (primary, secondary, fallback) through a specific node, directly (bypassing the proxy), or leave the default (follows the routing rules, unchanged). If the chosen node is removed or disabled, DNS falls back to the default instead of breaking.
- "Test through a node" on the DNS page: resolves a domain over DoH through any node in a throwaway tunnel, so you can see whether DoH really works over that path.

## v1.7.9 — 2026-11-11

**Circles with a speed target rotate again, and the active node is shown consistently.**

### Fixed

- A "Best" circle with a minimum speed never rotated: its speed checks outlasted the rotation deadline, so every rotation was cancelled halfway. Such circles now get time to finish measuring.
- A circle now reports the node that is really active as its current one, so the Dashboard and the circle list no longer disagree with the Nodes page after a manual switch or a failover.

### Changed

- The active node is pinned at the top of the Nodes page on every page and under any filter, and is no longer repeated in the list below.

## v1.7.8 — 2026-11-09

**Installing an x-ui-pro server works on VPS images without `sudo`.**

### Fixed

- The x-ui server installer now installs `sudo` first. On a minimal image the upstream x-ui-pro installer died with "sudo: command not found" and then reported a misleading SSL / rate-limit failure.

## v1.7.7 — 2026-11-08

**A node circle can follow several subscriptions, and nodes show which subscription they came from.**

### Added

- A circle's "Sync from subscription" is now a multi-select: tick as many subscriptions as you like and the circle stays in sync with each of them on every refresh. Hand-picked members are kept; unticked nodes and excluded countries still apply.
- Each node shows its subscription as a badge on the Nodes page, and in the circle editor's node list (left of the node number).

## v1.7.6 — 2026-11-04

**Hysteria2 nodes are health-checked over UDP.**

### Fixed

- A Hysteria2 node showed "Offline" on the health check although it carried traffic: the check opened a TCP connection to a UDP port and was refused. Hysteria2 nodes (stored as `hy2`) are now probed over UDP, as WireGuard ones already were (a best-effort probe: it reports offline on a hard network error, and cannot see a server that silently drops packets). v1.7.5 carried this change under the wrong protocol name, so it had no effect.

## v1.7.5 — 2026-11-04

**The update progress now stays visible to the end.**

### Fixed

- The progress bar vanished partway through every update. The installer's coloured step lines were copied into the update status file as they were, and the colour escape bytes made that JSON unreadable, so the page saw "nothing running" from the host-preparation step on. The installer no longer colours piped output, the update agent strips such bytes, the backend tolerates them, and the page keeps showing the last known step while the status is unreadable.
- The page itself is no longer cached by the browser: after an update it could keep running the old interface (and its old fixes) until a hard reload. The installer now restarts the frontend container so a changed web-server config is picked up.

## v1.7.4 — 2026-11-04

**The update window stays on screen while an update runs.**

### Fixed

- The update progress no longer disappears after "Update now": a page reload or a restarting backend in the middle of an update still shows "Restarting services…", and the 401 redirect to the login page is skipped for the status poll.
- When the agent finds nothing to do, the page says so ("Already on …") instead of dropping the progress box without a word.
- "Update now" installs the version the check showed, instead of letting the agent look the latest release up again and possibly disagree.
- A failed start is shown in the update block.
- The queued status is written atomically and before the request, so a fast agent's "running" is not overwritten; the daily check no longer writes over a requested update.

## v1.7.3 — 2026-11-04

**Hysteria2 that hides its port and hops across ports, and an update page that shows its progress.**

### Added

- **Hysteria2 can hide its port and hop across ports** (X-ui → Add inbound →
  Hysteria2). "How the port looks" has three modes:
  - *site* — a probe that speaks HTTP/3 to the UDP port gets the panel's own web
    site (relayed from the same name over TCP, so both answers are identical).
    The default on x-ui-pro, where the certificate is a real one;
  - *noise* — salamander obfuscation: no readable QUIC header, so neither the SNI
    nor the self-signed certificate of a bare panel is visible. The default on
    bare;
  - *none* — plain Hysteria2.
  The password of the obfuscation travels with the exported node and the share
  link (`obfs=salamander&obfs-password=…`).
- **Port hopping** (optional). The client moves across a UDP range (20000-32000
  by default) every 10-30 s; the VPS redirects the range to the inbound's port
  with an nftables rule in its own table, loaded at boot and removed with the
  inbound. Only the first packet of a flow is redirected, so the VPS's own
  traffic (DNS replies and the like) is never touched; a range that contains a
  UDP port something already listens on is refused. Node form: "Port hopping
  range" and "Hop interval"; share links carry `mport=`.

### Fixed

- **The update progress bar vanished right after "Update now".** The host agent
  consumes the request before it writes its first status, and for those seconds
  the status file still held the previous run, so the page saw nothing in flight
  and stopped looking. The agent now writes "running" first, and the page keeps
  watching (and says "Starting the update…") until the status changes.

## v1.7.2 — 2026-11-03

**Circles check the speed before switching; smaller fixes around them.**

### Changed

- **"Best" circles check the speed before switching.** Nodes are taken in ping
  order and the first one that really reaches the speed target wins; a slow one
  is passed over for the next by ping. The target is the circle's "Min speed"
  (50 Mbit/s by default; 0 turns the check off). Cost stays bounded whatever the
  intervals: a recent measurement is reused (about one interval), a slow verdict
  is remembered much longer, a rotation tests a few nodes at most, and on average
  no more than two per rotation. If nobody reaches the target the circle still
  moves, to an untested node first, otherwise the fastest measured one.
- **A circle's minimum interval is 5 minutes** (was 1); existing circles below it
  are raised to 5. Migration 031 also gives "best" circles without a target 50.
- **Choosing a country** for a circle opens a searchable list (the one Wi-Fi
  settings use) instead of a bare code box; circles show what they exclude as
  badges in the list.
- **Balancers are marked experimental**, in the menu and on the page, with a note on
  how they differ from NodeCircle and what they lack today (no subscription sync,
  no filters, no ping source for "Least ping").
- The update result banner is news for 30 minutes and can be closed; a failure
  stays until closed.
- The dashboard's process table has a Description column; the host-memory line is
  gone (the gauges above show it).

### Fixed

- A server whose panel arrived by `xui://` or a servers import now reads as
  "x-ui configured" and offers the panel's uninstall, like one PiTun installed.
  Panels registered earlier are marked on start-up.
- Importing a panel without a port no longer fails the whole server row.

## v1.7.1 — 2026-11-03

**Fixes the in-app update to 1.7.0, which stopped on a checksum.**

### Fixed

- **Updating to 1.7.0 failed on every device.** The installer checks the xray
  binary inside the new backend image against a pinned sha256, and `install.sh`
  still held the values of the previous xray, so the check failed three times and
  the update ended with "Installer exited with code 1". Nothing was applied (the
  database snapshot is the only leftover). The values now match the image, and a
  test keeps `install.sh` and the Dockerfile in step.
- The installer's failure message crashed with "attempt: unbound variable"
  instead of explaining; it now prints the advice on checking the storage.
- **The update progress was invisible.** After "Update now" the status file still
  held the previous run, so the page saw nothing in flight, stopped polling and
  offered the button again. A request waiting for the host agent now shows as
  queued with its progress bar, and the buttons stay locked.
- The ArgoSBX cleanup also stops and removes the `sb.service` unit the stack
  runs under (only when it launches something from the agsbx directory).

### Upgrading

- Devices that tried 1.7.0 and failed are untouched: update again, to 1.7.1.

## v1.7.0 — 2026-11-02

**Hysteria2 servers, a Domains page, a view of what PiTun costs the box with
optional limits, xray 26.10, and x-ui 3.11.**

### Added

- **Hysteria2 inbound preset** (X-ui → Add inbound). QUIC over a UDP port,
  created on the panel like the other presets: the bootstrap client carries an
  `auth` token, the UDP port is opened in `ufw`, and the client exports to a
  PiTun node (`hysteria2://` link and QR included). An x-ui-pro panel reuses its
  Let's Encrypt certificate; a bare panel gets a self-signed one on the VPS and
  the exported node pins it.
- **Pin a server's certificate** (node form → "Pinned certificate"). xray
  removed `allowInsecure`, so a self-signed server is now trusted by the SHA-256
  of its certificate. "Take from server" reads it from a TCP/TLS server; links
  with `pcs=` / `pinSHA256=` carry it in and out. Migration 028.
- **Update xray inside a panel** from PiTun (X-ui → a panel's xray card): shows
  the core and panel versions, lists what the panel can install, installs after
  a confirmation and checks that the new core is running; a failed install
  offers a roll-back. Panels older than 3.8.0 are not offered xray 26.9 or newer
  (they would not migrate their stored templates).
- **Update the panel itself** from PiTun (X-ui → a panel, next to the xray card;
  shown only when the panel is older than the release PiTun has tested, 3.11.0).
  Done over SSH with upstream's `update.sh` taken at the release's commit and
  checked against a sha256, so the panel never fetches an unpinned updater or
  jumps to a newer release whose API PiTun has not been tested against. PiTun
  copies `/etc/x-ui/x-ui.db` on the VPS first and does not start the update if
  the copy cannot be made; the copy's path is shown afterwards. The update also
  replaces the panel's xray with the one bundled in that release.
- **Domains page** (opt-in). Which domains xray resolved, how often, when, and
  the addresses they resolved to — searchable and sortable, with a one-click way
  to turn a selection into a routing rule (a new one, or added to an existing
  domain / IP rule). Capped by rows and age, with a manual clean-up (by age, top
  N, size, or everything). Off by default; needs xray's log level at `info`.
  Migration 029.
- **What PiTun is using.** A table of xray, the backend and each PiTun
  container with CPU, memory and any limit, on the Dashboard and the
  Diagnostics page.
- **Resource limits** (Settings, off by default). Optional memory and CPU
  ceilings for the backend, web UI, nginx and NaiveProxy sidecars, plus a soft
  memory cap for xray. Applied to the running containers and put back after a
  restart.
- **Copy a panel's `xui://` address** from its card, to import it on another
  PiTun box.
- **Circles check the internet through a node before switching to it.** The old
  pre-ping only opened the node's port, so a server whose port answered but whose
  upstream was dead kept being picked. The check fetches a small page through the
  candidate (at most three candidates, 8 s each per rotation); if every node
  fails it, the port check is used instead and the Events feed says so.
- **Subscriptions verify the server's certificate**; a per-subscription
  "Allow self-signed certificate" box keeps the old behaviour where it is needed.
  Subscriptions that already exist keep it ticked. Migration 027.

### Changed

- **xray 26.10.31** is bundled (backend image and install scripts). xray 26.9
  made an outbound's `proxySettings` a hard error, so chained nodes, the DNS
  outbound and the speed-test instance now use `sockopt.dialerProxy`; the
  `direct` outbound's IP strategy moved into `sockopt` as well.
- **x-ui 3.11.0** is what new panels install (pinned installer). An upgrade runs
  the panel's database migrations once and cannot be undone — back up
  `/etc/x-ui/x-ui.db` before upgrading an existing panel.
- **x-ui-pro installs no longer keep the ArgoSBX / sing-box stack** that the
  wrapper adds (hysteria2, tuic, anytls and shadowsocks listeners, a subscription
  file in the web root, a cron entry). It runs unpinned code as root and PiTun
  uses none of it, so the installer removes it afterwards — in bare mode too, if
  it finds a leftover one; `KEEP_ARGOSBX=yes`
  keeps it.
- Importing servers onto a box that already lists one of them now adds that
  server's panel registration instead of skipping it.
- **Server import never deletes anything.** "Replace" used to wipe every server
  on the box first (and, through foreign keys, their panels, clients and node
  links). It now overwrites only the servers the file duplicates
  (name+host+port), in place, and leaves the rest alone; a file without secrets
  keeps the passwords already stored.
- Speed-test failures show a short reason ("timed out", "name resolution
  failed") instead of raw exception text; the detail goes to `errors.log`.
- Dependencies: `asyncssh` 2.24.0, `pydantic-settings` 2.14.2, `axios` 1.20,
  `react-router-dom` 7.18.4 and the development tooling; the unused `aiohttp`
  requirement is gone.

### Fixed

- **The NaiveProxy sidecar image builds again.** The release it was pinned to
  lost its downloads upstream; it now builds on v154.0.8037.49-5.
- **A circle synced with a subscription no longer takes back what you removed.**
  Every refresh re-added all of the subscription's nodes, so nodes unticked in
  the circle's editor came back. Unticking is now remembered, and a new
  "Never include countries" setting keeps whole countries (say RU) out of the
  circle whatever the subscription serves. Nodes added by hand are never
  touched. Migration 030.
- **Hysteria2 nodes never worked.** The outbound used a shape xray rejects
  ("not hysteria transport"), and salamander obfuscation was silently ignored.
- **A node marked "allow insecure" stopped xray from loading its config at all**
  (xray treats the removed field as an error). The field is no longer emitted and
  the node can be pinned instead.

### Upgrading

- Migrations 027, 028, 029 and 030 run on first start; there are no breaking changes.
- xray 26.10 needs the `dialerProxy` form that this release writes — configs
  generated by older versions are regenerated on the first start.
- Panels older than 3.8.0 keep their current xray; update the panel first.

## v1.6.8 — 2026-10-14

**A Stop button for the speed sweep, an xray that stops hammering itself after
a crash, and a round of small robustness fixes.**

### Added

- **"Speed All" turns into "Stop" while a sweep runs**, with progress
  (`12/340`). Stopping takes effect once the node being tested finishes;
  nodes already measured keep their results.
- **xray crash-restart backoff.** A crashing xray used to be relaunched every
  few seconds forever. It now waits 3 s, then 60 s, then 5 min, and starts over
  after ten minutes of stable running. Start and Stop stay responsive while it
  waits, and the Events feed says when it is backing off.
- **Hourly chain check** (Settings → "Hourly chain check", on by default).
  Re-runs the chain healthcheck and marks a chain `degraded` — with an event —
  when a panel inbound or the relay route has disappeared, for example after an
  x-ui reinstall.
- **Bypass x-ui panels** (Settings, off by default). One switch, for every
  registered panel: PiTun's own calls to the panels go straight to the VPS
  instead of through the active node, so panels stay manageable while the node
  is down.
- **An operator error log** (`errors.log` next to the database, rotated; tail
  at `GET /api/diagnostics/errors`). Failures of subscription refreshes,
  geodata updates and the chain check are written there in full.

### Fixed

- Subscription and geodata errors no longer put raw exception text — which can
  carry a URL with a token or a file path — into the database, the events feed
  or the UI. They show a short message ("HTTP 403", "timed out", …) and the
  detail goes to the error log. A subscription URL is no longer logged in full.
- Deleting a chain no longer removes an inbound just because its stored id
  matches: after a panel reinstall ids are reused, and the id could belong to
  someone else's inbound. The inbound is deleted only while its remark or port
  still matches the chain's.
- Jobs left `running` by a restart are failed on the next boot immediately,
  not only when they are over an hour old.
- Removed the device vendor lookup fallback that was never populated.

## v1.6.7 — 2026-10-01

**Pick a free port before you pick it for an inbound, and dialogs that no
longer eat your input.**

### Added

- **Port check for x-ui servers.** Next to the port field of a new inbound
  and on the server and chain forms, a "check ports" control reports which
  of the usual candidates (443, 8443, 2443, or any you type) are free on the
  VPS. One SSH round-trip reads the listening sockets and the firewall state;
  the panel's own inbound list is cross-checked, so a port held by an inbound
  this PiTun does not manage is called out by name. Picking a free port fills
  the field. If SSH is not available the panel-side verdict still shows, with
  a note that the socket layer did not run.

### Changed

- **Dialogs have a ✕ in the corner, and a click on the backdrop no longer
  closes them.** Most of them are data-entry forms, and a stray click outside
  threw the input away. Esc and the ✕ still close; stacked dialogs keep their
  existing Esc handling.

## v1.6.6 — 2026-08-15

**Country flags now come from where the traffic actually comes out.** Nodes
addressed by hostname never got one, and a chained node showed the wrong one.

### Fixed

- **The write hook stripped the flag the moment it was applied.** Enrichment
  runs on every node write, where DNS is deliberately skipped (a stalled
  resolver would hold up the database flush) — so for a hostname address it
  found no country and removed the prefix. Including the one
  `/apply-country-flags` had just resolved and set: the button reported
  renaming nodes that then showed no flag. It now leaves a name alone when it
  cannot determine the country, and only replaces a prefix when it can.

### Added

- **The speed test reads the exit address back through the tunnel.** One
  small request to a host the reachability gate already contacts returns both
  the address the internet saw and its country, so the flag reflects where
  traffic surfaces — for a chained node that is the last hop, not the entry
  whose address is stored. It needs no GeoLite2 database on the box, and it
  answers for a hostname that never resolved locally.

- Every check that opens a tunnel now records it: the manual speed test,
  "speed all", the live streaming test, the internet check and the background
  auto-check sweep. A node whose exit moves country is re-flagged by the next
  sweep without anyone pressing anything.

- `country`, `exit_ip` and `exit_checked_at` on the node (migration 026). The
  country badge prefers the observed country over anything inferred from the
  address, and its tooltip names the country and the exit address.

## v1.6.5 — 2026-08-15

**The pre-upgrade database snapshot wasn't being taken — and the installer
said it was.** Found upgrading a second box.

### Fixed

- **No backup was made on affected hosts.** The snapshot was pulled out of
  the container with `docker cp`, which on Docker 29 fails with
  `mkdirat var/run: file exists` while the snapshot inside the container
  succeeds. The data directory is a bind mount — the same disk from both
  sides — so the copy that failed was never needed. The snapshot is now
  written straight there.

- **The summary named a rollback file that did not exist.** `BACKUP_PATH` was
  assigned before the attempt, so the `${BACKUP_PATH:-no snapshot}` fallback
  could never fire: every upgrade printed a path, and the post-upgrade advice
  told you to restore from it. Text read at the exact moment it matters, when
  an upgrade has just gone wrong. It is now set only once the file is on disk
  and non-empty, and says plainly when no snapshot was taken.

## v1.6.4 — 2026-08-15

### Fixed

- **The installer warned that xray was blocking xray's own DNS port.** The
  check exists to catch something squatting on UDP/5353, which PiTun's DNS
  needs. On an upgrade the process holding it is xray — it *is* that DNS — so
  every operator of a healthy box was told their DNS would not start, with
  the pid of the process already serving it offered as evidence. It now
  ignores xray and still reports anything else, including something listening
  alongside it.

## v1.6.3 — 2026-08-14

**Country flags on nodes actually appear now** — and look the same on every
platform.

### Fixed

- **Flags reached two of the nine ways a node is created.** The GeoLite2
  lookup was never broken; enrichment was simply called at the two import
  paths while nodes are created in nine places, so a node from a server
  deploy or an x-ui panel never got one, and existing nodes were never
  revisited. It is now applied at the model — every path goes through that by
  construction, including the tenth one somebody adds later. DNS is skipped
  there deliberately, since it runs inside the database write; the import
  paths still resolve hostnames as before.

  For nodes that predate all this: `POST /api/nodes/apply-country-flags`,
  which does resolve, and is idempotent.

- **Windows drew the flags as bare letters.** It ships no flag glyphs, so
  `🇨🇭 vless-…` rendered as `CH vless-…`, flush against the name. PiTun now
  carries the glyphs itself — [Twemoji Country Flags](https://github.com/talkjs/country-flag-emoji-polyfill),
  self-hosted, flags only, 78 KB — so a flag looks the same everywhere. The
  country is also lifted out of the name into its own badge, rather than
  reading as the first word of it.

## v1.6.2 — 2026-08-14

**The Update button in the panel now works.** It never could.

### Fixed

- **The panel's Update button waited for an agent nobody installed.** The
  button writes a request file, and a host-side systemd path unit is what
  carries it out — but `install.sh` never installed that unit, on any box it
  ever produced. The button reported "waiting for the update agent" and sat at
  0% forever.

  The hint shown underneath made it worse: it named `--install-timer`, which is
  the separate daily scheduled check and does not service the button at all, so
  an operator who followed the message installed a timer and watched the same
  0%.

  The installer now sets the agent up. This does **not** enable unattended
  updates — the agent acts only on a request you made from the panel, and the
  scheduled timer stays opt-in. The hint and the knowledge base name the right
  flag and say plainly that the two are different things.

  Existing boxes need the agent once, by hand:
  `bash /opt/pitun/scripts/pitun-update.sh --install-agent`

## v1.6.1 — 2026-08-14

**A panel PiTun didn't install can now be connected to it.** Everything here
came from using 1.6.0 on real boxes.

### Added

- **Connect an existing x-ui panel.** The X-ui page shows registered panels,
  and a panel only became one by being deployed through PiTun — its install
  script ends by registering it. Import a server that already runs x-ui and
  the page stayed empty, with nothing on it suggesting another route, so
  reinstalling over a working panel looked like the only option. There is now
  a button, taking either the `xui://` line from the install or, if that is
  long gone, the login you use for the panel yourself.

  **The API token is no longer asked for.** It is what every call needs and
  what nobody has lying around — the install script obtains it by logging in
  and reading, or creating, a token named `pitun`. PiTun now does the same, so
  you supply only the port, the base path and your panel login. An existing
  token is reused rather than a new one minted per attempt, which keeps any
  `xui://` handed out earlier valid.

- **The panel travels with its server.** Exporting a server with secrets and
  restoring it elsewhere left the panel behind — it lives in its own table —
  so the server arrived with x-ui plainly installed and the X-ui page empty.
  The bundle (envelope v3) now nests it. Its shape travels either way, so a
  secret-stripped file still says a panel was here; the token and password
  follow the same opt-in as the SSH credentials. Older bundles import exactly
  as before.

### Fixed

- **Upgrading from a beta to its own release was refused as a downgrade.**
  `sort -V` is not semver aware: it reads `1.6.0-beta.3` as `1.6.0` plus extra
  characters and sorts it *after* the finished release, so the guard against
  an accidental rollback fired on the single most common upgrade there is.
  Hit while updating the test box to 1.6.0.
- A client that has no API token yet — the one that logs in precisely to fetch
  one — sent a bare `Bearer `, which the HTTP layer refuses to encode: the
  request failed before reaching the panel, reporting a header problem rather
  than a missing token. The underlying failure was unreadable too, printing
  "transport error: " and stopping; it now names what went wrong and the URL
  it could not reach, which is the error you get when the port or base path is
  wrong.

## v1.6.0 — 2026-08-14

**PiTun can be the router.** On a box with two or more physical ports it takes
the ISP uplink, hands out addresses, does NAT, and can serve the WiFi itself.
Gateway mode is untouched and remains the default: nothing changes for an
existing install unless the mode is switched on deliberately.

Three betas of hardware testing went into this. Everything below was run on a
real box, not reasoned about — the reboot alone found three faults that no
amount of reading would have.

### Router mode

**Where:** Settings → Router. Offered only when the box actually has two or
more physical NICs, and never switched on automatically.

- **DHCP for the LAN**, with pool, lease time and per-device reserved
  addresses assigned from the Devices page. PiTun advertises itself as the
  resolver, so routing rules and the DNS query log cover devices that never
  opted in to anything.
- **A LAN of several ports.** Sockets and the radio are bridged into one
  segment — same subnet, one DHCP scope, clients on either side see each
  other.
- **WAN in the shapes an ISP link comes in**: DHCP (what providers call IPoE),
  static, **PPPoE**, VLAN tagging, MAC cloning. With PPPoE or a VLAN the
  traffic leaves on a different interface than the port the cable is in, and
  NAT, the firewall and the counters follow it.
- **WiFi access point**, gated on a capability probe: plenty of adapters can
  only join networks, not create them, and discovering that when hostapd
  refuses to start means the working setup is already dismantled.
- **Commit-confirm watchdog.** Router mode has no fallback — PiTun *is* the
  router — so an apply that breaks the network would leave nobody able to undo
  it. The box reverts to gateway unless a human confirms, and an unconfirmed
  apply never survives a reboot.
- **The uplink accepts nothing new from the internet.** One blanket rule
  rather than a list of ports to close. The panel, SSH and xray's inbounds all
  bind `0.0.0.0` — they stay reachable over the LAN and invisible from
  outside. Two exceptions keep the link working: DHCP replies, which arrive as
  NEW rather than RELATED, and the ICMP that PMTU discovery needs.
- **Optional access from the uplink**, off by default, for a PiTun that sits
  behind another router — that "WAN" is your own network. Refused outright if
  the uplink address turns out to be public.
- **Uplink diagnosis** built on nftables counters, because the rules a WAN
  depends on fail silently.

### Also in this release

- **Connection-lifetime policy for Xray**, for the box's own instance and every
  registered panel. Xray's `connIdle` of 300 s kills an idle *pooled*
  connection, so the next request on that socket hangs — the "works, then it
  doesn't" that SDK and agent clients hit — and the half-close timers cut long
  streaming answers. Nothing set any of it before. Panels are patched, never
  overwritten, and **Apply to all panels** pushes a change to the fleet.
- **The installer produced a box with no panel at all.** `nginx.conf` has
  carried an unconditional `listen 443 ssl` since v1.5.2 while `install.sh`
  generated no certificate, so nginx aborted — taking port 80 with it, since
  it is the only service publishing either. Every one-liner install since
  v1.5.2 landed that way.
- **A network card present but unusable is now named as such** — "no adapters
  found" is the wrong thing to say about hardware sitting on the PCI bus.
- Searchable country picker for the WiFi regulatory domain, with flags and
  localised names.

### Upgrading

Standard update path, verified from v1.6.0-beta.2 through to this release: the
database is backed up first, migrations run, and a box in router mode brings
itself back without help. Ships migrations **023–025**, all additive. Nothing
about router mode activates until you choose it.

**Secrets:** the WiFi passphrase and the PPPoE password are write-only — set
but never returned, and redacted from configuration backups unless secrets are
explicitly included.

**Full diff:** https://github.com/DaveBugg/PiTun/compare/v1.5.3...v1.6.0

## v1.6.0-beta.3 — 2026-08-14

**Beta — what a reboot found.** beta.2 had run on hardware but had never been
switched off and on again. It did not survive: the box came back claiming to
be a router while behaving as a gateway. That, and publishing the panel on the
uplink turning out to work for SSH and not for the panel, are what this fixes.

### Fixed

- **A reboot left the box claiming router and behaving as gateway.** Three
  causes, all of them about boot differing from an operator pressing Save.
  The reconcile ran before the hardware had finished arriving — a wifi adapter
  appears only once its firmware has loaded, and the backend is up in seconds —
  so it asked, got "port is not present", and gave up. It gave up *without
  cleaning up*, leaving both sidecars resurrected by Docker's own restart
  policy: dnsmasq serving DHCP for a bridge that no longer existed, hostapd
  crash-looping on a missing radio. And it was a single attempt, so a LAN cable
  plugged in a minute later changed nothing. Boot now waits for the configured
  ports, tears the dataplane down if it cannot restore it, and the watchdog
  retries once a minute while the settings say router and the dataplane is
  absent.
- **Publishing the panel on the uplink only opened half the path.** With both
  toggles on, SSH answered from the WAN and the panel did not: SSH is a host
  service and reaches INPUT, while the panel is a container with published
  ports, so the request is DNAT'd and *forwarded* — a chain whose policy is
  drop. Worse than a missing feature, because the operator turns that toggle on
  precisely so they can confirm after the switch, and could not, so the
  watchdog reverted a working router.
- **The LAN address ended up on both the bridge and the member.** The port
  needs a persistent address — without one there is nothing for the next apply
  to read after a reboot — and NetworkManager puts that address straight back
  the moment the bridge takes it. Members are now taken out of its hands while
  enslaved and handed back on teardown.
- **TCP MSS is clamped to the route MTU**, without which a PPPoE uplink hangs
  on large transfers while small requests work.
- The ICMP counter is read before conntrack, where it can actually see the
  PMTU messages it exists to detect, and zero is no longer reported as a
  warning on an uplink that has an address.
- Diagnosis reports when traffic is leaving by a port that isn't the uplink —
  NAT and a firewall on a link nothing uses, with every other check healthy.

### Added

- **A network card present but unusable is now named as such.** "No wireless
  adapters found" is the wrong thing to say about a card sitting on the PCI
  bus. The inventory reports controllers that produced no interface and
  separates the two readings — nothing bound the device, or a driver is bound
  and produced no interface anyway, which in practice means firmware it could
  not load. Found the hard way: a purged firmware package cost an evening.

### Notes

- No new migrations; head remains 025.
- Verified on hardware: reboot with a LAN cable restores router mode
  unattended; a client on the LAN resolves DNS, pings out and pulls 1 MB
  through NAT; the update path preserves the database and brings the router
  back by itself.
- 5 commits. Tests: 188 router-mode, 96 frontend.

## v1.6.0-beta.2 — 2026-08-14

**Beta — router mode, first hardware run.** beta.1 had never been switched on
outside tests. This is what a two-port mini PC found: a clean install that left
the panel unreachable, an access point that broadcast nothing while reporting
success, and a router you could not switch back off. Everything below was
observed on real hardware, not reasoned about.

Upgrading from beta.1 is worthwhile even if you never enable router mode — the
installer and X-ui fixes apply to every box.

### Fixed — install

- **The one-liner install left the panel unreachable on both 80 and 443.**
  `nginx.conf` has carried an unconditional `listen 443 ssl` since v1.5.2, but
  `install.sh` never generated a certificate — the word does not appear in it.
  nginx aborts outright when the files are missing, and since it is the only
  service publishing either port, the panel was gone from *both* while the
  container crash-looped. Every one-liner install since v1.5.2 landed this way;
  it went unnoticed because our own boxes were provisioned through
  `03-deploy.sh`, which does generate the cert.
- **The sidecar build shipped inert.** `build-sidecars.sh` referenced `$DOCKER`
  while declaring `DOCKER_CMD`; under `set -u` that aborts on the first loop
  iteration, so the dnsmasq and hostapd images were never built by any caller —
  the exact failure the script had just been extracted to fix.
- **avahi came back within seconds** of being disabled and kept UDP/5353, which
  xray needs for DNS. Only the service was masked, not the socket unit that
  re-activates it, and masking never kills a running process.
- The installer no longer claims success without looking: `compose up -d`
  returns 0 for a container that starts and immediately dies, so it printed
  "PiTun is up" over a dead stack.

### Fixed — router mode

- **"Auto" WiFi channel put nothing on the air.** `channel=0` runs hostapd's
  ACS, which needs noise-floor figures the driver may not report — mt7921
  doesn't — and hostapd then loops over every channel forever *without
  exiting*. The container looked healthy while no SSID existed. Auto now
  resolves to a fixed channel, and the start path asks the radio whether it
  actually entered AP mode rather than trusting that the process survived.
- **Bridging the LAN stranded the operator in router mode.** Enslaved ports
  were dropped from the inventory, so the moment the bridge came up the
  assigned ports vanished, the panel reported one port on a three-port box, and
  validation rejected the stored configuration — including the request to turn
  router mode *off*. Leaving router mode is no longer validated at all: gateway
  is the resting state and the escape hatch.
- **A save that changed nothing rebuilt the network.** Any patch touching a
  router key tore the bridge down and back up and restarted hostapd and
  dnsmasq — indistinguishable, from a client, from the router rebooting — and
  re-armed the confirm window on an already-confirmed router, which then
  reverted itself three minutes later.
- **No TCP MSS clamping.** A PPPoE uplink carries 1492 bytes; LAN clients
  announce MSS for their own 1500. Without clamping the router depends on ICMP
  "fragmentation needed" reaching the sender, which the public internet drops
  often enough that it is not a plan. DNS resolves, ping works, small pages
  load, large transfers hang forever.
- **The ICMP counter could not see what it counted.** It sat after
  `ct state established,related accept`, and the packets it exists to observe
  are exactly what conntrack marks RELATED — so it read zero on a healthy link
  and could never have detected the path-MTU black hole it was added for.
- The LAN address is found on whichever member holds it, the radio may be any
  LAN member rather than only the primary, and the confirm countdown is driven
  by the box's own `seconds_left` — a box whose clock is hours off used to
  promise three hours where three minutes were left.

### Added

- **A LAN can be several ports.** `br-lan` bridges them into one segment —
  same subnet, one DHCP pool, wired and wireless clients seeing each other.
  The radio is joined by hostapd itself rather than from both ends, which
  races.
- **The uplink can publish the panel and SSH** (both off by default). Useful
  when PiTun sits behind another router, where that "WAN" is your own network.
  Refused outright if the uplink address is public. Turn it on *before*
  switching, not after.
- **A dedicated Router page** between Diagnostics and Settings, naming the two
  deployments — behind an existing router, or first in line facing the ISP —
  so it is clear which fields apply.
- **Country picker with names and flags** for the WiFi regulatory domain,
  searchable, no new dependency.
- **A banner when the panel stops answering at this address**, pointing at the
  LAN one — the switch to router mode is made from a page served by the port
  that is about to stop serving it.
- **`scripts/pppoe-test-rig.sh`** — a local PPPoE concentrator on a veth pair.
  PPPoE frames don't route, so it cannot be tested remotely and was shipping
  unexercised. The rig proved the path works and found the MSS and default-route
  faults above.
- Diagnosis now reports when traffic is leaving by a port that isn't the
  uplink: NAT and firewall on a link nothing uses, while every other check
  reads healthy.

### Notes

- No new migrations; head remains 025.
- The default WiFi network name is now `PiTun`. Broadcasting stays **off**
  until switched on.
- 13 commits. Tests: 1299 backend, 96 frontend.

## v1.6.0-beta.1 — 2026-08-13

**Beta — router mode.** PiTun can now *be* the router instead of sitting beside
one: it takes the ISP uplink, hands out addresses on the LAN, does NAT, and
optionally serves the WiFi itself. Gateway mode is untouched and remains the
default; nothing changes for existing installs unless the mode is switched on
deliberately. Ships DB migrations 023-025.

**This has never been enabled on real hardware.** Treat the first switch-on as
an experiment: do it with physical access to the box, not over SSH from the
LAN it is about to reconfigure.

### Added

- **Router mode.** Offered only on hardware with two or more physical NICs, and
  never switched on automatically. One port faces the ISP, the other the home
  network; the choice is explicit in **Settings → Network**.
- **DHCP server** for the LAN (dnsmasq sidecar), with pool, lease time and
  per-device reserved addresses assigned from the Devices page. PiTun
  advertises itself as the resolver, so routing rules and the DNS query log
  apply to devices that never opted in to anything.
- **WAN acquisition**: DHCP, static, **PPPoE**, VLAN tagging and MAC cloning —
  the shapes an ISP link actually comes in. With PPPoE or a VLAN the traffic
  leaves on a different interface than the port the cable is in, and NAT, the
  firewall and the counters follow it.
- **WiFi access point** (hostapd), gated on a capability probe: many adapters
  can only join networks, not create them, and finding that out when hostapd
  refuses to start means the working setup is already dismantled. An
  undetermined answer says so rather than blaming the hardware.
- **Commit-confirm watchdog.** Router mode has no fallback — PiTun *is* the
  router — so an apply that breaks the network would otherwise leave nobody
  able to undo it. The box reverts to gateway unless a human confirms the
  network still works, and an unconfirmed apply never survives a reboot.
- **Uplink diagnosis** built on nftables counters, because the two rules the
  WAN depends on fail silently: no DHCP replies at all, versus no ICMP coming
  back — the path-MTU black hole where large transfers hang while DNS and ping
  look fine.
- **Connection-lifetime policy** (X-ui page), for the box's own xray and every
  panel at once. Xray's defaults are tuned for short browser sessions: an idle
  *pooled* connection dies after five minutes and the next request on that
  socket hangs, and the half-close timers cut a streaming answer after 2–5
  seconds — the "works, then it doesn't" that SDK and agent clients hit.
  Nothing in PiTun set any of it before. Panels are patched rather than
  overwritten, so outbounds, routing and stats flags survive; applied
  automatically on deploy and on registration, and **Apply to all panels**
  pushes a change to the fleet. Inbound TCP keep-alive comes with it — with an
  hour-long idle timeout, a client that vanished without a FIN would otherwise
  hold its slot the whole hour.

### Changed

- **The uplink accepts nothing new from the internet.** One blanket rule rather
  than a list of ports to close, because a list has to be maintained and a
  forgotten port is an exposed service. The panel, SSH and xray's DNS / SOCKS /
  HTTP inbounds — all of which bind 0.0.0.0 — are reachable over the LAN and
  invisible from outside. Two exceptions keep the link working: DHCP replies
  arrive as NEW rather than RELATED, and PMTU discovery needs its ICMP back.
- **Install paths now build the router-mode sidecars.** dnsmasq and hostapd are
  not compose services (the backend starts them on demand), so `compose up`
  never built them and boxes installed through the one-liner had no images at
  all. Extracted into `scripts/build-sidecars.sh`, called from every path.

### Fixed

- The offline deploy shipped neither `nginx.conf` nor `frontend/nginx-spa.conf`,
  both mounted as files — Docker created the missing sources as empty
  directories and the stack could not come up. It also generated no TLS
  certificate, as did `setup-vm.sh`; nginx aborts on `listen 443 ssl` without
  one, and since it is the only service publishing 80 and 443, that took the
  panel down on both ports rather than just HTTPS.
- Four assignments aborted their install script under `set -euo pipefail`, each
  taking the fallback written directly below it with them — including one in
  `01-first-boot.sh` that died after restarting sshd but before setting the
  static IP, forwarding and hostname.
- A failed port probe in the panel reported "this box has 0 physical ports",
  which is a claim about the hardware that was never established. It now says
  the probe failed, and names a 404 as an out-of-date backend.

### Notes

- Migrations 023-025: `nodecircle.subscription_id`, `device.dhcp_reserved_ip`,
  and a unique index on the latter. All additive; gateway-mode behaviour is
  unchanged.
- The WiFi passphrase and the PPPoE password are write-only — set but never
  returned, and redacted from backups unless secrets are explicitly included.
- 30 commits, reviewed adversarially in four passes before release.

## v1.5.3 — 2026-08-11

Two ways to stop hand-maintaining state: a NodeCircle can now track a
subscription automatically, and the whole configuration can be exported to (and
restored from) a single file. Ships DB migration 023.

### Added

- **NodeCircle auto-sync from a subscription.** Link a circle to a subscription
  and every refresh keeps its membership current: nodes the panel still serves
  are kept or **added** — including one that came back under a new address, which
  arrives as a new id and previously had to be re-added by hand — while nodes the
  panel dropped leave. Members you picked yourself, or that came from another
  subscription, are always preserved. Unlinked circles behave exactly as before
  (dangling ids pruned, "check members" badge), so nothing changes unless you opt
  in. Membership changes are reported in Recent Events as `circle.synced`.
- **Whole-box configuration backup.** **Settings → Backup & Restore** exports
  settings, subscriptions, nodes, routing sets and rules, DNS rules, balancer
  groups, node circles, devices and UA templates as one JSON file, and restores
  it onto a fresh box.
  - **Secrets are opt-in** (`include_secrets`, off by default), so the file you
    share for debugging carries no node credentials or subscription URLs — and
    restoring such a file never blanks the credentials already on the box.
  - **Restore previews before it writes**: per-section add / update / delete
    counts plus warnings, then an explicit confirm. `merge` adds and updates;
    `replace` additionally deletes rows the backup doesn't contain.
  - The dataplane is regenerated and xray reloaded afterwards, so restored
    routing and DNS take effect immediately.
  - Endpoints: `GET /api/system/backup`, `POST /api/system/backup/preview`,
    `POST /api/system/backup/restore`.

## v1.5.2 — 2026-08-06

Adds HTTPS for the panel (per-install cert + downloadable local CA), disables
host IPv6 by default on clean installs, and surfaces NodeCircles that a
subscription refresh shrank.

### Added

- **HTTPS for the panel.** The reverse proxy now serves the UI over TLS on
  **443** alongside plain HTTP on 80, so a cert issue can't lock you out. A
  per-install certificate is signed by a local **PiTun CA**, generated before
  nginx starts (`scripts/gen-cert.sh`), with the box's LAN IP + `pitun` /
  `pitun.local` in the SAN. **Settings → HTTPS** offers the root CA for
  download — trust it once to drop the browser warning. WebSocket / log
  streams upgrade to `wss://` automatically. Existing boxes pick it up on the
  next deploy.
- **NodeCircle "shrank by refresh" highlight.** When a subscription refresh
  removes a node that belonged to a circle, PiTun records a `circle.pruned`
  event (Recent Events) naming the affected circle(s), and the NodeCircles
  page flags any circle with a missing member or fewer than 2 nodes with a
  **check members** badge. Covers the case where a provider moves a node to a
  new address — it comes back as a new id and isn't auto-re-added.

### Changed

- **Host IPv6 is disabled by default on a CLEAN install** (`disable_ipv6=true`
  seeded for fresh DBs only). PiTun's TPROXY is IPv4-only, so this avoids a
  class of IPv6-path surprises; existing installs keep whatever they had
  (`INSERT OR IGNORE` — an upgrade never flips it). Client-side IPv6 leaks
  were already closed by `dns_query_strategy=UseIPv4`.
- **Dark-theme polish.** Blue type/mode pills (rules / vmess / src_ip) use a
  desaturated grey-blue in dark mode instead of the saturated blue-900 wash.

### Housekeeping

- Sanitized example identifiers in a few source comments and test fixtures
  (no behaviour change).

## v1.5.1 — 2026-08-06

Fixes the active node reporting no speed on a general sweep, adds a REALITY
dest / SNI scanner to x-ui inbound creation, and a small dark-theme refresh.

### Added

- **REALITY dest / SNI scanner at inbound creation.** Creating an x-ui inbound
  from a REALITY preset gains a **Scan (via active node)** button that probes
  the SNI field's target — a domain OR a bare IP — through the active node and
  reports TLS 1.3 / HTTP-2 suitability plus the certificate the endpoint
  presents, so a bare-IP scan surfaces the domain behind it (usable as the
  serverName). Mirrors 3x-ui's reality-sni scan, routed like every other
  server op. No hardcoded candidate lists — it scans exactly what you enter.

### Fixed

- **The active node reported "no speed" on a general / auto speed sweep.**
  Every speed test spun up a throwaway xray, which for the *active* node opens
  a SECOND tunnel to the same server — fatal for WireGuard, which holds one
  session per peer key: the temp test and the live tunnel fought, the
  reachability gate flapped to "unreachable", and the reading failed (briefly
  disrupting the live tunnel too). The active node is now measured through the
  live tunnel — config_gen adds a loopback `speed-probe` inbound pinned to the
  active outbound and the test reuses the session already up. No second
  session, no disruption, an honest number. Non-active nodes are unchanged.

### Changed

- **Failed speed checks are visible.** A node the sweep couldn't measure now
  shows an amber `no speed · <age>` badge instead of a blank row — the check
  is stamped so the failure persists across reloads.
- **Dark-theme polish.** The main content pane now matches the sidebar colour,
  and the brand accent returns to the original sky-blue ramp in dark mode only
  (light keeps the TailAdmin indigo).
- Removed the redundant "Check SNI" button from the add-node form — the scan
  belongs at inbound creation, not when registering an already-existing node.

## v1.5.0 — 2026-08-05

Promotes v1.5.0-beta.1 to stable and lands a UI-framework refresh, a full
Russian translation sweep, and hardening against the "gateway points at itself"
install footgun. Everything from the beta — quality-aware NodeCircle rotation,
background auto speed-checks, the unified reachability-gated speed test, login
lockout and opt-in GeoIP flags (DB migrations 019–022) — ships here.

### Added

- **Routing self-loop protection (Settings → Network).** State read, apply and
  the gateway probe now detect and refuse a default route that points at the
  box's own IP — the "a new device set its PiTun gateway to itself" footgun.
  The Network page flags it in red and blocks re-applying a self-referential
  gateway; the install/deploy scripts add an `IP == GATEWAY` guard so the loop
  can't be baked in at first boot.
- **Knowledge Base + README refresh.** New KB sections (Speed Tests & Node
  Health, Host Network, Direct Connection, Updates, TLS Fragment) plus updated
  Node Circles / Subscriptions / Security sections, all bilingual EN/RU; the
  README feature list and version pins were brought up to date.

### Changed

- **UI framework: Tailwind v3 → v4** (CSS-first `@theme`) with the TailAdmin
  palette as the base, keeping PiTun's variable structure. Light-theme contrast
  fixed page by page.
- **Russian localisation sweep.** Pages that lacked `useT` (GeoData, Balancers,
  Diagnostics, Logs, Login, routing / rule editors, …) are now translated, with
  technical terms kept in English.
- **Sidebar** reordered into logical groups with thin separators, a scrollable
  nav that never exceeds the viewport, and distinct icons (Balancers no longer
  shares the Nodes glyph).
- **Install / deploy DNS hardening.** `02-install-stack.sh`, `03-deploy.sh` and
  `setup-vm.sh` now check ports 53 / 5353, remove the native `systemd-resolved`,
  and make `/etc/resolv.conf` a static PiTun-owned file so the box's own name
  resolution (hostname) stays reliable; `03-deploy.sh` self-heals already-
  installed boxes on the next deploy.

### Fixed

- **"Speed All" no longer 504s** — it reuses the background auto-check sweep
  (one-off, forced scope "all"), so a large node set can't time out at the
  reverse proxy; the sweep order now checks the newest nodes first.
- A latent `warn: command not found` (`set -e` crash path) in
  `02-install-stack.sh`.

## v1.5.0-beta.1 — 2026-08-04

**Beta.** Smarter node-circle rotation driven by real speed data, an automatic
background speed-check, a unified speed test that gates on reachability, plus
login lockout and optional GeoIP flags. Ships DB migrations 019–022.

### Added

- **NodeCircle quality-aware rotation.** Circles gain a **`best`** mode and two
  candidate filters — **`max_latency_ms`** (drop high-RTT nodes) and
  **`min_speed_mbps`** (drop nodes whose last speed reading is below a floor;
  never-tested nodes get the benefit of the doubt). A **smart-skip** keeps a
  scheduled rotation from moving off a healthy, low-latency active node — manual
  "rotate now" still always rotates.
- **Automatic speed checks.** A background sweep (Nodes → **Auto-checks**)
  speed-tests a chosen scope — **all / a subscription / a group / specific
  nodes** — on an interval, so `best` / `min_speed` and the UI stay fresh
  without manual testing. Sequential (a speed test saturates the uplink), with a
  per-node staleness guard and per-node error isolation. `POST /api/autocheck`
  + `run`.
- **Per-node speed history in the UI.** The last reading (average **and** peak)
  and its age show on the node card; a reading older than 6h is flagged so a
  stale number never reads as current. Persisted, so it survives a restart.
- **Login lockout.** After 5 consecutive failed logins an account is locked for
  15 minutes (HTTP 429 + `Retry-After`); a successful login resets the counter.
  PiTun is LAN-only with no captcha, so this is the primary brute-force guard.
- **Optional GeoIP flags.** Imported node names can be prefixed with a country
  flag (`🇳🇱 vless-nl`). Fully opt-in and licence-clean — nothing is shipped or
  downloaded; drop a MaxMind `GeoLite2-Country.mmdb` next to the geoip/geosite
  data and it lights up, absent it's a silent no-op.

### Changed

- **One speed-measurement path** for the manual button, "speed all", the live
  stream and the auto-check. It now **gates on reachability first** — two
  popular 204 endpoints (Google, Cloudflare) with a retry — and only then
  measures, so a dead node fails in ~1s instead of grinding every download
  fallback. The number is the **average after a warm-up plus the peak** steady
  window (previously a single curl figure), and both avg and peak are saved.

## v1.4.12 — 2026-08-04

Hotfix.

### Fixed

- **Self-update could brick itself after the first update.** The update
  agent's systemd unit executed `pitun-update.sh` directly, but the repo
  ships its scripts non-executable (`100644`) and a source re-extraction on
  update drops any `+x` bit — so the *next* update failed to spawn the agent
  with `status=203/EXEC` (`Permission denied`) and the UI Update button went
  dead. The unit now invokes the script via `bash` (no `+x` needed, matching
  every other script here), and `pitun-update.sh` is additionally tracked
  executable so extraction preserves the bit. Already-affected boxes need a
  one-time `chmod +x /opt/pitun/scripts/pitun-update.sh` (or the bash-unit
  edit) before they can update again.

## v1.4.11 — 2026-08-04

Hotfix.

### Fixed

- **In-UI update reported "failed" right after it succeeded.** The update
  agent (`pitun-update.sh`) runs under `set -u`, and its temp-dir cleanup
  `trap 'rm -rf "$tmp"' RETURN` could re-fire on a later function return —
  after `$tmp` had gone out of scope — aborting the script with
  `tmp: unbound variable`. This happened *after* the update had already
  applied and written an `ok` status, so the box ended up on the new version
  while the systemd unit went to `failed`. The trap now guards with
  `${tmp:-}`, so a clean update ends clean.

## v1.4.10 — 2026-08-04

Bundled **xray-core moves to 26.7.28**, and every server / panel operation can
now be run **through the active node or straight past it** with a per-page
**Direct** switch. New node diagnostics land on the dashboard — a live
streaming speed test, a one-tap reachability check, single-node URI export —
plus an SNI scanner in the node form and a fix for the WireGuard speed test on
IPv4-only hosts.

### Added

- **TLS ClientHello fragmentation (anti-DPI).** A **Settings → TLS Fragment**
  toggle splits the outgoing TLS ClientHello across several packets so a DPI
  box cannot match the SNI in a single read. Entirely client-side — the server
  is unaware and reassembles the stream normally. Off by default; when on, only
  proxy entry hops are routed through a `fragment` freedom outbound (chain relay
  hops, `freedom` / `blackhole` / `dns` and reserved tags are never touched),
  with tunable packet mode / length / interval. Needs a bundled xray 26.x.
- **Direct-connection switch, everywhere.** By default every SSH / panel
  operation (server test, deploy, uninstall, WireGuard clients, x-ui sync /
  healthcheck / inbounds / clients, chain create / healthcheck / clients /
  export) now dials **through the active node** — the same tunnel the LAN
  uses — instead of straight off the host. A themed **Direct** toggle in each
  page header (Servers, x-ui, Chains) and in the Deploy modal flips a single
  operation back to a direct dial (SO_MARK bypass) for reaching a box while the
  active node is down. Backend honours `?direct=` on every `/servers` and
  `/xui` route.
- **Live speed test.** The node speed test now streams Mbps as it runs, reports
  the **average after a 2 s warmup** and the **peak**, and runs over a longer
  time-box against a multi-CDN target list for a more honest number.
- **Reachability check.** One tap confirms a node actually carries traffic to
  the internet (204 through the live tunnel), separate from raw link speed.
- **Single-node URI export.** Copy a node's `vless://` (etc.) share link to the
  clipboard straight from its card.
- **SNI / REALITY-dest scanner in the node form.** Probe a candidate host for
  TLS 1.3 + HTTP/2 before saving it as the REALITY masquerade target, routed
  through the active node.

### Changed

- **xray-core bumped to 26.7.28** (baked into the backend image). The runtime
  SHA-256 pins in `install.sh` are kept in lock-step with the Dockerfile so the
  in-UI updater's post-load integrity check passes on the new binary.
- **Clearer node-card actions** — distinct icons for activate (highlighted when
  active), speed, reachability and URI export.

### Fixed

- **WireGuard speed test failing with "failed to find available ipv6 table".**
  Commercial WG configs ship both an IPv4 and an IPv6 interface address; xray's
  WireGuard netstack could not bring up the IPv6 side on an IPv4-only host and
  aborted the whole outbound. The IPv6 interface address is now dropped when
  generating the config, so WG nodes test (and route) cleanly. Only WireGuard
  was affected — vless / vmess / trojan / ss carry no interface address.

## v1.4.9 — 2026-08-02

Hotfix.

### Fixed

- **A single node with the `raw` transport 500'd the whole node list.**
  Xray (v25.x) renamed the plain `tcp` transport to `raw`, and panels emit
  `type=raw` in share links. A subscription imported such a node verbatim,
  and because the `/api/nodes` response validates every row, that one
  unknown value made the entire list endpoint fail — the dashboard then
  showed "No active node selected" even though the active node was set and
  routing fine. `raw` is now recognised as the alias for `tcp` it is:
  folded on import (URI / Clash / JSON), accepted on read, and generated as
  `tcp` in the xray config so every bundled xray version accepts it. The
  paginated `/api/nodes/page` was unaffected, which is why only the
  Dashboard's node picker broke.

## v1.4.8 — 2026-07-31

PiTun now **updates itself from the web UI**, fetching releases through the
active node so a throttled direct route is not a problem. The pinned 3x-ui
panel version moves from `v3.1.0` to `v3.6.0`, with both generations managed
side by side. The rest of the release is a sweep of logic and
frontend-to-backend interaction bugs found in a full audit — most visibly, a
deleted active node no longer sends the whole LAN out unproxied, a speed test
no longer loses its result when you paginate or leave the page, and a node
whose relay was deleted now says so instead of failing silently.

### Added

- **Updates from the UI.** **Settings -> Updates** checks GitHub, shows what is
  new and applies it with progress. The backend deliberately cannot apply an
  update itself — doing so restarts the very container serving the request —
  so it writes a request file on the shared volume and a systemd path unit on
  the host (`pitun-update.sh --agent`) does the work. Progress travels back the
  same way, which is why the panel keeps reporting correctly straight through
  the backend restart. Endpoints: `GET /api/system/update/check`,
  `GET /api/system/update/status`, `POST /api/system/update/start`.
  - "Could not reach GitHub" never renders as "you are up to date" — on a box
    that TPROXYs its own traffic a dead tunnel takes GitHub with it, so the
    reply names the route that answered (`active node` / `direct` /
    `unreachable`).
  - Installing a build older than 1.4.8 **removes this panel**, so a downgrade
    is called out before it happens, with the shell command to come back.
  - Re-installing the current version is offered as the repair path.
  - After a verified-healthy update, superseded Docker images are dropped and
    only the **3 most recent** DB snapshots are kept. Neither runs on failure:
    that is exactly when the old artefacts are worth having.
- **`scripts/pitun-update.sh` — unattended updates.** Asks GitHub for the
  latest release, compares it with the version the backend reports, and hands
  over to `install.sh` when there is something newer. The interesting part is
  the network path: this box TPROXYs its own traffic, so the updater first
  probes xray's local SOCKS inbound and fetches **through the active node**
  (useful where GitHub is throttled), falling back to the direct route when
  the tunnel is down — an update must never be blocked by the very tunnel it
  might be fixing. `--check` reports without touching anything (exit 10 when
  an update is available), `--install-timer` adds a daily systemd timer that
  reports by default and only applies with `--apply`.

### Changed

- **3x-ui pin bumped to `v3.6.0`** in `setup-xui-server.sh`, for both install
  modes (bare and x-ui-pro). The upstream installer scripts are still fetched
  at immutable commit SHAs, and now additionally verified by **sha256 content
  hash** before anything executes them (`fetch_pinned`) — a rewritten tag or a
  tampered download aborts the install instead of running.
- **Non-interactive install went env-driven.** v3.6.0's `install.sh` accepts
  `XUI_NONINTERACTIVE=1` / `XUI_SSL_MODE` / `XUI_DB_TYPE` instead of prompt
  feeding; both install branches export them, replacing the old
  `printf '4\nn\n'` pipe.

### Fixed

- **v3.6.0 moved its UI-internal controllers** (`/panel/setting/*`,
  `/panel/xray/*`) under `/panel/api/...`; the old paths answer with the new
  web UI's SPA shell or 404. `XuiClient` now probes the new mount first and
  falls back to the old one (cached per client), so API-token bootstrap and
  chain template pushes work against both v3.1.x and v3.6.x panels.
- **Add-inbound against a v3.6.0 panel** rejected the legacy empty-string
  defaults (`"tgId": ""`) in the preset's embedded client — the panel now
  parses `settings.clients[]` strictly on `inbounds/add|update`, not just on
  the per-client endpoints. Numeric/bool fields of embedded clients are now
  coerced before every inbound write.
- **Creating a proxy chain broke every ordinary inbound on the relay panel.**
  The generated `xrayTemplateConfig` declared an outbound tagged `api` and
  placed it first. Xray's Commander already owns that tag, and `outbounds[0]`
  is where traffic matching no routing rule goes — so plain inbounds (which
  have no rule) had their traffic handed to the API handler and got zero bytes
  through, while the chain itself kept working. The template now declares only
  `direct` (first, as the default egress) and `blocked`, matching the stock
  3x-ui layout. Re-saving an existing chain re-pushes a corrected template.

#### Dataplane — routing that silently did not apply

- **Deleting the active node left `active_node_id` dangling**, and the next
  config regeneration — any rule, DNS or settings edit — quietly produced a
  config with no proxy outbound, so everything meant for the tunnel went out
  direct. The health checker stayed silent because there was no node left to
  check. Deletion now re-points to a surviving node (or stops the proxy and
  says so) and re-applies the dataplane. Same for a subscription delete that
  takes the active node with it.
- **A node whose relay was deleted broke silently.** `chain_node_id` has no FK
  constraint, so the pointer survived deletion: xray skipped the outbound,
  probes followed the dead pointer, speed tests returned nothing, and the list
  still showed a healthy "chained" badge. The subscription paths (delete with
  nodes, and refresh dropping nodes that vanished from the panel) now clear
  those links and record an event naming the affected nodes, and every node
  read reports `chain_orphan` so rows broken by an older version surface too —
  the UI marks them **chain broken** and keeps the link visible so it can be
  repaired.
- **MAC rules never reached nftables.** `mac` rules are invisible to xray by
  design — nftables owns L2 — but a rule change only reloaded xray, so a new
  MAC bypass did nothing and, worse, a deleted one kept bypassing until the
  next restart. Rule changes now re-apply both layers.
- **`POST /system/mode` only wrote a setting.** Switching to Bypass on the
  Dashboard left nftables TPROXYing and xray on the old config while the UI
  reported the new mode. The switch now applies both layers.
- **Subscription refresh never reloaded xray.** A panel rotating a Reality key
  or an SNI updates the row in place — the fingerprint still matches — while
  the running xray kept dialling with stale crypto. Health checks agreed,
  because they connect to the address from the fresh row. Refresh now reloads
  when it changed a node the config actually uses.
- **`/system/start` and `/system/restart` applied nftables before xray** and
  never rolled back, so a failed start left the LAN redirected into a TPROXY
  port with nothing listening. Order reversed to match the routing-set path.
- **A circle's balancer stayed on its cold-start `random` after any reload** —
  every new connection went to a random member, including ones a failover had
  just rejected, while the UI showed one specific node. The gRPC pin now
  retries until xray's API is up, and warns instead of failing silently.
- **Failover could overwrite a manual node switch** made while it was still
  probing candidates. It now re-checks that the failed node is still active.
- **Config writes are atomic.** Overlapping writers (scheduled rotation vs. a
  manual reload vs. failover) truncated the same file in place, so a reader —
  or `xray run -test` — could see half a document.

#### Speed test

- **The result survived neither navigation nor pagination.** It lived in page
  state and was written from per-mutation callbacks, so leaving the page threw
  it away, a second test stranded the first row on "testing..." forever, and
  the spinner tracked the wrong node. Results and in-flight state now live in
  the query cache.
- **A pinned active node never showed its result at all** — the row that
  renders it existed only inside the list.
- **Speed All** dies at the reverse proxy's 120s ceiling on a large node set;
  it now says so instead of silently stopping.
- **A leaked xray process on startup timeout.** The timeout branch returned a
  3-tuple where the caller unpacked four, so cleanup ran on nothing: the
  process outlived the request, holding a temp config with the node's
  credentials. Ports are now reserved by binding instead of guessed, so a
  collision can no longer route one node's measurement through another's
  tunnel.

#### x-ui and chains

- **A failed chain poisoned the whole relay panel.** Its channels carry empty
  Reality material, and the combined template included them, so the next push
  produced an outbound with an empty `publicKey` — xray refused to start and
  every inbound on that panel went down. Only live chains are included now.
- **Deleting a trojan / shadowsocks / socks client always failed with 502.**
  Those clients have no `id` field, and the lookup matched on `id` alone. It
  now matches the natural key (`id` -> `password` -> `user` -> email).
- **Sync deleted a live trojan client's exported Node**, because the cache row
  stored an empty key that could never match the panel. New rows store the
  natural key, and legacy rows are adopted on the next sync instead of being
  treated as vanished.
- **Deleting a channel could delete another chain's Node** — the cleanup
  matched by name suffix and relay host, which two chains can share. It now
  uses the recorded export links.
- **Deleting a whole chain left its exported Nodes behind**, pointing at UUIDs
  the relay no longer knows.
- **`degraded` was documented and rendered but never set** — drift found by a
  chain healthcheck vanished when the dialog closed. It is persisted now.

#### Deploy jobs and logs

- **A failed install could show a green "Install succeeded".** A script exiting
  non-zero still finalizes the job as `succeeded` (the runner returns the
  failure as a result), and the modals rendered the raw status. Both now use
  the same projection as the tasks page.
- **A dropped WebSocket froze the deploy modal forever**, because treating the
  drop as "finished" also switched off the polling fallback.
- **Two open Logs tabs split the xray stream between them** — one shared queue
  handed each line to exactly one reader, so a backgrounded tab quietly ate
  half the lines. Each viewer now gets its own queue.
- **Errors from system mutations were swallowed** — start/stop/mode/active
  node/settings had no error handling anywhere, so a 400 explaining a rejected
  `inbound_mode`, or a 503 asking you to retry, produced nothing on screen.

## v1.4.7 — 2026-07-29

The User-Agent presets a subscription fetches with are no longer baked into the
code. They now live in an editable table you manage from the Subscriptions page,
and a template can carry extra request headers for panels that check more than
the UA string.

### Added

- **User-Agent templates.** The nine presets that used to be two hardcoded Python
  dicts (`v2ray`, `clash`, `sing-box`, the four Happ profiles, `streisand`,
  `chrome`) are now ordinary rows in a new `useragenttemplate` table, seeded by
  migration `018`. Manage them from **Subscriptions → UA templates**: a table with
  add / edit / delete, and an editor for the name, key, UA string and description.
  Bumping Happ's app version or Chrome's build number when a panel starts rejecting
  a stale fingerprint no longer needs a redeploy.
- **Custom request headers per template.** A template can declare extra headers
  sent alongside its User-Agent — for panels that also gate on an API key, a
  `Referer`, or a device fingerprint. Leaving a value **empty removes** that header
  from the request instead of sending it blank, which is how you drop
  `Accept-Encoding` for panels that mishandle gzip.
- **Export / import.** Download the whole catalogue as JSON from the Subscriptions
  header and restore it on another install. Import is additive by default; matching
  keys are skipped unless you choose to overwrite them in place (which keeps their
  row id, so subscriptions stay attached).
- **Guard rails.** Renaming a template's key re-points every subscription using it
  in the same transaction. Deleting one that is still in use returns a `409` naming
  the affected subscriptions, with an explicit "delete anyway" path.

### Fixed

- **Header injection and non-ASCII in operator-supplied headers.** Values are now
  validated on save. A `CR`/`LF` inside a header value is forwarded verbatim by
  httpx — a smuggled extra header — and a non-ASCII value raises at send time and
  would have surfaced hours later as an opaque `last_error` on the subscription.
  Both are rejected with a clear message instead, in the UI and at the API.
- **Esc no longer closes a whole modal stack.** `useEscapeKey` listens on
  `document`, so two open dialogs both closed on one keypress, discarding the
  half-filled form underneath. `ModalShell` gained `closeOnEscape` for nested
  dialogs.

### Notes

- Migration `018` seeds the presets with the exact User-Agent strings the hardcoded
  map used, keyed by the same slugs already stored in `subscription.ua` — existing
  subscriptions send a byte-identical header set after the upgrade. A regression
  test pins this by replaying the v1.4.6 logic and diffing the result.
- `subscription.ua` stays a plain string, not a foreign key: an unknown key falls
  back to the built-in User-Agent map rather than breaking a refresh, so a deleted
  template degrades instead of failing.

## v1.4.6 — 2026-07-03

Two fixes from field-testing multi-hop chains: removing a node's chain (or its
Server link) now actually saves, and a failed speed test now tells you *why*
instead of a blank "couldn't start".

### Fixed

- **Removing a chain / Server link now persists.** Clearing a node's *"Chain via"*
  relay (or its optional Server link) never stuck — you could add a chain but never
  remove it. The form sent the cleared field as `undefined`, which `JSON.stringify`
  drops, so it never reached the `PATCH` body and the backend's
  `model_dump(exclude_unset=True)` kept the old value. The form now sends an explicit
  `null`, which the backend nulls out correctly. Affects `chain_node_id` and `server_id`.
- **Speed test surfaces the real xray error.** A node test that couldn't start its
  throwaway xray always showed a generic *"Failed to start temp xray"*, hiding the
  cause. `_start_temp_xray` now propagates xray's own error into the result, so the UI
  shows the actionable reason — e.g. `xray: invalid "shortId"` or `xray: empty publicKey`.

## v1.4.5 — 2026-06-18

Node-circle rotation that no longer drops connections, a fix so switching the
active node (WireGuard chains especially) actually takes effect, and node-import
quality-of-life (drag & drop, `.conf` files, name-from-filename).

### Fixed

- **Switching the active node now applies immediately.** `POST /api/system/active-node`
  only wrote the DB row — it never regenerated the xray config or reloaded xray,
  so activating a node (a WireGuard chain especially) left traffic exiting the
  *previous* node while the UI showed the new one. It now regenerates + hot-reloads.
- **Balancer override silently failed.** `xray api bo` was called with the balancer
  tag positionally instead of via `-b <tag>` ("balancer tag not specified"), so
  every runtime balancer override was a no-op.

### Added

- **Seamless NodeCircle rotation.** An enabled circle now routes proxy traffic at a
  per-circle xray balancer over all preloaded members; rotation hot-swaps the
  selected node via the gRPC `balancerOverride` API — no xray restart, so live
  connections finish on their current node and only new ones move. Manual
  active-node switches into a circle pin the balancer the same way.
- **Node import UX.** The upload box now accepts **drag & drop**, the file picker
  allows WireGuard `.conf` (and `.ini`), and a **"name from filename"** toggle names
  a single-config import after the dropped file.

### Notes

- WireGuard can still only be a chain's **exit** hop — it can't carry transit as a
  relay (verified again live: a mid-chain WG forwards 0 bytes). The circle balancer
  preloads each member together with its stream relay, so WG-circle rotation works.

## v1.4.4 — 2026-06-16

Multi-hop node chaining that actually wires every hop, a Route Explainer that
accepts pasted URLs, and a frontend toolchain refresh (Vite 5→8 / Rolldown) that
drops the vulnerable esbuild dependency. Plus security bumps for react-router and
build-time transitives.

### Added

- **Recursive multi-hop node chaining.** `config_gen` now follows `chain_node_id`
  transitively, wiring proxySettings (→ `sockopt.dialerProxy`) at every hop with
  cycle detection and a depth cap. A 3-node chain (exit → mid → entry) generates
  fully; previously only the first link was wired and deeper relays silently
  dialed direct, collapsing the chain.

### Changed

- **WireGuard can only be a chain's exit hop.** xray can't tunnel traffic THROUGH
  a WireGuard outbound — as a relay it forwards 0 bytes (config is accepted, xray
  starts, traffic dies; verified live: WG-over-VLESS works, VLESS-over-WG and
  WG-over-WG = 0 B). Enforced three ways: the nodes API rejects pointing a chain
  at a WireGuard node (400), config_gen skips a WG-relay link with a warning, and
  the Node form omits WireGuard from the "chain via" dropdown.
- **Frontend build moved to Vite 8 / Rolldown** (`@vitejs/plugin-react` 4→6),
  which removes the bundled esbuild entirely.

### Fixed

- **Route Explainer accepts a full URL.** Pasting `https://host/path` resolved the
  whole string as a domain → confusing NXDOMAIN. It now extracts the bare host
  (strips scheme / userinfo / path / port, leaves bare IPv6 intact).

### Security / dependencies

- Dropping esbuild (via the Vite 8 bump) closes 2 dev-scope esbuild advisories
  (Deno integrity GHSA-gv7w-rqvm-qjhr; Windows dev-server file read
  GHSA-g7r4-m6w7-qqqr) and the Vite ≤6.4.1 path-traversal (GHSA-4w7w-66w2-5vf9).
- `react-router` / `react-router-dom` 7.15.0 → 7.18.0 — CSRF via PUT/PATCH/DELETE
  document requests (GHSA-84g9-w2xq-vcv6).
- Build-time transitives patched via `npm audit fix`: `@babel/core` (arbitrary
  file read), `form-data` (CRLF injection), `js-yaml` (DoS). `npm audit` → 0.

### Notes

- No breaking changes, no schema migration (alembic head stays at `017`).
- The frontend now builds with Rolldown — output is functionally identical;
  verified in a browser (authenticated, 0 console errors).
- Backend suite 762 passing; 25 frontend tests passing; `npm audit` clean.

**Full Changelog:** https://github.com/DaveBugg/PiTun/compare/v1.4.3...v1.4.4

## v1.4.3 — 2026-06-15

Set-aware routing rule **export/import** (pick scopes, resolve conflicts, import
into Global / an existing / a new set), a **DNS-over-HTTPS resolver fix**, and a
clearer **set-deletion** flow. Plus the post-1.4.2 dependency security bumps.

### Added

- **Set-aware export/import (Routing).** Export picks scopes — Global and/or each
  routing set — and downloads them merged into one file or as separate per-scope
  files, in a native PiTun envelope (`format: "pitun-routing"`) that preserves
  every rule field including `mac`/`geosite` and `node:`/`balancer:` actions.
  Import reads that envelope (or a legacy V2Ray JSON array — auto-detected),
  previews what would be added vs. skipped (identical / in-file duplicates /
  unusable), and surfaces **action conflicts** (same match, different action) for
  per-rule resolution before committing into Global, an existing set, or a new
  one. Rules referencing a node/balancer or geo tag absent on this box are
  dropped (and counted) so the result stays valid for xray.
- **`cascade=delete` on set deletion.** `DELETE /api/routing-sets/{id}` can now
  drop a set's rules instead of moving them to Global.

### Changed

- **Deleting a routing set now defaults to deleting its rules.** The delete
  dialog leads with "Delete set + rules"; "Move to Global" is the secondary
  option. Assigned devices always fall back to Global (a physical device row is
  never deleted). Previously a delete silently moved every rule to Global.
- The legacy client-side V2Ray export and the standalone V2Ray import dialog are
  removed from the UI; the `import-v2ray` endpoint stays for API compatibility.

### Fixed

- **DoH resolver uses RFC 8484 wire format.** `_resolve_doh` issued the
  Google/Cloudflare JSON query (`?name=&type=A`, `application/dns-json`), which
  AdGuard's `/dns-query` rejects with HTTP 400 — breaking the Route Explainer's
  resolution and reachability for any AdGuard-over-DoH rule. It now POSTs
  `application/dns-message` and parses the wire response (DNS query builder
  shared with the UDP path).

### Security / dependencies

- `aiohttp` 3.13.5 → 3.14.0 and `asyncssh` 2.22.0 → 2.23.0 — closes 3 Dependabot
  advisories (none reachable in PiTun's usage, but bumped for hygiene).
- `uvicorn` 0.46.0 → 0.48.0, `pydantic-settings` 2.14.0 → 2.14.1,
  `pytest-asyncio` 1.3.0 → 1.4.0 (dev).
- CI: `actions/checkout` 6.0.2 → 6.0.3, `docker/setup-buildx-action` 4.0.0 → 4.1.0.
- 3 CodeQL `routing_sets.py` alerts dismissed as false positives (int-typed log
  args; an intentional bind-and-close port probe).

### Notes

- No breaking changes, no schema migration (alembic head stays at `017`).
- Backend suite 745 passing. Frontend type-checks and builds clean.

**Full Changelog:** https://github.com/DaveBugg/PiTun/compare/v1.4.2...v1.4.3

## v1.4.2 — 2026-06-12

Adds the **Route Explainer** — a two-layer diagnostic that shows exactly where
traffic to any domain or IP goes, which DNS server resolves it, and optionally
whether it actually connects. Also brings first-class **host-DNS controls** with
a shared in-UI explainer, closes an **IPv6 DNS-leak** path, and ships two
crash/correctness fixes.

### Added

- **Route Explainer (Diagnostics).** Enter a domain/IP, port, and protocol to
  see the full path a packet takes: the matched DNS rule + resolver, the matched
  routing rule + outbound, and optional reachability. Two layers mirror how the
  xray config is built — a pure-Python matcher replays the exact rule ordering
  (`config_gen`) for literal matchers, and for `geosite:` / `geoip:` categories
  an opt-in live xray probe reads the chosen outbound from the access log for
  ground truth. Per-device (routing set) context supported via a device MAC.
- **Host resolver controls (DNS page).** A "Host resolver (this box only)" block
  sets additive fallback DNS for the box's own lookups (subscriptions, geo
  files, panels, health checks), applied through `systemd-resolved`
  `FallbackDNS=` / NetworkManager / `resolv.conf` — idempotent and boot-applied.
- **Shared "What is this?" explainer (`HostDnsHelp`)** on both Settings → Host
  network and DNS → Host resolver, clarifying primary gateway+DNS vs. fallback
  resolver, and that neither changes what LAN clients resolve.
- **`queryStrategy: UseIPv4`** for xray DNS, configurable on the DNS page.

### Changed

- DNS settings and rules now **auto-reload xray** on every change (settings,
  create, update, delete, reorder), matching the routing endpoints.
- **Honest DoT labels** — xray has no native DNS-over-TLS, so the UI no longer
  implies `tls://` is encrypted (it's DNS-over-TCP/53, plaintext; DoH is the
  encrypted option).
- `disable_ipv6` relabeled "host only" with a clarifying tooltip.
- A router-provided IPv6 RA nameserver is no longer flagged red in the
  host-network form (it's managed by RA, not the IPv4-only apply path).

### Fixed

- **IPv6 DNS-leak path.** `AAAA` answers could hand a client an IPv6 destination
  that routed around the IPv4-only TPROXY via the client's router IPv6 default
  route — a silent bypass of all routing rules. `UseIPv4` keeps destinations on
  the intercepted IPv4 path.
- **Device scanner crash.** A MAC appearing twice in one ARP sweep queued a
  second `Device` row with the same MAC, so the scan rolled back on a UNIQUE
  constraint every ~60 s and the device never persisted. Freshly-created rows
  are now registered in-batch so a repeat MAC updates instead of re-inserting.
- **Route Explainer probe merge.** When the live xray probe overrode the offline
  best-guess, the action and matched-rule stayed from the `geosite` candidate —
  so the UI could show `action: direct / outbound: node-2`. The action is now
  re-derived from the real outbound and the stale candidate is dropped.

### Notes

- No breaking changes, no schema migration. New settings (`dns_query_strategy`,
  `host_fallback_dns`) populate on first boot.
- The `UseIPv4` default means IPv6 destinations are no longer resolved by the
  box's DNS engine; switch the strategy to `UseIP` on the DNS page if you rely
  on IPv6.
- Backend suite: 727 passing (+6). Frontend type-checks and builds clean.

**Full Changelog:** https://github.com/DaveBugg/PiTun/compare/v1.4.1...v1.4.2
