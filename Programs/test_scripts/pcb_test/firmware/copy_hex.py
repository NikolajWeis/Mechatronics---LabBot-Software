# PlatformIO post-build script (see extra_scripts in platformio.ini).
#
# After every build it copies the firmware to prebuilt/firmware.hex and writes
# prebuilt/BUILD_INFO.json with a hash of src/. Both are committed to Git, so
# the Raspberry Pi can flash the Teensy without building anything
# (Programs/launcher/launcher.py). The launcher compares the hash with the
# current src/ and refuses a hex that is older than the code.
#
# The same file is used in Machine_gui/firmware and test_scripts/pcb_test/firmware.

Import("env")  # noqa: F821  (provided by PlatformIO/SCons)

import datetime
import hashlib
import json
import os
import shutil


def src_hash(src_dir):
    """SHA-256 over every file in src/, line endings normalised (Windows CRLF
    and Linux LF checkouts give the same hash). Must match launcher.py."""
    h = hashlib.sha256()
    for root, dirs, files in os.walk(src_dir):
        dirs.sort()
        for name in sorted(files):
            path = os.path.join(root, name)
            rel = os.path.relpath(path, src_dir).replace(os.sep, "/")
            with open(path, "rb") as f:
                data = f.read().replace(b"\r\n", b"\n")
            h.update(rel.encode() + b"\0" + data + b"\0")
    return h.hexdigest()


def copy_hex(source, target, env):
    project = env.subst("$PROJECT_DIR")
    out_dir = os.path.join(project, "prebuilt")
    os.makedirs(out_dir, exist_ok=True)
    shutil.copyfile(target[0].get_abspath(), os.path.join(out_dir, "firmware.hex"))
    info = {
        "built": datetime.datetime.now().isoformat(timespec="seconds"),
        "env": env.subst("$PIOENV"),
        "src_sha256": src_hash(env.subst("$PROJECT_SRC_DIR")),
    }
    with open(os.path.join(out_dir, "BUILD_INFO.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
        f.write("\n")
    print("prebuilt/firmware.hex updated (commit it together with src/)")


env.AddPostAction("$BUILD_DIR/${PROGNAME}.hex", copy_hex)  # noqa: F821
