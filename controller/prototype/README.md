# Single-box TLS passthrough preview

The browser opens `https://preview-panel.home.arpa:19443/`. Map that name to the preview relay's LAN address on the client. The relay has one fixed destination and passes the browser's TLS stream through WireGuard or the agent's outbound mTLS WebSocket. Box-side nginx authenticates the browser certificate, decrypts the request and forwards it to the existing PiTun nginx on the local application network. The ordinary PiTun login still applies. Group administration endpoints remain accessible through the original local panel.

The Compose project models two nodes on one Linux host. The relay has its own network namespace and key mount. A root administrator of the physical box can access both nodes. Testing protection against a different host administrator requires physically separating the relay from the box. This preview authorizes one browser using a dedicated client CA. Fleet policy distribution, revocation of active browser sessions and automatic certificate renewal belong to the production integration.

## Deployment layout

Use the Compose project next to a running PiTun installation with the `pitun_default` network. Set `PREVIEW_LAN_IP` in the project environment. The only published port is the panel relay's TCP 19443 on that address. The two WG addresses live entirely in the preview network namespaces. The box's TLS listener binds the overlay address and loopback on port 8443.

Place the following in the deployment directory.

| Path | Contents |
|---|---|
| `src/` | Preserve repository paths for `controller/prototype/{start.sh,service.py,panel.conf}`, `controller/app/transport.py`, `backend/app/fleet_agent/transport.py` and `backend/app/fleet_common/{streams.py,wireguard.py}`. |
| `bin/wg` | Linux WireGuard tool for the box architecture, executable by the backend image. |
| `panel/` | Panel server key generated on the box, matching `panel.crt` with the panel DNS SAN, and `browser-ca.crt`. The server key is named `panel.key`. |
| `box-agent/` | `agent.key`, transport client certificate `agent.crt`, `transport-ca.crt`, the box's `wg.key` and hub WG public key in `peer.pub`. |
| `relay/` | `relay.key`, transport server certificate `relay.crt` with DNS SAN `relay`, `transport-ca.crt`, the hub's `wg.key` and box WG public key in `peer.pub`. |

Use independent authorities for the panel server, browser client and transport. Sign public CSRs on the operator workstation. Keep CA private keys off the nodes. The panel CA used by the browser should be limited to the preview name. The browser's personal PKCS#12 bundle and its password stay on the operator workstation. Restrict key directories to their owner. Start the project with `docker compose up -d --pull never`. To stop the preview, run `docker compose down` in this project's directory.

For a fresh preview, generate distinct P-256 keys and CSRs on the corresponding node, then transfer just the CSRs through a trusted channel to the operator. Run `python -m controller.prototype.issue_preview REQUESTS NEW_OUTPUT` under an operator-only directory on that workstation. On Windows, restrict the parent directory's ACL first. Install the matching certificates from `NEW_OUTPUT/public` in the mounts above. The browser test consumes `NEW_OUTPUT/operator` locally. Certificates expire after fourteen days. Reissuing rotates the preview trust roots and requires updating both endpoints and the browser profile.

## Live Chromium test

Build the test image from `browser-test/`. Mount a **test-only** operator directory with `panel-ca.crt`, `browser.p12` and `password.txt`. The image creates a fresh browser profile each run. Its client certificate selection policy applies to this panel origin. Chromium verifies the server certificate before rendering the PiTun password form. The test only loads the form.

```sh
docker build -t pitun-preview-browser:local browser-test/
docker run --rm -v "$OPERATOR_DIR:/operator:ro" pitun-preview-browser:local panel "$RELAY_ADDRESS"
docker run --rm -v "$OPERATOR_DIR:/operator:ro" pitun-preview-browser:local no-client "$RELAY_ADDRESS"
```

For failover, bring down only `wg-fleet` in the **preview relay container**. Repeat the `panel` test while the authenticated agent health probe reports `{"wg":false}`. Restore the interface and its box /32 route in a cleanup handler. After three healthy probes, repeat the test with the WSS agent paused; box nginx runs separately in the persistent box network namespace.

For substitution, start a temporary TLS fixture on the relay host with `docker compose -f compose.yml -f substitution-test.yml up -d substitute`. It presents a same-name server certificate signed by an untrusted key. Run `substitute "$RELAY_ADDRESS"` instead of `panel "$RELAY_ADDRESS"`. Chromium navigates to the identical panel URL; a test-only resolver rule directs that connection to the fixture on port 19444. The assertion requires the browser's exact `net::ERR_CERT_AUTHORITY_INVALID` result. A timeout, refused connection or ordinary HTTP error fails the test. Remove the fixture afterwards with `docker compose -f compose.yml -f substitution-test.yml rm -sf substitute`. Use `--port N` to point any case at an SSH-forwarded test port.
