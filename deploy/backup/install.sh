#!/usr/bin/env bash
# Installs the nightly EsoFleet backup on the server. Run with sudo from
# the deployed checkout:  sudo bash /opt/esofleet/deploy/backup/install.sh
# Safe to re-run (e.g. after the script changes). See README.md here.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"

if ! command -v rclone >/dev/null; then
    echo "Installing rclone..."
    apt-get install -y rclone
fi

install -m 755 "$here/esofleet-backup" /usr/local/bin/esofleet-backup
install -m 644 "$here/esofleet-backup.service" /etc/systemd/system/esofleet-backup.service
install -m 644 "$here/esofleet-backup.timer" /etc/systemd/system/esofleet-backup.timer
install -d -m 700 -o esofleet -g esofleet /var/backups/esofleet /var/lib/esofleet-backup

systemctl daemon-reload
systemctl enable --now esofleet-backup.timer

echo
echo "Installed. Next run: $(systemctl show esofleet-backup.timer -p NextElapseUSecRealtime --value)"
if [ ! -s /var/lib/esofleet-backup/rclone.conf ]; then
    echo "Google Drive isn't connected yet: do step 3 in deploy/backup/README.md."
fi
