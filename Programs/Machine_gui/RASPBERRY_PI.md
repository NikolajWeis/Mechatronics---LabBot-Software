# Running Machine_gui on the Raspberry Pi

The Pi is the one the previous group already set up. The code is changed **only
on the laptop**. The Pi only **pulls** new versions, and it keeps its **own**
settings and positions.

**Rule: never edit the code on the Pi.** The Pi sends only **sequences** to
GitHub, with the launcher's **Send sequences to GitHub** button (part 8). It
never pushes code.

**Password:** the Pi's login password is known to the group. The **keyring**
password ("default keyring" window) is the **same** one. It is deliberately not
written here, because this file is on GitHub.

**Terminal tips for the Pi:**
- **Open a Terminal:** the black `>_` icon at the top left, or `Ctrl+Alt+T`.
- **Paste:** `Ctrl+Shift+V`. **Copy:** select the text, then `Ctrl+Shift+C`.
  Plain `Ctrl+C` *stops* the running command.
- **Run a command:** type or paste it, then press `Enter`. Lines starting with
  `#` are only comments.
- **`sudo`** asks for the Pi's password. Nothing appears while you type it;
  that's normal.

| Part | What | When |
|---|---|---|
| 0 | Settings and positions out of Git (on the laptop) | ✅ done |
| 1 | Stop the old program from starting by itself | once |
| 2 | Check and install what's needed | once |
| 3 | GitHub access (read-only key) | once |
| 4 | Download our program | once |
| 5 | Start the GUI (+ optional desktop icon) | every time |
| 6 | Get the newest version | after every change on the laptop |
| 7 | Launcher: starts at boot, choose a GUI, upload firmware from the Pi | once |
| 8 | Let the Pi send its sequences to GitHub (write access for the key) | once |

**Once part 7 is done,** the launcher does parts 5 and 6 with buttons. The
Terminal commands in those parts still work as a fallback.

---

## Part 0 (on the laptop, once): settings and positions out of Git

The GUI saves `gui/settings.json` and `gui/positions.json` automatically. If
those files are in Git, `git pull` on the Pi fails as soon as the GUI has run
there ("Your local changes would be overwritten").

So both files are removed from Git and added to `.gitignore`. The repository
holds starting copies instead (`settings.example.json`,
`positions.example.json`).
- On a machine that doesn't have its own files yet (a fresh clone), the GUI
  starts from these copies. The log says *"First start on this machine"*.
- The first change creates that machine's own `settings.json` and
  `positions.json`. Pulls never touch them.
- ✅ **Done (2026-11-29).** To give the Pi new starting values later, update
  the `.example` files on the laptop. The Pi only uses them if it has no files
  of its own; to start over, delete the Pi's `settings.json`/`positions.json`.

---

## Part 1: stop the old program from starting by itself

> ✅ **Done on our Pi (2026-11-29).** The old GUI was started by one line in
> `~/.config/labwc/autostart` (their venv in `~/Documents/DNA extraction
> robot/LabBot/`). It was disabled with
> `sed -i.bak '/gui\.py/s/^/# disabled (old LabBot GUI): /' ~/.config/labwc/autostart`.
> Undo: `cp ~/.config/labwc/autostart.bak ~/.config/labwc/autostart`.
> The steps below are for another Pi, or if it ever starts again.

**1.1 Prepare**
1. Power off the Pi.
2. **Unplug the Teensy's USB cable from the Pi.** Then the old program can't
   send anything to the machine while you work.
3. Connect:
   - the **monitor** via HDMI (Pi 4/5: the micro-HDMI port **closest to the
     power input**);
   - the **keyboard** and **mouse** via USB.
4. Power on, last, and wait for the desktop.
5. A **"default keyring"** window may appear (often when the browser opens).
   Type the Pi's password and press **Unlock**.

**1.2 Close the old program if it has started.** It's the window with tabs like
*Automatisk Kørsel*, *Manuel Kørsel*, *Recepter*.
- Close it with the **X**, or click in it and press **`Alt+F4`**.
- If it fills the whole screen with no X, press `Alt+F4`. You can also press
  `Ctrl+Alt+T` to open a Terminal on top, then type `pkill -f gui.py` and press
  `Enter`.

**1.3 Find where it is started from.** Open a Terminal and paste the whole block
at once:

```bash
echo "== 1 autostart files";  ls -l ~/.config/autostart/ /etc/xdg/autostart/ 2>/dev/null
echo "== 1b which mention it"; grep -il -E "gui\.py|labbot|gantry|python" ~/.config/autostart/* /etc/xdg/autostart/* 2>/dev/null
echo "== 2 desktop autostart lists"; grep -n -i -E "gui\.py|python|labbot" ~/.config/labwc/autostart ~/.config/wayfire.ini ~/.config/lxsession/LXDE-pi/autostart /etc/xdg/lxsession/LXDE-pi/autostart 2>/dev/null
echo "== 3 services"; systemctl list-unit-files --type=service | grep -i -E "gantry|labbot|gui|dna"; systemctl --user list-unit-files --type=service 2>/dev/null | grep -i -E "gantry|labbot|gui|dna"
echo "== 4 crontab";  crontab -l 2>/dev/null | grep -v "^#"
echo "== 5 login scripts"; grep -n -E "gui\.py|python" ~/.bashrc ~/.profile /etc/rc.local 2>/dev/null
echo "== 6 running now"; ps aux | grep -i -E "gui\.py|labbot" | grep -v grep
echo "== done"
```

- The output has sections `== 1` to `== 6`. An **empty section** means nothing
  was found there.
- **Take a photo of the screen.** It shows you (and Claude) where the program
  starts from, and it's your record for undoing the change.
- Under `== 1`, autostart files are listed even if they have nothing to do with
  the old program (for example `pwrkey.desktop`). **Only touch the ones listed
  under `== 1b`**, or the ones whose name clearly refers to their program.

**1.4 Turn it off, without deleting anything.** Do the row that matches the
section where you found something:

| Section | Example of what you see | How to disable it (reversible) | How to undo |
|---|---|---|---|
| `== 1b` | `/home/<user>/.config/autostart/labbot.desktop` | `mv ~/.config/autostart/labbot.desktop ~/.config/autostart/labbot.desktop.off` (use the real file name) | `mv` it back without `.off` |
| `== 1b` with `/etc/xdg/…` | `/etc/xdg/autostart/labbot.desktop` | the same with `sudo mv …` | `sudo mv` it back |
| `== 2` | `3:python3 /home/<user>/…/gui.py &` | `nano <that file>`, put `#` at the start of the line, save with `Ctrl+O`, `Enter`, then quit with `Ctrl+X` | remove the `#` |
| `== 3` | `labbot.service  enabled` | `sudo systemctl disable --now labbot.service` (if it was in the second, `--user` list: `systemctl --user disable --now labbot.service`, without sudo) | `sudo systemctl enable labbot.service` |
| `== 4` | `@reboot python3 …/gui.py` | `crontab -e`, put `#` in front of the line, save | remove the `#` |
| `== 5` | `12:python3 …/gui.py` in `.bashrc` | `nano ~/.bashrc`, put `#` in front of that line | remove the `#` |
| `== 6` | a line with `python3 … gui.py` | `pkill -f gui.py` (stops it now; the rows above stop it at the next boot) | – |

If several sections show something, do **all** of them.

**1.5 Check.** Restart with:

```bash
sudo reboot
```

After the desktop appears:
1. The old window must **not** appear.
2. In a Terminal, run `ps aux | grep -i gui.py | grep -v grep`. It must print
   **nothing**.
3. If it still starts, send Claude the photo from 1.3.

Their files are still there, so the old program can still be started by hand if
you ever need it.

---

## Part 2: check and install what's needed

```bash
cat /etc/os-release | head -2
python3 -c "import tkinter, serial; print('tkinter + pyserial OK')"
git --version
groups
ping -c 2 github.com
```

| Result | What to do |
|---|---|
| `import tkinter, serial` gives an error | `sudo apt update && sudo apt install -y python3-tk python3-serial` (use apt, not pip) |
| `git: command not found` | `sudo apt install -y git` |
| The **Camera** tab says OpenCV / NumPy / Pillow is missing | `sudo apt install -y python3-opencv python3-numpy python3-pil python3-pil.imagetk`, then restart the GUI. Check: `python3 -c "import cv2, numpy, PIL.ImageTk"`. The camera itself: `ls /dev/video*` (camera no. 0 = `/dev/video0`) |
| `dialout` isn't among the words from `groups` | `sudo usermod -aG dialout $USER`, then `sudo reboot` (needed to open the Teensy's port) |
| `ping` says "unknown host" or "unreachable" | Connect to Wi-Fi via the network icon at the top right, or plug in a network cable |

---

## Part 3: GitHub access for OUR repository

The previous group's GitHub login on the Pi belongs to **their** account.
**Leave it alone.** The Pi gets its **own read-only key** (a *deploy key*) for
our repository. With it the Pi can pull, but it can never push.

**3.1 Make the key.**

```bash
ls ~/.ssh/
ssh-keygen -t ed25519 -C "labbot-pi" -f ~/.ssh/labbot_deploy -N ""
cat ~/.ssh/labbot_deploy.pub
```

- `ls` shows which keys already exist, probably the previous group's. The new
  key gets its own name (`labbot_deploy`), so none of them is overwritten.
- `ssh-keygen` makes the key. It prints a small "randomart" box; that's normal.
- `cat` prints **one long line**, starting with `ssh-ed25519 AAAA…` and ending
  with `labbot-pi`. That is the public key. It's safe to put on GitHub.

**3.2 Put the key on GitHub**, from the Pi's own browser:
1. In the Terminal, select the whole line from `ssh-ed25519` to `labbot-pi`
   and press `Ctrl+Shift+C`.
2. Open the browser (the globe icon at the top left). If the keyring asks, type
   the Pi's password.
3. Go to **github.com/NikolajWeis/Mechatronics---LabBot-Software**. Log in with
   **your** GitHub account, the one that owns the repository.
4. Click **Settings** (the tab at the top of the repository, not your profile
   settings).
5. In the left menu, click **Deploy keys**, then **Add deploy key**.
6. Fill in:
   - **Title:** `Raspberry Pi`
   - **Key:** paste with `Ctrl+V`
   - **Allow write access:** **leave it UNTICKED**
7. Click **Add key**, and confirm with your password or 2FA if asked.
8. **Log out of GitHub in the browser** (avatar at the top right → *Sign
   out*). The Pi doesn't need your login, only the key.

**3.3 Tell the Pi to use this key.** Paste the whole block at once:

```bash
cat >> ~/.ssh/config <<'EOF'

Host github-labbot
    HostName github.com
    User git
    IdentityFile ~/.ssh/labbot_deploy
    IdentitiesOnly yes
EOF
chmod 600 ~/.ssh/config
```

This adds a nickname, `github-labbot`, that always uses the new key. The
previous group's setup is unchanged.

**3.4 Test.**

```bash
ssh -T github-labbot
```

- The first time it asks *"Are you sure you want to continue connecting
  (yes/no)?"*. Type `yes` and press `Enter`.
- ✅ Expected: *"Hi NikolajWeis/Mechatronics---LabBot-Software! You've
  successfully authenticated, but GitHub does not provide shell access."*
- ❌ *"Permission denied (publickey)"*: the key wasn't added to **this**
  repository (3.2), or it was copied incompletely. Run `cat` again and compare.

---

## Part 4: download our program (once)

```bash
cd ~
git clone github-labbot:NikolajWeis/Mechatronics---LabBot-Software.git labbot
ls ~/labbot
```

- `git clone` downloads everything (a few MB) into a **new** folder,
  `~/labbot`. The previous group's folders are not touched.
- ✅ `ls` shows: `CLAUDE.md  PCB_data  README.md  Programs`
- ❌ *"fatal: destination path 'labbot' already exists"*: the folder is
  already there. Use it, or pick another name.

---

## Part 5: start the GUI

1. **Firmware:** the Teensy must run the `Machine_gui` firmware. With the
   launcher (part 7), use **Upload** with `Machine_gui`. Without it, upload
   from the laptop as usual.
2. Plug the Teensy into the Pi's USB.
3. Start the GUI:

```bash
cd ~/labbot/Programs/Machine_gui/gui
python3 machine_gui.py
```

4. In the **port dropdown**, choose **`/dev/ttyACM0`**. On Linux it's not
   called COM5. If nothing is listed, press **Refresh**. `ls /dev/ttyACM*` in a
   second Terminal shows whether the Pi sees the Teensy.
5. Press **Connect**. The log should show `READY`/`SAFETY …`, and the safety
   banner turns green when the E-stop chain is closed.

| Problem | Cause / fix |
|---|---|
| "Permission denied: '/dev/ttyACM0'" | The `dialout` step from part 2 isn't active yet: `sudo reboot` |
| "Could not open port … busy" | The old program still has it: `pkill -f gui.py`, and check part 1 |
| "Wrong firmware" warning | The Teensy runs another program: upload `Machine_gui` from the laptop |
| The window is cut off | It's about 1640 px wide; use a 1920×1080 monitor |

**Optional: a desktop icon**, so you don't need the Terminal:

```bash
cat > ~/Desktop/LabBot.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=LabBot machine test
Exec=bash -c "cd ~/labbot/Programs/Machine_gui/gui && python3 machine_gui.py"
Terminal=false
EOF
chmod +x ~/Desktop/LabBot.desktop
```

Double-click it. The first time, choose **Execute**.

---

## Part 6: get the newest version (every time)

1. **Close the GUI** (the X).
2. In the Terminal:

```bash
cd ~/labbot
git pull
```

3. Read the output:
   - *"Already up to date."*: nothing new.
   - A list of files: new version downloaded. **If
     `Programs/Machine_gui/firmware/prebuilt/firmware.hex` is in the
     list, the firmware changed.** Upload it with the launcher (part 7). Without
     the launcher, move the Teensy to the laptop, upload, and plug it back into
     the Pi.

   The launcher's **Get newest version from git** button does this pull and tells you
   whether new firmware came with it.
4. Start the GUI again (part 5).

**If `git pull` refuses** ("Your local changes … would be overwritten"), a
tracked file was changed on the Pi. Typically that's a sequence CSV saved
under an existing name.
1. Run `git status`. It lists the file under *modified*.
2. To keep the Pi's version, copy it under a new name first:
   `cp <file> <file>.pi`.
3. Run `git checkout -- <file>`, then `git pull` again.

**Save new or changed sequences on the Pi under a new name.**

---

## Part 7: the launcher (once)

The launcher is one window with buttons:
- **Start a program:** Machine control, PCB bring-up, or Stepper bench test.
  Under Machine control is the tick box **Start-GUI enabled** (remembered on this machine).
  Unticked: Machine control opens as always. Ticked: it opens on the LabBot login and start
  screen (2026-12-07): log in as `user` / `1234` or `admin` / `1234`, then tick which tube
  trays, pipette tip trays and final tray are loaded (click sample tubes to choose how many;
  every tube needs 4 pipette tips). **Start** connects to the Teensy, switches the drivers on
  and runs the full run (`main_sequences/Final sequences/Full_run.csv`) with that number of
  tubes; the screen shows the progress and has a big **STOP**. Only `admin` has the
  **Machine control** button (the normal tabs); its **Start screen** button goes back.
  (A demo login: the passwords are in `gui/start_screen.py`.)
- **Get newest version from git:** the same as part 6.
- **Upload firmware to the Teensy:** straight from the Pi, so the Teensy no
  longer has to go to the laptop.

It opens by itself when the Pi boots and **waits for you to choose**. Details:
[../launcher/README.md](../launcher/README.md).

**How the firmware gets here:** the laptop writes a ready-made
`firmware/prebuilt/firmware.hex` every time it builds. That file is
committed and pulled like the rest. The Pi only flashes it.

**7.1 Install the Teensy uploader.** Paste:

```bash
sudo apt update
sudo apt install -y teensy-loader-cli
teensy_loader_cli --list-mcus | grep -i teensy41
```

- ✅ The last command prints a line with `TEENSY41`.
- ❌ *"Unable to locate package"*, or no `TEENSY41`: build it yourself
  instead. It takes about a minute:

```bash
sudo apt install -y libusb-dev build-essential
cd ~ && git clone https://github.com/PaulStoffregen/teensy_loader_cli.git
cd ~/teensy_loader_cli && make
sudo cp teensy_loader_cli /usr/local/bin/
teensy_loader_cli --list-mcus | grep -i teensy41
```

**7.2 Allow uploads without sudo (udev rules).** Paste:

```bash
wget -O /tmp/00-teensy.rules https://www.pjrc.com/teensy/00-teensy.rules
sudo cp /tmp/00-teensy.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Then **unplug the Teensy's USB and plug it in again**.

**7.3 Get the launcher.** Pull the newest version (part 6):
`cd ~/labbot && git pull`.

**7.4 Test it by hand first.**

```bash
python3 ~/labbot/Programs/launcher/launcher.py
```

1. The window *LabBot launcher* opens. Under *Upload firmware* it should say
   ✔ `Machine_gui: built …, matches the code`.
2. With the Teensy plugged in, choose `Machine_gui` and press **Upload**, then
   **OK**. You can leave the 24 V off for this.
3. The log should end with ✔ `Machine_gui is running on the Teensy`.
   - If it says *"Still waiting: press the white button"*, press the small
     white button on the Teensy once.
4. Press **Machine control**. The GUI starts and the launcher minimises. Close
   the GUI and the launcher comes back.

> **Set up before 2026-12-10?** The folders were renamed (`Test_Programs/` -> `Programs/`,
> `machine_test/` -> `Machine_gui/`). After the pull, point the existing autostart line at the
> new place instead of adding a second one, then reboot:
> `sed -i 's#labbot/Test_Programs/launcher#labbot/Programs/launcher#' ~/.config/labwc/autostart`
> The launcher moves this Pi's own files (positions, settings, ...) to the new folders at its
> first start; the log says what it moved. Only when
> `ls ~/labbot/Test_Programs/machine_test/gui` shows NO `positions.json` / `settings.json`, delete
> the old leftovers: `rm -r ~/labbot/Test_Programs`.

**7.5 Start the launcher at boot.** Paste:

```bash
echo 'python3 "$HOME/labbot/Programs/launcher/launcher.py" &' >> ~/.config/labwc/autostart
tail -3 ~/.config/labwc/autostart
sudo reboot
```

- `tail` should show the new line at the end. The old program's line stays
  commented out (`# disabled …`).
- After the reboot, the launcher window should appear by itself.
- **Undo:** `nano ~/.config/labwc/autostart`, delete the launcher line, save
  with `Ctrl+O`, `Enter`, then quit with `Ctrl+X`.

**7.6 (Optional) point the desktop icon at the launcher:**

```bash
cat > ~/Desktop/LabBot.desktop <<'EOF'
[Desktop Entry]
Type=Application
Name=LabBot launcher
Exec=bash -c "python3 ~/labbot/Programs/launcher/launcher.py"
Terminal=false
EOF
chmod +x ~/Desktop/LabBot.desktop
```

**From now on, after a change on the laptop:** open the launcher, press **Get newest
version from git**, and if it says *"New firmware …"*, press **Upload**.

| Problem | Fix |
|---|---|
| ✖ "the code (src/) changed after that" | The laptop pushed `main.cpp` without a new build. On the laptop: upload (or `pio run`), commit `prebuilt/`, push. Then *Get newest version from git* again |
| Upload hangs at "waiting" even after pressing the button | Part 7.2 isn't active: run it again, then unplug and replug the Teensy |
| "Teensy not found" | Is the Teensy plugged into the Pi, with a cable that carries data? Check `ls /dev/ttyACM*` |
| The launcher doesn't appear at boot | Run 7.4 by hand and read the error. Check the line with `tail ~/.config/labwc/autostart` |

---

## Part 8: send the Pi's sequences to GitHub (once)

The launcher's **Send sequences to GitHub** button sends the sequences you saved
on the Pi (`gui/sequences/`, including `main/`) to GitHub. The laptop then gets
them with a pull.
- **Only the sequence files are sent.** A **code** file changed on the Pi doesn't
  stop the send: it's listed in the confirmation and stays on the Pi.
- It saves (commits) your sequences **first**, then puts them on top of GitHub's
  newest version, then sends. So it also works when the laptop changed other
  lines of the same files. It stops only when the **same lines** were changed on
  both machines, and then it names the file. Nothing is lost: the commit stays on
  the Pi.
- It also sends a **copy** of the Pi's positions as
  `gui/positions.<pi-name>.json`, for example `positions.raspberrypi.json`. The
  live `positions.json` stays local on every machine. To use the Pi's values on
  the laptop, copy that file over `positions.json` there.
- It pulls first, and it never forces anything. If GitHub has a conflicting
  change, it stops and says so.

**8.1 Give the Pi's key write access.** GitHub can't edit an existing deploy
key, so you **remove it and add the same key again** with write access ticked.

1. On the Pi, in a Terminal:

   ```bash
   cat ~/.ssh/labbot_deploy.pub
   ```

   Select the whole line, from `ssh-ed25519` to `labbot-pi`, and press
   `Ctrl+Shift+C`.
2. Open the browser **on the Pi** (or on the laptop, if you paste the line into a
   message to yourself). Go to
   **github.com/NikolajWeis/Mechatronics---LabBot-Software** and log in with the
   account that owns the repository.
3. Go to **Settings → Deploy keys**. Find **Raspberry Pi** and press **Delete**,
   then confirm.
4. Press **Add deploy key**:
   - **Title:** `Raspberry Pi`
   - **Key:** paste the line (`Ctrl+V`)
   - **Allow write access:** ✅ **tick it** (this time)
5. Press **Add key**, and confirm with your password or 2FA if asked.
6. **Log out of GitHub in the Pi's browser.**

Nothing changes on the Pi itself: same key, same `github-labbot` nickname.

**8.2 Test.** Get the newest version first (*Get newest version from git*), then
restart the launcher. Save a sequence on the Pi under a new name, close the GUI,
and press **Send sequences to GitHub**. The launcher shows the files and asks for
confirmation. The log ends with ✔ `Sent: Sequences from …`.

- ❌ *"this machine's key has no write access"*: step 8.1 isn't done, or write
  access wasn't ticked. The commit is kept on the Pi and goes along with the
  next send.
- ❌ *"Conflict with GitHub"*: the same lines of the named file were changed on
  the Pi and on the laptop. Copy the Pi's file to the laptop (USB / mail) and
  merge it there, or ask for help on the laptop.

**Undo:** remove the key and add it again with write access unticked. The button
then only shows the "no write access" message.

**Habits that avoid conflicts:**
- **Give sequences saved on the Pi their own names**, e.g. ending in `_pi`.
  Never save over a file that came from the laptop.
- **On the laptop, pull before you start working** (VS Code: *Sync*), so the
  Pi's sequences are there before you push anything.

## What stays on the Pi (and is not overwritten by a pull)

- `gui/settings.json`: speeds, directions, home directions, the last port, the
  window size.
- `gui/positions.json`: named positions and default speeds.
- Sequence CSVs saved under new names.

To get them to the laptop, use **Send sequences to GitHub** (part 8). It sends
the sequence CSVs and a copy of `positions.json`. `settings.json` stays local;
copy it with a USB stick if you need it.
