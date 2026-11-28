# udev rule for a stable `/dev/gantry` symlink

Without this, the Teensy shows up as `/dev/ttyACM0`, `/dev/ttyACM1`, etc.,
and the number can shift when other USB devices enumerate first. The
Python client looks for `/dev/gantry` and uses it if present.

## 1. Find the Teensy's USB identifiers

With the Teensy plugged in, run:

```bash
lsusb
```

Look for a line like `ID 16c0:0483 Van Ooijen Technische Informatica Teensyduino Serial`.
For stock Teensyduino USB Serial the VID/PID is `16c0:0483`.

If you want to distinguish between multiple Teensies on the same Pi
(e.g. one gantry, one for something else), also grab the serial number:

```bash
udevadm info -a -n /dev/ttyACM0 | grep -m1 'ATTRS{serial}'
```

## 2. Create the rule

Create `/etc/udev/rules.d/99-gantry.rules`:

```
# Any Teensyduino Serial device → /dev/gantry
SUBSYSTEM=="tty", ATTRS{idVendor}=="16c0", ATTRS{idProduct}=="0483", SYMLINK+="gantry", MODE="0660", GROUP="dialout"
```

If you have multiple Teensies, tighten the match with the serial:

```
SUBSYSTEM=="tty", ATTRS{idVendor}=="16c0", ATTRS{idProduct}=="0483", ATTRS{serial}=="1234567", SYMLINK+="gantry", MODE="0660", GROUP="dialout"
```

## 3. Reload

```bash
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Unplug and replug the Teensy. You should now have `/dev/gantry` pointing
to the correct `ttyACM*`.

## 4. Serial port permissions

Make sure the user running the Python client is in the `dialout` group:

```bash
sudo usermod -aG dialout $USER
# log out and back in for this to take effect
```
