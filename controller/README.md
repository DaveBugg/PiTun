# PiTun's Group

## Set up a group from the local PiTun panel

1. Save the VPS under **Servers**, then open **PiTun's Group** below **Devices** and enable groups. Under **Relay server**, select the VPS, compare the displayed SSH host-key fingerprint with the hosting console, select **Trust this key**, then inspect the server. PiTun remembers the key on this box for the VPS hostname and SSH port. A changed key blocks the connection. Use a Debian or Ubuntu VPS with root or passwordless sudo and a kernel with WireGuard support.
2. Enter the controller hostname, panel DNS zone and first box ID. Use a public IP or a resolvable controller hostname. Each PiTun box installs a local DNS rule for the entire panel zone after connecting. Clients using PiTun DNS receive the relay IPv4 address for every box in that zone. With another resolver, configure the panel records there. Allow the chosen ports at the hosting provider. Defaults are TCP 9443 for management and WSS, TCP 19443 for browser TLS, and UDP 51820 for WireGuard. Review existing services before enabling UFW. Select **Deploy group**.
3. The VPS installer sets up UFW, fail2ban, Docker Compose, PostgreSQL and the relay. Group state lives in `/opt/pitun-managed-group` and a dedicated PostgreSQL volume. The first box joins as an administrator. A retry from the same installation with the same settings reuses its group identity.
4. Under **Devices**, download a one-time invitation for each additional box. An empty WireGuard address assigns a free address in the selected subnet. Transfer the invitation privately. On the new box enable groups, open **Devices**, select the invitation and confirm the controller. An administrator can promote the box later. A box can join another controller or deploy its own independent group.
5. On each permitted box, download its public **panel CA** over the trusted local panel and import it into the browser trust store. On an administrator box, open **Browser access**, upload the public P-256 CSR from the browser computer, select boxes and issue the certificate. The page shows the OpenSSL commands for creating the CSR and importing the issued certificate with its private key. Use **Open this panel** or enter `https://<box-id>.<panel-zone>:19443` with the selected panel port.

The VPS routes encrypted browser traffic by TLS server name. Each box holds its panel TLS key, accepts the browser certificate, checks the current grant and serves its normal PiTun login. The VPS remains trusted for browser certificate issuance and authorization. Removing a grant closes that browser's active streams on the affected box. Group administration is available from the local panel.

Run the two-box Docker integration test with `FLEET_MANAGED_TEST=1 python -m pytest controller/tests/test_managed_group.py` from the repository root with backend dependencies installed.

For deployments that must resist impersonation by the VPS operator, use a private panel namespace (for example `panels.home.arpa`) in PiTun DNS and obtain each panel CA directly from its box. Importing a private CA adds a trust anchor. With a public panel domain the browser also accepts valid certificates issued by its other trusted authorities.

A box can serve several disjoint panel zones. Equal or nested zones belonging to different controllers are rejected. Reconnect an existing managed membership to enable local DNS after upgrading or refresh the relay addresses after a controller hostname changes IP. Clients using mobile data or an external encrypted DNS resolver need access to the group resolver or their own DNS mapping.

## Manual controller registration (legacy deployment)

The controller issues client certificates to PiTun boxes. Run the module commands below from the repository root.

1. Install the controller dependencies with `python -m pip install -r controller/requirements.txt`.
2. Set `FLEET_DATABASE_URL` to a dedicated PostgreSQL database using the `postgresql+psycopg` driver. The invitation command creates the initial controller tables in an empty database.
3. Configure `FLEET_CONTROLLER_ORIGIN` with the public HTTPS origin. Set `FLEET_CA_CERT` and `FLEET_CA_KEY` to the PEM certificate and matching EC private key of the dedicated device CA. Restrict key access to the controller account. Set `FLEET_POLICY_PUBLIC_KEY` to the base64 encoding of the raw Ed25519 policy public key.
4. Run `python -m uvicorn controller.app.main:app --host 127.0.0.1 --port 8443`. Terminate public HTTPS at the VPS reverse proxy. Forward `POST /agent/enroll` to this loopback HTTP service, limit request bodies to 16 KiB, rate-limit enrollment, and omit request bodies from logs. The box verifies the HTTPS certificate using its standard trust store.
5. On the controller host, run `python -m controller.invite office 10.77.0.2/32 office-invite.json`. Choose a unique device ID and overlay address per box. The file authorizes enrollment for ten minutes. Transfer it privately to the operator.
6. On the box, set `FLEET_ENABLED=true` and the same `FLEET_CONTROLLER_ORIGIN` in the Compose environment and recreate the backend. In **PiTun's Group**, open **Devices**, select the file, verify the controller and device, then select **Trust controller and join**. During the invitation lifetime, a retry with the same keys can recover the issued certificate after a lost response.

The registration record and device private keys live under the box's persistent `data/fleet/` directory. Registration status shows issuance only.

Import the other group's invitation in the local panel, or set `FLEET_ADDITIONAL_ORIGINS` to a comma-separated list of HTTPS origins. Each additional controller uses its own keys and registration under `data/fleet/groups/`. Select the controller in PiTun's Group to manage its members and browser grants. An administrator can promote a second box or hand over administration. The controller checks the role on every management request. The last active administrator must appoint a successor first.

The managed wizard above deploys the complete stack. The following sections describe the separate services and host configuration used by earlier manual deployments.

## Browser certificates and panel permissions

1. On the trusted VPS console, run `python -m controller.browser_admin DEVICE_ID` to authorize an existing registered box. For a fresh management box, issue its invitation with `python -m controller.invite admin-box 10.77.0.10/32 admin-invite.json --role admin` and complete the ordinary join flow. Both commands initialize the browser certificate table. Other invitations default to user.
2. Run `python -m uvicorn controller.app.browser_access:app --uds /run/pitun-group/access.sock` with the same database and CA settings as the enrollment service. Restrict the socket directory to the controller account and the nginx worker group. The private service trusts the certificate header inserted by this TLS terminator. Keep this listener unreachable from the network and untrusted local processes.
3. Configure the controller HTTPS server with [browser-management.conf](nginx/browser-management.conf). The management box uses its enrolled certificate for each request. The controller checks its current role and revocation state.
4. On the operator's laptop, generate a password-protected key and P-256 CSR using the OpenSSL command in **PiTun's Group → Browser certificates**. On the management box, enter a label, select the CSR and the permitted boxes, then issue the certificate. Download the CRT, combine it with the original key on the laptop using the displayed PKCS#12 command, and import the P12 into the browser's personal certificates.
5. Use **Save access** to replace the selected boxes. Removing a box closes that browser's active connections to its panel. **Revoke certificate** closes connections to every box for that certificate. Both changes apply to subsequent HTTP requests and WebSocket upgrades.
6. Point a dedicated DNS name for each box at the VPS and configure a matching HTTPS certificate. Include [browser-http.conf](nginx/browser-http.conf) once inside nginx's `http` block. In each panel HTTPS server include a copy of [browser-panel.conf.example](nginx/browser-panel.conf.example) with `office` replaced by the enrolled ID. The operator opens that hostname in a browser with the personal certificate and signs in to the box's ordinary PiTun panel.

Existing PiTun live streams carry a local login token in the URL query. Configure panel access logs on the VPS to record the HTTP method and normalized URI path (`$request_method $uri`) and omit query strings and referers. The local PiTun nginx uses that format.

## WireGuard primary and WSS backup

Install WireGuard tools, nftables and wg-quick on both Linux hosts. Allow the chosen WireGuard UDP port and HTTPS on the VPS. The box initiates both connections. Choose a dedicated private overlay subnet that does not overlap either host's LAN, Docker networks or other VPNs.

1. On the VPS, create the hub private key once in a root-only directory with `(umask 077; wg genkey > hub.key)`. Keep this key across enrollments. After registering a box, render the hub configuration and its public box profile. For example, from the controller checkout run

   ```sh
   python -m controller.wireguard --private-key-file /etc/pitun-group/hub.key \
     --endpoint fleet.example.test:51820 --hub 10.77.0.1/32 \
     --config /etc/wireguard/wg-fleet.conf --device office --profile office.json
   ```

   The hub config contains the active registered peers and their individual /32 routes. Regenerate and reapply after enrollment or box revocation. Omit both --device and --profile to update only the hub, including when its last peer is revoked. Keep private configs root-readable only.
2. Transfer the public profile to the intended box over a trusted channel. From its Compose directory, render the config using its persistent identity and install it on the **host**.

   ```sh
   docker compose cp office.json backend:/tmp/office.json
   docker compose exec -T backend python -m app.fleet_agent.wireguard /tmp/office.json /tmp/wg-fleet.conf
   docker compose cp backend:/tmp/wg-fleet.conf ./wg-fleet.conf
   sudo install -m 600 ./wg-fleet.conf /etc/wireguard/wg-fleet.conf
   rm ./wg-fleet.conf
   docker compose exec -T backend rm /tmp/wg-fleet.conf
   ```

3. On both hosts run `sudo systemctl enable --now wg-quick@wg-fleet` for first setup. When replacing an already active config, restart that unit to apply peer routes and firewall rules. Each box sends a WireGuard keepalive every 25 seconds. The box accepts overlay panel traffic from the hub at its assigned address on TCP 80. The hub binds panel sockets to `wg-fleet`.
4. Run the private access service with **one worker** in the hub's network namespace. Set up `/run/pitun-group` as a setgid directory owned by the controller and nginx worker group (mode 2750). This lets nginx traverse the directory and connect to grant-specific sockets. Keep the nginx management and panel snippets on that same VPS.

The box checks WG reachability through its authenticated HTTPS management endpoint every five seconds. Two consecutive failures start the outbound WSS backup on the management hostname. An enrolled box without an overlay address can use WSS until it receives a WG assignment. Each assigned WSS connection reaches only the box's loopback panel on port 80. Three consecutive healthy probes restore WG and close the backup. Browser requests keep the same HTTPS origin. A client can reopen an interrupted WebSocket at the same URL. Reload the view if the panel client has no automatic reconnect. The transport leaves interrupted HTTP operations for the caller to handle. The controller also checks permissions on live streams every half second for changes outside its management API.
