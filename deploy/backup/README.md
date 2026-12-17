# Nightly off-site database backup

Every night at about 2:30 AM, esoflix makes a consistent copy of the live
database (SQLite's backup API, the same as the Backup page), checks it with
`PRAGMA integrity_check`, gzips it, and uploads it to Google Drive.

**What's kept**, both on esoflix (`/var/backups/esofleet/`) and on Drive
(folder **EsoFleet backups**):

- `daily/`: the last 30 nightly copies
- `monthly/`: the first copy of each month, for the last 12 months

Old copies are pruned by count, never by age, so if backups fail for a
while the last good copies stay. Copies deleted from Drive go to Drive's
trash first. The whole set is a few tens of MB at today's database size.

The copies hold every user's password hash. Keep the Drive folder private.

rclone is given Drive's `drive.file` access: it can see and change only the
files it creates itself, not anything else in your Drive.

## Setup (once, over SSH on esoflix)

1. Deploy the code: `sudo /usr/local/bin/esofleet-update`
2. Install: `sudo bash /opt/esofleet/deploy/backup/install.sh`
   (installs rclone from apt if needed, the script, and the nightly timer)
3. Connect Google Drive. rclone's sign-in page has to open on a computer
   with a browser, so connect over SSH with a port forward:

   ```
   ssh -L 53682:127.0.0.1:53682 eso@esoflix
   sudo -u esofleet rclone config create esofleet-gdrive drive scope=drive.file \
       --config /var/lib/esofleet-backup/rclone.conf
   ```

   rclone prints a link starting `http://127.0.0.1:53682/auth`. Open it in
   the browser on the computer you SSH'd from, sign in to Google and allow
   access. The terminal finishes on its own.
4. Test it now instead of waiting for tonight:

   ```
   sudo systemctl start esofleet-backup
   journalctl -u esofleet-backup -n 20 --no-pager
   ```

   An "EsoFleet backups" folder should appear in Google Drive.

## Checking on it

- `cat /var/backups/esofleet/last-offsite-success`: when the last upload
  worked
- `systemctl list-timers esofleet-backup.timer`: next run
- `journalctl -u esofleet-backup --since -3d`: recent runs

## Restoring

1. Download the copy you want from Drive (or take it from
   `/var/backups/esofleet/`) and unzip it: `gunzip esofleet-production-....sqlite.gz`
2. Stop the app, keep the current database aside, put the copy in place
   (`systemctl list-units '*esofleet*'` shows the service name):

   ```
   sudo systemctl stop <the EsoFleet service>
   sudo mv /opt/esofleet/instance/fleet.sqlite /opt/esofleet/instance/fleet.sqlite.replaced-$(date +%Y%m%d)
   sudo install -m 640 -o esofleet -g esofleet esofleet-production-....sqlite /opt/esofleet/instance/fleet.sqlite
   sudo systemctl start <the EsoFleet service>
   ```

## Changing or removing it

- Keep more or fewer copies: `sudo systemctl edit esofleet-backup` and add
  `[Service]` / `Environment=KEEP_DAILY=60` (or `KEEP_MONTHLY=24`).
- Remove it (leaves existing copies in place):

  ```
  sudo systemctl disable --now esofleet-backup.timer
  sudo rm /etc/systemd/system/esofleet-backup.{service,timer} /usr/local/bin/esofleet-backup
  sudo systemctl daemon-reload
  ```

  To also disconnect Drive, remove `/var/lib/esofleet-backup/` and revoke
  rclone under Google Account → Security → Third-party connections.
