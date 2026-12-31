# Phase 12 • VirtualBox pilot on jampa-msg-srv01

[One deployment script](phase12/deploy.sh) · [Installer and checks](ops/phase12.sh) · [Infrastructure guide](PHASE11.md) · [Dashboard](evidence/phase11/infrastructure.png)

[Verified Ubuntu runner](https://github.com/austinsdoe/Jampa-Messaging/actions/runs/53011692082) · [Selected output and scope](evidence/phase12/runner.txt)

Use a fresh dedicated Ubuntu Server guest on an x86-64 Windows host. This is an isolated simulation. Keep all operator credentials, real phone lists and customer funds out of this VM. Package retrieval and image builds require Internet access. Number delivery and finance tests use synthetic fixtures.

## Create the VM

1. Download [VirtualBox](https://www.virtualbox.org/wiki/Downloads) and an [Ubuntu Server 24.04 LTS AMD64 live-server ISO](https://releases.ubuntu.com/24.04/). Check the ISO against Ubuntu's published SHA256SUMS.
2. In VirtualBox select New. Name the machine **jampa-msg-srv01**, attach the ISO, select Linux and Ubuntu 64-bit, and turn off unattended installation. Allocate 8192 MB of RAM and 4 virtual CPUs. Leave adequate CPU and memory for Windows.
3. Create a 100 GB dynamically allocated VDI on the virtual SATA controller. Do not attach disks from other VMs.
4. Before starting, open Settings → Network → Adapter 1. Select NAT and Cable Connected. In Port Forwarding, add TCP rule **JampaSSH**, host IP 127.0.0.1, host port 2222, guest IP blank, guest port 22. Leave all other adapters disabled. Do not publish port 8443 in VirtualBox. If another VM uses 2222, choose a free host port and use that same port in PuTTY.
5. Start the VM. Select Ubuntu Server, a keyboard layout, DHCP and the default package mirror. Use the entire new virtual disk. When using guided LVM, check the root volume size and expand it within the new volume group if desired.
6. Enter **jampa-msg-srv01** for the server name, **austin** for your username and a unique password. Install OpenSSH Server, choose an SSH key or allow password access for the initial lab connection, and skip optional snaps. Reboot and eject the ISO if prompted.
7. Confirm the console shows the expected hostname. Verify the SSH key fingerprint at the console with `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. Check `timedatectl status` for synchronized time before testing one-time codes. Take a powered-off snapshot named **Clean Ubuntu** before deployment.

## Connect from Windows

In PuTTY use SSH to 127.0.0.1 on port 2222. Under Connection → SSH → Tunnels, choose Local, source port 8443, destination 127.0.0.1:8443. Leave remote access to the local port unchecked. Click Add, return to Session, save as Jampa Messaging and open. Compare the SSH host key with the guest console before accepting it. Sign in as austin.

If Windows already uses 8443, change only the PuTTY source port to 9443 and use that port in the browser URL. Leave the tunnel destination unchanged. The SSH session must stay connected for browser access.

## Deploy and verify

Run [deploy.sh](phase12/deploy.sh) as root on this VM. The launcher checks the hostname and OS, fetches the pinned public Git revision, verifies tracked checksums and installs the pilot. The source is pinned to the release tested in CI. No GitHub access token is required. An installation of a different release stops the script to prevent an unintended downgrade.

The systemd job runs independently of the terminal. Reconnect after a dropped SSH session and use `sudo tail -n 50 -f /var/log/jampa-phase12.log`. Ctrl+C stops only the log display. Inspect `sudo journalctl -u jampa-phase12` for service failures. Never paste passwords, authenticator codes, backup keys or recovery codes into tickets.

The installer checks the published ports, TLS, login page, simulator heartbeat, Jasmin receipts, developer API, finance, campaign handling, security, volume and isolated database restoration. Test containers have no external network interface and do not mount the pilot database. The full volume run verifies 10,000 contacts, 9,000 exclusions, 1,000 simulated deliveries and invoices. The real gateway exercises only approved synthetic fixtures. The portal simulator maintains its own ledger.

Wait for **PHASE12 PASS** and **DEPLOYMENT VERIFIED**. The latter means the 72-hour observer started or was already active. It does not certify that the full window has elapsed.

## First login and acceptance

Open [the private portal](https://127.0.0.1:8443/login). Verify the displayed TLS SHA-256 fingerprint against the one printed by the installer over SSH. Use a dedicated test browser profile. Do not accept unexpected certificate changes.

- Run `sudo jampa-pilot login owner` privately and sign in as **owner**. Use the temporary password and current authenticator code. Codes rotate every 30 seconds. Re-run the command for a fresh code.
- In a separate browser profile use `sudo jampa-pilot login admin` and sign in as **admin**. Inspect Infrastructure. Confirm all nine indicators are healthy, including Receipts, Backup and Storage.
- For independent review use `sudo jampa-pilot login approver`. Follow the [campaign walkthrough](PHASE9.md) using synthetic contacts. Verify the message record and invoice in the owner account. The seeded portal routes and grants start with a one-day validity window. Test while they are valid.
- Run `sudo jampa-pilot status`. Use `sudo journalctl -fu jampa-soak` for ongoing monitoring. Keep the VM and Windows host running without sleep for the uninterrupted observation. After the run, verify the final PASS line in `sudo journalctl -u jampa-soak -n 30`. A shutdown or prolonged pause breaks the window.
- The installer creates encrypted backups and a local recovery identity. Secure a separate off-host copy of the identity and the encrypted archives before relying on recovery. See [Phase 11](PHASE11.md) for locations, rotation and restore steps. The VM snapshot alone is insufficient.

A hosted runner can verify the software and Docker configuration. Acceptance on the owner's VirtualBox machine, sustained observation and live carrier certification are separate activities.
