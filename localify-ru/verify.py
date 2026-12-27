"""Check the signed module against the original RU release, after Gradle merged assets."""

import json
import re
import sys
from zipfile import ZipFile

from prepare import RU_API

PREFIX = "assets/gakumas-local/"


def files(archive, prefix=""):
    entries = [item.filename[len(prefix):] for item in archive.infolist()
               if not item.is_dir() and item.filename.startswith(prefix)]
    if len(set(entries)) != len(entries):
        raise SystemExit(f"Duplicate translation entries in {archive.filename}")
    return set(entries)


def verify(module, release, tag):
    with ZipFile(release) as ru, ZipFile(module) as apk:
        version = ru.read("version.txt").decode("utf-8-sig").strip()
        if not version or version != tag:
            raise SystemExit(f"RU archive version {version!r} does not match release {tag!r}")
        expected = {name for name in files(ru)
                    if name == "version.txt" or name.startswith("local-files/")}
        if not any(n == "local-files/generic.json" or n.startswith("local-files/genericTrans/")
                   for n in expected if ru.getinfo(n).file_size):
            raise SystemExit("Missing generic translations in RU release")
        strings = json.loads(ru.read("local-files/localization.json"))
        if not any(re.search("[А-Яа-яЁё]", str(value)) for value in strings.values()):
            raise SystemExit("No Russian text found in localization.json")

        actual = files(apk, PREFIX)
        if expected != actual:
            raise SystemExit(f"Wrong translation file set in APK. Missing: {sorted(expected - actual)[:5]}, "
                             f"unexpected: {sorted(actual - expected)[:5]}")
        for name in sorted(expected):
            if apk.read(PREFIX + name) != ru.read(name):
                raise SystemExit(f"Packaged file differs from RU release {tag}: {name}")
        if not any(RU_API.encode() in apk.read(name) for name in apk.namelist() if name.endswith(".dex")):
            raise SystemExit("RU update URL missing from compiled Localify")
        print(f"Verified RU {tag}: {len(actual)} files identical to release ZIP and RU API in DEX")


if __name__ == "__main__":
    verify(*sys.argv[1:])
