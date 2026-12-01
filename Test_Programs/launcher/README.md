# LabBot launcher

`launcher.py` is one small window that:

1. **Starts a program**:
   - **Machine control** (`machine_test`);
   - **PCB bring-up** (`pcb_test`);
   - **Stepper bench test** (`stepper_test`, Arduino).

   Only one runs at a time, because they share the serial port. While a program runs, the launcher minimises itself. It comes back when the program is closed.
2. **Gets the newest version** with `git pull --ff-only`. Afterwards it says whether new firmware arrived for the Teensy.
3. **Sends this machine's sequences to GitHub** (`gui/sequences/`, plus a copy of
   `positions.json` as `positions.<machine>.json`).
   - It pulls first, then commits **only** those paths and pushes.
   - It refuses if a code file was changed on this machine, and it never forces.
   - On the Pi this needs write access for the deploy key:
     [RASPBERRY_PI.md](../machine_test/RASPBERRY_PI.md), part 8.
**GitHub status.** Under the two GitHub buttons the launcher shows, checked
at start, every minute, and after every action or closed GUI:
- under **Get newest version from git**:
  - ✔ *Up to date with GitHub*;
  - ⚠ *N new change(s) on GitHub are not downloaded yet*;
  - ? *Can't reach GitHub* (no network);
- under **Send sequences to GitHub**:
  - ✔ *All sequences and positions are on GitHub*;
  - ⚠ *N sequence file(s) not sent, positions changed, N commit(s) waiting to be
    sent*.

If GitHub has changes that aren't downloaded yet, starting a program asks
whether to continue with the older version (No = update first).

4. **Uploads firmware to the Teensy**: choose `machine_test` or `pcb_test`, then **Upload**. It checks the result with a query-only command (`X ?` or `?`).

On the Raspberry Pi it starts by itself at boot and waits for a choice. Nothing starts automatically. Setup: [../machine_test/RASPBERRY_PI.md](../machine_test/RASPBERRY_PI.md), part 7.

Start it by hand:

```bash
python3 ~/labbot/Test_Programs/launcher/launcher.py        # Pi
```

```powershell
python "Test_Programs\launcher\launcher.py"                # laptop
```

## How the firmware gets to the Pi

The Pi doesn't build anything. It flashes a **prebuilt** file from Git:

```
Test_Programs/<machine_test|pcb_test>/firmware/prebuilt/firmware.hex
Test_Programs/<machine_test|pcb_test>/firmware/prebuilt/BUILD_INFO.json
```

- `firmware/copy_hex.py` is a PlatformIO post-build script (`extra_scripts` in `platformio.ini`). It writes both files **every time the firmware is built** on the laptop. An upload from the laptop builds first, so it updates them too.
- `BUILD_INFO.json` holds the build time and a hash of `src/`. The launcher compares that hash with the code it has. If `main.cpp` was changed without a new build, it **refuses to upload** and says so.

**Workflow after a firmware change:**
1. Change `main.cpp` on the laptop.
2. Upload from the laptop as usual (or run `pio run`). This updates `prebuilt/`.
3. **Commit `src/` and `prebuilt/` together**, then push.
4. On the Pi, in the launcher: **Get newest version from git**, then **Upload**.

## Which uploader it uses

| Where | Uploader | What it flashes |
|---|---|---|
| Pi (Linux) | `teensy_loader_cli` (apt package `teensy-loader-cli`) | `prebuilt/firmware.hex` |
| Laptop (no `teensy_loader_cli`) | PlatformIO, `pio run -t upload` | builds from `src/` first |

With `teensy_loader_cli`, the launcher first restarts the Teensy into its bootloader. It does this by opening the port at 134 baud, the standard PJRC trick. If the Teensy doesn't react within about 8 s, the log says to press the white button on the Teensy.

**Close the GUI before uploading.** The launcher won't allow an upload while a GUI is running.

## Problems

| Message | Fix |
|---|---|
| "teensy_loader_cli is not installed" | Pi: RASPBERRY_PI.md part 7.1 |
| "the code (src/) changed after that" | Build/upload on the laptop, commit `prebuilt/`, push, then *Get newest version from git* |
| "Teensy not found" | USB cable (it must carry data), or the Teensy isn't plugged in |
| Upload hangs at "waiting" | Press the white button on the Teensy once. Pi: check the udev rules (part 7.2) |
| "does not answer as expected" | Unplug the Teensy, plug it in again, start the GUI. If the GUI warns "wrong firmware", upload again |
| "git pull refused" | RASPBERRY_PI.md part 6 (local changes on the Pi) |
