# Your ResumeTailor home server

This guide sets up a small PC that runs ResumeTailor all day. The server finds
postings, tailors resumes and reads job mail. Your laptop still fills in the
forms, because you check each one before you send it.

The PC runs Windows. Windows runs Ubuntu in a virtual machine (VM). Ubuntu runs
ResumeTailor in a container. The guide is for one person, the owner. Accounts for
other people come later.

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

13. Set your time zone. The nightly backup uses it. `timedatectl list-timezones`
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
   ```

   You should see `chain host` and `chain transit`.

**What the firewall does.** ResumeTailor opens web pages from the internet. The
firewall stops it from reaching anything private: the VM, your home network and your
Tailscale devices. It can reach public IPv4 addresses only. Docker loads the rules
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

   The first time takes several minutes. At the end you should see one long line that
   starts with `rtlink1.` This is your connection code.
2. Save the code in a password manager. It opens your app, like a password. Do not
   put it in a chat or a screenshot.

You can run the same command again at any time. It shows the same code. It never
changes your token, your key or your files.

## 7. Copy your own data to the server

Skip this part if you want to start with an empty app. Do it before you use the
server, because the copy replaces the files there. The server must have the same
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
3. In Ubuntu, stop the app. Move its new, empty folders away.

   ```bash
   cd /opt/resumetailor
   sudo docker compose -f deploy/compose.yaml stop
   sudo mkdir /srv/resumetailor/before-copy
   sudo mv /srv/resumetailor/app/data /srv/resumetailor/app/templates /srv/resumetailor/app/output /srv/resumetailor/before-copy/
   ```

   If `mkdir` says **File exists**, you did this step before. Stop and check what is
   in that folder.
4. Unpack your files.

   ```bash
   sudo tar -xzf ~/rt-copy.tgz -C /srv/resumetailor/app --no-same-owner
   sudo chown -R 1000:1000 /srv/resumetailor/app/data /srv/resumetailor/app/templates /srv/resumetailor/app/output
   sudo ls /srv/resumetailor/app
   ```

   You should see `data`, `templates` and `output` again.
5. Repair the file paths. Your applications remember Windows paths like `C:\Users`.

   ```bash
   sudo docker compose -f deploy/compose.yaml run --rm app python -m resume_tailor.content.stored_paths
   ```

   You should see each profile and how many file paths changed.
6. Measure your template again. The server makes PDFs with LibreOffice. The laptop
   uses Word. This takes a few minutes.

   ```bash
   sudo docker compose -f deploy/compose.yaml run --rm app python scripts/calibrate.py
   ```

   You should see the results and no error.
7. Start the app with the setup command from part 6. You should see the same code.
8. Delete the packed copies. They hold your personal data. Type this in Ubuntu:

   ```bash
   rm ~/rt-copy.tgz
   ```

   Type this on the laptop:

   ```powershell
   Remove-Item "$HOME\rt-copy.tgz"
   ```

9. After a week without problems, delete the old empty folders in Ubuntu.

   ```bash
   sudo rm -r /srv/resumetailor/before-copy
   ```

## 8. Connect the laptop

1. On the laptop, open `https://machine.network.ts.net/connect.html` in a browser.
   Paste the code. Select **Sign in**. You should see ResumeTailor on the server.
2. On the server page, open **Settings**. Choose an **Ollama** model and save your own
   Ollama key. The server uses `https://ollama.com`.
3. Enter the password of your job mail again too. Passwords did not come with your
   files.
4. Tailor one resume on the server page. Open the PDF and check it.
5. In the laptop app, open **Settings > Home server**. Paste the code and connect.
   You should see that the laptop is connected.
6. Restart the PC. Do not sign in to Windows. Wait five minutes. The laptop should
   connect again.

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
   open the backups. The backup holds the app's token and key, so you need no other
   password to restore.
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
9. Turn on the nightly backup.

   ```bash
   sudo install -m 644 deploy/resumetailor-backup.service deploy/resumetailor-backup.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now resumetailor-backup.timer
   systemctl list-timers resumetailor-backup.timer
   ```

   You should see 03:15. If the PC was off at that time, the backup runs at the next
   start. It [keeps](https://restic.readthedocs.io/en/stable/060_forget.html) the last
   7 daily and 4 weekly backups.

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
   sudo docker compose -f deploy/compose.yaml down
   sudo mv /srv/resumetailor/app /srv/resumetailor/app-broken
   ```

5. Put the restored folder in its place.

   ```bash
   sudo mkdir -p /srv/resumetailor
   sudo mv -T -n /srv/restored/app /srv/resumetailor/app
   ```

6. Run the setup command from part 6. You should see your connection code. If the
   address of the server changed, paste the new code in the laptop app.

The file `/srv/resumetailor/app/secrets` holds two values: the token in your connection
code, and the key that opens your saved passwords. Only root can read it. It is in every
backup.

## 11. Update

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
   script went back. Your data is still there. Wait for a newer version. If the
   previous version does not start either, restore the newest backup.
4. Sometimes `git pull` lists `deploy/firewall.conf`, `deploy/firewall.nft` or a
   `resumetailor-backup` file. Then repeat step 4 of part 4 and step 9 of part 9.
5. Update Ubuntu once a month with `sudo apt update && sudo apt upgrade`.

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

Before you show a message to someone else, remove your connection code and your address.
