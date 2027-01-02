# Your ResumeTailor home server

This guide sets up a small PC that runs ResumeTailor all day. The server finds
postings, tailors resumes and reads job mail. Your laptop still fills in the
forms, because you check each one before you send it.

The PC runs Windows. Windows runs Ubuntu in a virtual machine (VM). Ubuntu runs
ResumeTailor in a container. Each person who uses it has an account. Start with
your private address. Part 13 adds a second address for friends, if you want one.

Words in capital letters, like `YOUR-NAME`, are placeholders. Type your own value.
The address `machine.network.ts.net` is a placeholder too.

Do not forward ports on your router. Nothing in this guide needs it.

## 1. Check the PC

Do this while you can still return the PC.

1. Open **Settings > System > About**. You should see Windows 11 Pro, Intel Core 3
   100U and 16 GB of RAM.
2. Open **Settings > System > Storage**. Compare the disk size with your order.
3. Open **Task Manager > Performance > CPU**. You should see **Virtualization:
   Enabled**. If it is disabled, turn on Intel virtualization in the BIOS.
4. Connect to your Wi-Fi. Select **Connect automatically**.
5. Run Windows Update. Restart until it finds nothing more to install.
6. Save your work. Press **Win + R**, type `mdsched.exe` and press Enter.
   Select **Restart now**. The memory test starts. It can take an hour.
7. After the test, open **Event Viewer > Windows Logs > System**. Find the newest
   `MemoryDiagnostics-Results` entry. It should say that there were no errors. If
   it found errors, return the PC.

## 2. Keep Windows running

1. Plug in the PC. Right-click **Start** and open **Terminal (Admin)**.
2. Turn off sleep and hibernation. The screen can still turn off.
   ([Power settings](https://learn.microsoft.com/en-us/windows-hardware/design/device-experiences/powercfg-command-line-options))

   ```powershell
   powercfg /change standby-timeout-ac 0
   powercfg /change hibernate-timeout-ac 0
   ```

   The commands print nothing. That is normal.
3. Restart the PC and open the BIOS. Find **Restore on AC Power Loss** or a similar
   name. Set it to **Power On**. If you cannot find it, ask the seller.
4. Test it. Shut down Windows. Unplug the PC, wait ten seconds and plug it in.
   It should start without the power button.
5. Open **Settings > Windows Update > Advanced options > Active hours**. Choose
   **Manually**. Select the hours when you use the app. Windows restarts outside
   these hours.
   ([Active hours](https://support.microsoft.com/en-gb/windows/deployment/updates-lifecycle/keep-your-pc-up-to-date-with-active-hours))

## 3. Make the Ubuntu machine

1. In **Terminal (Admin)**, turn on Hyper-V. Restart when it asks.
   ([Microsoft guide](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/install-hyper-v))

   ```powershell
   Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V -All
   ```

   After the restart, **Hyper-V Manager** is in the Start menu.
2. Download the [Ubuntu Server 26.04 LTS](https://ubuntu.com/download/server) ISO
   file for Intel and AMD PCs.
3. In Hyper-V Manager, select your PC. Then select **Action > New > Virtual
   Machine**. Use these values.
   ([Microsoft guide](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/get-started/create-a-virtual-machine-in-hyper-v))

   | Question | Answer |
   |---|---|
   | Name | `ResumeServer` |
   | Generation | Generation 2 |
   | Startup memory | 8192 MB. Clear **Use Dynamic Memory**. |
   | Connection | Default Switch |
   | Virtual hard disk | New, 100 GB |
   | Installation | The Ubuntu ISO file |

4. Right-click the VM and open **Settings > Security**. Change the Secure Boot
   template to **Microsoft UEFI Certificate Authority**.
5. Open **Processor** in the same window. Set four virtual processors. Select **OK**.
6. In **Terminal (Admin)**, make the VM start and stop with Windows.
   ([Set-VM](https://learn.microsoft.com/en-us/powershell/module/hyper-v/set-vm))

   ```powershell
   Set-VM -Name ResumeServer -AutomaticStartAction Start -AutomaticStartDelay 30 -AutomaticStopAction ShutDown
   Get-VM ResumeServer | Format-List AutomaticStartAction,AutomaticStopAction
   ```

   You should see `Start` and `ShutDown`.
7. Right-click the VM and select **Connect**, then **Start**. The
   [Ubuntu installer](https://ubuntu.com/server/docs/tutorial/basic-installation/)
   opens. Accept the suggested answers, with two exceptions. Create your own user
   name and password. Select **Install OpenSSH server**.
8. Select **Reboot Now** at the end. Sign in. You should see a line that ends with
   `$`. This line is the prompt. You type commands there.
9. Show the address of the VM.

   ```bash
   hostname -I
   ```

   You should see an address like `172.20.1.2`. It can change when Windows restarts.
10. On the PC, open **Terminal**. Connect to the VM. You can paste commands here.

    ```powershell
    ssh YOUR-NAME@172.20.1.2
    ```

    Answer `yes` the first time. Type your Ubuntu password. You do not see it while
    you type. Then you should see the Ubuntu prompt.
11. Install the Ubuntu updates. Answer `y` when it asks.

    ```bash
    sudo apt update && sudo apt upgrade
    ```

12. Look at the disk size.

    ```bash
    df -h /
    ```

    If **Size** is near 50G, the installer used only half of the disk. This command
    adds the rest:

    ```bash
    sudo lvextend -r -l +100%FREE /dev/ubuntu-vg/ubuntu-lv
    ```

13. Set your time zone. The nightly backup and everyone's nightly run use it. `timedatectl list-timezones`
    shows all names.

    ```bash
    sudo timedatectl set-timezone YOUR-REGION/YOUR-CITY
    ```

To stop the VM by hand, type `sudo poweroff` in Ubuntu. Do not use **Turn Off** in
Hyper-V. It can damage files, like a power cut.

## 4. Install Docker and the firewall

Type these commands in Ubuntu.

1. Add Docker's package source.
   ([Docker guide](https://docs.docker.com/engine/install/ubuntu/))

   ```bash
   sudo apt install ca-certificates curl git nftables restic python3
   sudo install -m 0755 -d /etc/apt/keyrings
   sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
   sudo chmod a+r /etc/apt/keyrings/docker.asc
   sudo tee /etc/apt/sources.list.d/docker.sources <<EOF
   Types: deb
   URIs: https://download.docker.com/linux/ubuntu
   Suites: $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")
   Components: stable
   Architectures: $(dpkg --print-architecture)
   Signed-By: /etc/apt/keyrings/docker.asc
   EOF
   sudo apt update
   ```

   You should see `download.docker.com` in the output and no errors.
2. Install Docker.

   ```bash
   sudo apt install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
   sudo docker version
   ```

   You should see a **Client** part and a **Server** part.
3. Download ResumeTailor. Replace `REPOSITORY-URL` with the address of the project.

   ```bash
   sudo git clone REPOSITORY-URL /opt/resumetailor
   cd /opt/resumetailor
   ls deploy
   ```

   You should see `setup.sh`, `compose.yaml` and `firewall.nft`. Always use this
   folder. The nightly backup and the firewall need it. Type
   `cd /opt/resumetailor` each time you connect to Ubuntu.
4. Install the firewall.

   ```bash
   sudo install -D -m 644 deploy/firewall.conf /etc/systemd/system/docker.service.d/resumetailor.conf
   sudo systemctl daemon-reload
   sudo systemctl enable docker
   sudo systemctl restart docker
   sudo nft list table inet resumetailor
   sudo nft list table bridge resumetailor
   ```

   You should see `chain host`, `chain transit` and `chain peers`.

**What the firewall does.** ResumeTailor opens web pages from the internet. The
firewall stops it from reaching anything private: the VM, your home network and your
Tailscale devices. The same rules protect you from the optional tunnel. Both containers
can reach public IPv4 addresses. Between the containers only the public listener
(TCP 8081) accepts new connections. Only Ubuntu can reach the private listener
through `127.0.0.1:18081`. Docker loads the rules
each time it starts, also after a restart of the PC. If the rules do not load, Docker
does not start. The rules are in `firewall.nft`. They use
[nftables](https://netfilter.org/projects/nftables/manpage.html).

## 5. Connect Ubuntu and the laptop with Tailscale

Tailscale is a private network for your own devices.

1. Install [Tailscale in Ubuntu](https://tailscale.com/docs/install/linux).

   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```

   You should see a link. Open it in a browser and sign in.
2. Install [Tailscale on the laptop](https://tailscale.com/download). Sign in with the
   same account.
3. In Ubuntu, list your devices.

   ```bash
   tailscale status
   ```

   You should see the laptop and the server.
4. Open the [Machines page](https://login.tailscale.com/admin/machines) in a browser.
   Open the menu of the server. Select **Disable key expiry**. Without this, the
   server disconnects after some months.
   ([Key expiry](https://tailscale.com/docs/features/access-control/key-expiry))
5. Give the app a private `https` address.
   ([Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve))

   ```bash
   sudo tailscale serve --bg http://127.0.0.1:18081
   ```

   If it shows a link, open it and turn on HTTPS. Then run the command again. You
   should see an address that ends in `.ts.net`. Write it down. Do not use
   `tailscale funnel`. Funnel makes the app public.

## 6. Start the app

1. Run the setup. Use your own address, without `https://` and without a slash.

   ```bash
   sudo bash deploy/setup.sh machine.network.ts.net
   ```

   The first time takes several minutes. At the end you should see `The app is
   running`. Nobody has an account yet.
2. Make your own account. You can use any name.

   ```bash
   sudo bash deploy/accounts.sh add "YOUR NAME" --admin
   ```

   You should see `Added` and your name.

You can run the setup again at any time. It never changes your key, your accounts or
your files.

## 7. Copy your own data to the server

Skip this part if you want to start with an empty account. The server must have the same
version as the laptop app, or a newer one.

1. On the laptop, close ResumeTailor completely.
2. On the laptop, open **Terminal**. Pack your files and send them. Saved passwords
   and sign-in files stay on the laptop. So do old copies of your application details:
   early versions of the app kept the Workday password in them.

   ```powershell
   tar -czf "$HOME\rt-copy.tgz" --exclude secrets.enc --exclude .secret_key --exclude .session_token --exclude .server_url --exclude .server.lock --exclude server_link.json --exclude extensions.json --exclude tailor_queue --exclude "applicant_profile.*.json" -C "$env:LOCALAPPDATA\ResumeTailorData" data templates output
   scp "$HOME\rt-copy.tgz" YOUR-NAME@machine.network.ts.net:
   ```

   You should see `rt-copy.tgz` and `100%`.
3. In Ubuntu, put the files into your account. They replace what the account holds now.

   ```bash
   cd /opt/resumetailor
   sudo bash deploy/import.sh "YOUR NAME" ~/rt-copy.tgz
   ```

   The script stops the app. It repairs the file paths, because your applications
   remember Windows paths like `C:\Users`. It measures your template again, because the
   server makes PDFs with LibreOffice and the laptop uses Word. This takes a few
   minutes. At the end you should see `Done`.
4. Delete the packed copies. They hold your personal data. Type this in Ubuntu:

   ```bash
   rm ~/rt-copy.tgz
   ```

   Type this on the laptop:

   ```powershell
   Remove-Item "$HOME\rt-copy.tgz"
   ```

5. The script keeps what the account held before. After a week without problems, delete
   it in Ubuntu.

   ```bash
   sudo rm -r /srv/resumetailor/before-import
   ```

## 8. Sign in and connect the laptop

1. Make a sign-in link.

   ```bash
   sudo bash deploy/accounts.sh link "YOUR NAME"
   ```

   You should see an address. It works once, for one hour. Open it in a browser on the
   laptop. You should see ResumeTailor on the server. The browser stays signed in for
   30 days. Then make a new link.
2. On the server page, open **Settings**. Choose an AI model and save your own key for it.
3. Enter the password of your job mail again too. Passwords did not come with your
   files.
4. Tailor one resume on the server page. Open the PDF and check it.
5. Make the connection code for the laptop app.

   ```bash
   sudo bash deploy/accounts.sh code "YOUR NAME"
   ```

   You should see one long line that starts with `rtlink1.` It opens your account, like
   a password. Do not put it in a chat or a screenshot. You do not need to save it. A
   new code replaces the old one.
6. In the laptop app, open **Settings > Where it runs**. Paste the code and connect. If
   it asks which resume to keep, choose one; the other is saved as its own profile. You
   should see **Server** beside "Where it runs".
7. Restart the PC. Do not sign in to Windows. Wait five minutes. The laptop should
   connect again.

### Accounts

Each person has their own account. Members cannot see one another's work. An admin
can see people's resumes and applications. Open the admin page on the private
address and check the limits before adding people. These commands also work:

| Command | What it does |
|---|---|
| `sudo bash deploy/accounts.sh list` | Shows everyone |
| `sudo bash deploy/accounts.sh pause "NAME"` | Stops sign-ins and new work |
| `sudo bash deploy/accounts.sh resume "NAME"` | Allows them again |
| `sudo bash deploy/accounts.sh sign-out "NAME"` | Ends every sign-in, the laptop's too |

Wait until you have tested a restore before inviting people.

## 9. Back up every night

The backup program is [restic](https://restic.readthedocs.io/en/stable/030_preparing_a_new_repo.html).
It encrypts everything, stores the same data only once, deletes old backups by rule
and can check its own files. `age` can only encrypt. That is why this guide uses restic.

Use a second disk. A backup on the same disk does not help when the disk breaks. These
steps use a USB disk. Keep it plugged in. The VM may not start without it.

1. Plug in the USB disk. In Hyper-V Manager, open the VM's **Settings > SCSI
   Controller**. Add a **Hard Drive**. Select **New**. Create a 200 GB, dynamically
   expanding disk file on the USB disk.
2. In Ubuntu, list the disks.

   ```bash
   lsblk
   ```

   You should see a new, empty disk of 200G, for example `sdb`.
3. Format the new disk. **This erases the disk you name.** Check the name twice.

   ```bash
   sudo mkfs.ext4 -L rt-backup /dev/sdb
   ```

4. Connect the disk now and at every start.

   ```bash
   sudo mkdir -p /mnt/rt-backup
   echo 'LABEL=rt-backup /mnt/rt-backup ext4 defaults,nofail 0 2' | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload
   sudo mount -a
   findmnt /mnt/rt-backup
   ```

   You should see `/dev/sdb`. A network share works too. Mount it at the same folder.
5. Make a long random password in your password manager. **Keep a copy that is not on
   this PC**, for example on your phone and on paper. Without this password nobody can
   open the backups. The backup holds the app's key, so you need no other password to
   restore.
6. Save the password in Ubuntu. Paste it when it asks. You do not see it.

   ```bash
   sudo install -d -m 700 /etc/resumetailor
   sudo bash -c 'set -eC; umask 077; systemd-ask-password "Backup password" > /etc/resumetailor/restic-password'
   ```

7. Create the backup store. Do this once.

   ```bash
   sudo restic -r /mnt/rt-backup/repo -p /etc/resumetailor/restic-password init
   ```

   You should see `created restic repository`.
8. Make the first backup.

   ```bash
   sudo bash deploy/backup.sh
   ```

   You should see `Checked` for each database, then `no errors were found`. The app
   stops for a few seconds while its files are copied. Then it continues.
9. Turn on the nightly backup and the buttons on the admin page.

   ```bash
   sudo bash deploy/services.sh
   ```

   You should see 03:15. If the PC was off at that time, the backup runs at the next
   start. It [keeps](https://restic.readthedocs.io/en/stable/060_forget.html) the last
   7 daily and 4 weekly backups.

Open the admin page through Tailscale. After a few minutes you should see the time
of the last good backup and the space left on both disks. **Back up** runs the same
checks now. Keep the backup disk plugged in. A failed backup leaves the last good
time in place and shows an error.

Ubuntu checks for one request at a time. The app can ask for a backup, an update or
a rollback. It has no access to Docker. Requests live in memory and disappear on a
restart of Ubuntu. Wait five minutes after a task finishes before asking again.
If the page stops changing, see part 12.

## 10. Practise a restore

Do this once now. Then you know that your backup opens.

1. Restore into a new folder. The script refuses a folder with files in it.

   ```bash
   sudo bash deploy/restore.sh /srv/restore-practice
   sudo ls /srv/restore-practice/app
   ```

   You should see `Checked restored files`. Then you should see `address`, `cache`,
   `data`, `output`, `secrets` and `templates`.
2. Delete the practice copy. It is not encrypted.

   ```bash
   sudo rm -r /srv/restore-practice
   ```

### If you need the backup for real

1. On a new PC, do parts 1 to 5 first. Then connect the backup disk as in part 9, but
   select the old disk file. Do not format it and do not run `init`. Save the same
   backup password.
2. To use an older backup, list them. Write down the ID.

   ```bash
   sudo restic -r /mnt/rt-backup/repo -p /etc/resumetailor/restic-password snapshots
   ```

3. Restore into a new folder. For an older backup, add its ID at the end.

   ```bash
   sudo bash deploy/restore.sh /srv/restored
   ```

4. If the old app folder is still there, stop the app and move the folder away. Do not
   delete it yet.

   ```bash
   sudo systemctl stop resumetailor-host.path resumetailor-host.timer resumetailor-backup.timer
   sudo docker compose --project-directory deploy --profile public down
   sudo mv /srv/resumetailor/app /srv/resumetailor/app-broken
   ```

5. Put the restored folder in its place.

   ```bash
   sudo mkdir -p /srv/resumetailor
   sudo mv -T -n /srv/restored/app /srv/resumetailor/app
   ```

6. For a rollback, **skip setup** and follow part 11 now. For any other restore,
   run the setup command from part 6. You should see your accounts. If the address of the server
   changed, make a new code and paste it in the laptop app (part 8). Repeat step 9
   of part 9. If you use Cloudflare, check the restored credentials in part 13.

The file `/srv/resumetailor/app/secrets` holds the key that opens the saved passwords.
Only root can read it. It is in every backup.

## 11. Update

Use **Update** on the private admin page when nobody is working. The server downloads
from the same Git repository you chose in part 4. Only use a repository and branch
you trust. Ubuntu runs its scripts as root. The download stops if the project has
local changes, needs a password or cannot move forward cleanly. The page may go away
for a minute. Open it again to check the result.

**Upgrading from a setup without these buttons?** After step 1 below, repeat step 4
of part 4 to install the new firewall and request folder. Run step 2 below, then
step 9 of part 9. An image from before the two listeners cannot be used with the
new startup command. Keep the old project version and its backup for recovery.

To update by hand:

1. Download the new version.

   ```bash
   cd /opt/resumetailor
   sudo git pull --ff-only
   ```

2. Update the app.

   ```bash
   sudo bash deploy/update.sh
   ```

   It builds the new version, makes a backup and restarts the app. You should see
   `The new version is healthy`. Unfinished work continues after the restart.
3. If you see `The previous version is running again`, the update failed and the
   script went back. Wait for a newer version. If it cannot safely go back, the app
   may stay stopped. See below.
4. Sometimes `git pull` lists `deploy/firewall.conf`, `deploy/firewall.nft` or a
   `resumetailor-*` file. Then repeat step 4 of part 4 and step 9 of part 9.
   After a button update, `sudo git diff --name-only 'HEAD@{1}' HEAD -- deploy`
   shows which setup files changed in the last Git update.
5. Update Ubuntu once a month with `sudo apt update && sudo apt upgrade`.

### Go back one version

Use **Roll back** on the private admin page or run this in Ubuntu:

```bash
sudo bash deploy/rollback.sh
```

This changes the app image. It leaves your files and the downloaded project alone.
You should see `The previous version is running again`. A second click cannot switch
you forward again. A new update can.

**If the newer version changed how it saves data, you also need the backup from
just before the update.** The script stops the app and checks the accounts and every
profile database against the old image. It refuses a newer database or one it
cannot check. A manual attempt then restarts the current app. An automatic rollback
after a failed update leaves it stopped if the check fails. The check cannot tell
whether other files changed format. Check the release notes too.

To go back with a backup, follow the real restore steps in part 10 through step 5.
Pick the snapshot from **just before** this update, even if there is a newer one.
Work after that snapshot stays in `app-broken`. With the restored folder in place,
run `sudo bash deploy/rollback.sh` **instead of setup** so the new app cannot change
the restored data first. Then repeat step 9 of part 9. If the previous image is
missing or predates these scripts, restore with its matching project version on a
fresh VM. Never lower a database version by hand.

## 12. If it is down

Start at the top of the list. Stop when it works again.

1. Is the PC on and connected to Wi-Fi?
2. Open Hyper-V Manager. The VM should say **Running**. If it does not start, check
   that the USB disk is plugged in.
3. Connect to Ubuntu. Look at the app, the last backup and the free disk space.

   ```bash
   cd /opt/resumetailor
   sudo bash deploy/status.sh
   ```

   You should see `healthy`.
   - If you see `Paused`, a backup was interrupted. Run
     `sudo docker unpause resumetailor-server`.
   - If the list is empty, run the setup command from part 6.
   - If **Use%** is above 90%, delete old versions with `sudo docker image prune`.
4. Is Docker running?

   ```bash
   sudo systemctl status docker
   ```

   You should see `active (running)`. Press `q` to leave. If it failed, test the
   firewall with `sudo nft -f deploy/firewall.nft`. This command should print nothing.
5. Read the last messages of the app.

   ```bash
   sudo docker logs --tail 50 resumetailor-server
   ```

6. Does the app answer inside Ubuntu?

   ```bash
   curl http://127.0.0.1:18081/api/health
   ```

   You should see `"ok":true`. If you do, the problem is the connection. Run
   `tailscale status` and `tailscale serve status`. Check that Tailscale is on in the
   laptop.
7. Did the backup fail?

   ```bash
   sudo journalctl -u resumetailor-backup.service -n 30
   ```

   Most often the backup disk is missing. `findmnt /mnt/rt-backup` should show it.
8. Is the admin page missing the report or waiting for a task?

   ```bash
   systemctl status resumetailor-host.path resumetailor-host.timer
   sudo journalctl -u resumetailor-host.service -n 20
   ```

   The first two should say `active`. If either is missing, repeat step 9 of part 9.
   If the task failed, use the matching command in part 9 or 11 to see the reason.

Before you show a message to someone else, remove links, codes and your address.

## 13. Later, let friends in through Cloudflare

Do this only after you have used the server for a while. Keep Tailscale. It is
still the only way to open the admin page. Friends can use a normal browser and
the laptop app. Traffic at the new address passes through Cloudflare, including
resumes and mail you open there. Tell your friends before inviting them.

You need a domain you own. This example uses `resume.example.com`. Replace
`example.com` with your domain everywhere. Registration and renewal can cost money.

Cloudflare offers [Zero Trust Free](https://www.cloudflare.com/plans/zero-trust-services/)
for groups of fewer than 50 users. Each person uses a seat. Do not resell access,
run a general proxy, collect card details or send protected health information.
Cloudflare can stop free service and makes no uptime promise on it. Review the
[subscription terms](https://www.cloudflare.com/terms/) and
[Zero Trust terms](https://www.cloudflare.com/service-specific-terms-zero-trust-services/)
before signing up.

### Set the sign-in rules first

1. Sign in to the [Cloudflare dashboard](https://dash.cloudflare.com/). Choose
   **Onboard a domain**. Enter `example.com` and select the Free plan. Check the
   existing DNS records, especially mail, before changing the nameservers where
   you bought the domain. Follow the instructions until the domain says **Active**.
   [Domain guide](https://developers.cloudflare.com/fundamentals/manage-domains/add-site/)
2. Open **Zero Trust**. Choose a team name and the Free plan. In **Zero Trust >
   Settings**, write down the team name. For `my-team.cloudflareaccess.com` it is
   just `my-team`. [Team names](https://developers.cloudflare.com/cloudflare-one/faq/getting-started-faq/)
3. Open **Zero Trust > Integrations > Identity providers**. If **One-time PIN** is
   missing, select **Add new identity provider > One-time PIN**. This sends a code
   by email. [One-time PIN](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/)
4. Open **Zero Trust > Access controls > Access settings**. Under **Set your global
   session duration**, select **Edit**, choose **15 minutes** and save. This is the
   shortest setting. It applies to the whole team. A longer global sign-in could let
   a signed-out device get a new application session silently.
   [Session settings](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/)
5. Open **Zero Trust > Access controls > Service credentials > Service Tokens**.
   Choose **Create Service Token**. Name it `ResumeTailor laptops`, choose a
   duration and select **Generate token**. Save the **Client ID** and **Client
   Secret** in your password manager. You see the secret only once. Set a reminder
   to renew it before it expires. [Service tokens](https://developers.cloudflare.com/cloudflare-one/access-controls/service-credentials/service-tokens/)
6. Open **Zero Trust > Access controls > Applications > Create new application**.
   Choose **Self-hosted and private**, then **Add public hostname**. Set the
   subdomain to `resume` and the domain to `example.com`. Leave the path empty so
   every page is protected. Name the application `ResumeTailor`.
   [Application guide](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/)
7. Under **Access policies**, add just these two policies. Leave policy duration
   at **Same as application**. Do not add **Bypass** or **Everyone**.
   [Policy examples](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/common-policies/)

   | Name | Action | Include | Value |
   |---|---|---|---|
   | Friends | Allow | Emails | Each friend's exact email address, plus your test address |
   | Laptops | Service Auth | Service Token | ResumeTailor laptops |

8. Choose only **One-time PIN** for login. Leave **Authenticate with Cloudflare
   One Client** off. Set the application's **Session Duration** to **1 month**.
   Save. Open **Edit > Additional settings** and copy the **Application Audience
   (AUD) Tag**. [Find the AUD](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)
9. On the private admin page, add each person with exactly the email you allowed.
   Keep your own admin account private. Use an ordinary member account for testing.

### Start the tunnel

1. In the Cloudflare dashboard, open **Networking > Tunnels > Create a tunnel**.
   Name it `ResumeTailor` and select **Create Tunnel**. Choose Docker. From the
   installation command copy only the long token after `--token`. Do **not** run
   that command. It would put the secret in your command history.
   [Tunnel guide](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/get-started/create-remote-tunnel/)
2. In your private Ubuntu terminal, run:

   ```bash
   cd /opt/resumetailor
   sudo bash deploy/public.sh resume.example.com
   ```

   Enter the team name, AUD, Client ID, Client Secret and tunnel token in that
   order. Only the team name shows while you type. The last token is for the
   tunnel alone. The other two credentials are for laptop codes. Ubuntu saves
   these settings under `/srv/resumetailor/app` and backs them up with your files.
3. Wait for the tunnel to connect, then select **Continue**. Under **Networking >
   Tunnels**, select your tunnel. Open **Routes > Add route > Published application**.
   Choose `resume` and `example.com` again. Leave the path empty. For **Service
   URL**, choose **HTTP** and enter `app:8081`. Save. Never use port 8080 here.
   Nothing needs to be opened on the router or VM.

### Check before inviting anyone

1. On a device without Tailscale, open `https://resume.example.com` in a new
   private window. A stranger should see Cloudflare's sign-in page. Try an email
   you control that is absent from **Friends**. The page says it sent a code, but
   no code should arrive. You should see no ResumeTailor data.
2. Try your allowed test email. The PIN lasts ten minutes. You should see only the
   matching account and no admin page. Check that a different allowed email cannot
   open that account. If a check fails, remove the
   published route immediately. Check both the policy and the account emails.
3. Sign out and reopen the same address **in the same window**. The account must
   stay closed until you sign in again. To end Cloudflare's session too, open
   `https://resume.example.com/cdn-cgi/access/logout`, wait 30 seconds and check
   again. For a lost device, pause the account, remove the email from **Friends**
   and [revoke the user's sessions](https://developers.cloudflare.com/cloudflare-one/access-controls/access-settings/session-management/).
4. People who use this address need no sign-in link: their email opens their
   account. For their laptop app, make a code on the admin page. It uses this
   address. In the terminal, add `--public`:

   ```bash
   sudo bash deploy/accounts.sh code "NAME" --public
   ```

   Give the code privately to that person. Check the connection as in part 8.
   The code contains the shared laptop service token and a personal sign-in.
   Replacing that token means running `public.sh` again and making fresh public
   codes for **all** laptops. Replace it if a code leaks. End the affected person's
   sign-ins too.

If Cloudflare shows an error, try Tailscale first. If that works, check the tunnel
is connected and the route says `http://app:8081`. Check the team name and AUD.
Run `public.sh` again to change settings. Keep the tunnel token separate from
the service token. Neither belongs in a screenshot.
