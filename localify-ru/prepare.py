"""Apply the RU defaults to a fresh Localify checkout before assembleRelease."""

import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
RU_API = "https://api.github.com/repos/HunterKrendel234/Gakumas-Translation-Data-RU/releases/latest"


def replace_once(path, pattern, replacement):
    text = path.read_text(encoding="utf-8")
    updated, count = re.subn(pattern, replacement, text)
    if count != 1:
        raise SystemExit(f"{path}: expected one match for {pattern!r}, found {count}")
    path.write_text(updated, encoding="utf-8")


def set_flags(path, **defaults):
    for key, value in defaults.items():
        replace_once(path, rf"(?m)^([ \t]*var\s+{key}\s*:\s*Boolean\s*=\s*)(?:true|false)\b",
                     lambda m: m[1] + json.dumps(value))


def configure(app, kotlin):
    # Localify syncs this ZIP over the merged assets *after* mergeReleaseAssets.
    # Supplying a local file keeps that task's inputs and output layout intact.
    replace_once(
        app / "build.gradle",
        r'dependencies\.add\(translationRelease\.name,\s*"chinosk6:GakumasTranslationData:[^"]+@zip"\)',
        'dependencies.add(translationRelease.name, files(rootProject.file("../ru_trans.zip")))',
    )

    set_flags(kotlin / "models/GakumasConfig.kt", enabled=True, lazyInit=True,
              replaceFont=True, replaceTexture=False, useMasterTrans=True)
    program = kotlin / "models/ProgramConfig.kt"
    # Since v3.6.6 the old flag names only occur in the migration code.
    config = program.read_text(encoding="utf-8")
    uses_text_feed = bool(re.search(r"(?m)^\s*var\s+autoCheckTextAssets\s*:", config))
    if uses_text_feed:
        set_flags(program, autoCheckTextAssets=True, useAPITextureAssets=False,
                  autoCheckComicAssets=False)
        # Both first launch and the manager's reset button use this constant.
        if not re.search(r"(?m)^\s*var\s+useAPIAssetsURL\s*:\s*String\s*=\s*"
                         r"RemoteAPIFilesChecker\.TEXT_FEED\s*,", config):
            raise SystemExit(f"{program}: expected TEXT_FEED as the default translation source")
        replace_once(kotlin / "mainUtils/RemoteAPIFilesChecker.kt",
                     r'(?m)^([ \t]*const\s+val\s+TEXT_FEED\s*=\s*)"[^"]*"',
                     lambda m: m[1] + json.dumps(RU_API))
        # RU releases use a fixed-width UTC timestamp followed by branch and commit.
        # Keep upstream ordering for numeric versions and non-text resources.
        replace_once(
            kotlin / "hookUtils/FileHotUpdater.kt",
            r"(fun\s+isUpgrade\(\s*bundled:\s*String,\s*installed:\s*String\s*\):\s*Boolean\s*\{)",
            r'''\1
        if (!texture) {
            val release = Regex("[0-9]{8}[.][0-9]{6}[.]main[.][0-9a-f]{7,40}")
            if (release.matches(bundled) && release.matches(installed))
                return bundled.take(15) > installed.take(15)
        }''',
        )
        guard = r"!TranslationArchive\.isUpgrade\("
        check_args = ""
    elif re.search(r"(?m)^\s*var\s+checkBuiltInAssets\s*:", config):
        set_flags(program, checkBuiltInAssets=False, useRemoteAssets=False,
                  useAPIAssets=True, useAPITextureAssets=False)
        replace_once(program, r'(\bvar\s+useAPIAssetsURL\s*:\s*String\s*=\s*)"[^"]*"',
                     lambda m: m[1] + json.dumps(RU_API))
        guard = r"\(remote\s*\|\|"
        check_args = "remote = true"
    else:
        raise SystemExit(f"{program}: unrecognized Localify translation settings")

    # Migrate only known Chinese built-in copies. v3.6.3 had no package marker.
    replace_once(
        kotlin / "hookUtils/FilesChecker.kt",
        rf"if\s*\(\s*!force\s*&&\s*installed\s*!=\s*null\s*&&(?=\s*{guard})",
        '''val oldBundle = when (installed?.packageId) {
            "builtin" -> installed.version == "v2.3.74" || installed.version == "v2.3.77"
            "legacy" -> installed.version == "v2.3.74"
            else -> false
        }
        if (!force && installed != null && !oldBundle &&''',
    )
    # Launching the game without the manager can skip prepareResources().
    replace_once(
        kotlin / "GakumasHookMain.kt",
        r'loadConfig\("\{\}"\)',
        '''runCatching {
                FilesChecker.initDir(activity.filesDir, modulePath)
                TranslationArchive.recover(File(activity.filesDir, localizationFilesDir))
                FilesChecker.checkFiles(%s)
            }.onFailure { Log.e(TAG, "Cannot install bundled translation", it) }
            loadConfig(SettingsStore.encode(GakumasConfig()))''' % check_args,
    )
    return uses_text_feed


def translate_resources(res):
    ru = {item.attrib["name"]: item.text for item in ET.parse(HERE / "strings.xml").findall("string")}
    if ru["default_assets_check_api"] != RU_API:
        raise SystemExit("Incorrect Russian update URL")
    source = res / "values/strings.xml"
    tree = ET.parse(source)
    strings = tree.findall("string")
    placeholders = re.compile(r"%\d+\$[a-zA-Z]")
    labels = {}
    translated = 0
    for item in strings:
        name = item.attrib["name"]
        if name == "default_texture_assets_check_api":
            # Base textures and comics now use separate feeds. Keep upstream's URL.
            continue
        if not ru.get(name):
            print(f"::warning::Missing Russian UI string: {name}")
            continue
        if sorted(placeholders.findall(item.text or "")) != sorted(placeholders.findall(ru[name])):
            print(f"::warning::Format arguments changed for {name}, keeping upstream text")
            continue
        # Reuse matching labels in MenuText, which has no Android resource IDs.
        labels[item.text] = ru[name]
        item.text = ru[name]
        translated += 1
    if not translated:
        raise SystemExit("No Russian UI strings applied")
    tree.write(source, encoding="utf-8")
    (res / "values-ru").mkdir(exist_ok=True)
    tree.write(res / "values-ru/strings.xml", encoding="utf-8")

    # Keep the RU update source even when Android selects Japanese or Chinese.
    for path in res.glob("values-*/strings.xml"):
        localized = ET.parse(path)
        api = localized.find("string[@name='default_assets_check_api']")
        if api is not None and api.text != RU_API:
            api.text = RU_API
            localized.write(path, encoding="utf-8")
    print(f"Translated {translated} Android strings")
    return ru, labels


def translate_menu(kotlin, labels):
    # The in-game menu runs in Unity's activity and cannot use the app's R.string.
    menu = {**labels, **json.loads((HERE / "menu.json").read_text(encoding="utf-8"))}
    # v3.6.6 adds an optional Traditional Chinese string after the English one.
    pattern = re.compile(r'(MenuText\(\s*"[^"]*",\s*"[^"]*",\s*)("[^"]*")(?=\s*[,)])')
    used = set()

    def translate(match):
        key = json.loads(match[2])
        if key not in menu:
            print(f"::warning::Missing in-game menu translation: {key!r}")
            return match[0]
        used.add(key)
        return match[1] + json.dumps(menu[key], ensure_ascii=False)

    for path in (kotlin / "hookUtils").glob("*.kt"):
        updated, count = pattern.subn(translate, path.read_text(encoding="utf-8"))
        if count:
            path.write_text(updated, encoding="utf-8")
    if not used:
        raise SystemExit("No MenuText entries found")
    print(f"Translated {len(used)} distinct in-game menu strings")


def translate_messages(kotlin, ru, uses_text_feed):
    hook = kotlin / "GakumasHookMain.kt"
    replace_once(hook, r'else\s*->\s*"Detected plugin version mismatch[^"]*"',
                 lambda _: 'else -> "' + ru["hook_version_mismatch_msg"] + '"')
    replace_once(hook, r'"message" to "Configuration loading failed[^"]*"(?:\s*\+\s*"[^"]*")*',
                 lambda _: '"message" to "' + ru["hook_cfg_failed_msg"] + '"')
    messages = json.loads((HERE / "messages.json").read_text(encoding="utf-8"))
    variants = messages.pop("variants")
    for name, entries in variants["text_feed" if uses_text_feed else "legacy"].items():
        messages.setdefault(name, {}).update(entries)
    messages[hook.name].update({
        "lib$nativeLibName.so loaded.": ru["hook_lib_loaded"],
        "Load native library lib$nativeLibName.so failed.": ru["hook_lib_failed"],
        "Warning": ru["hook_warning_title"],
        "OK": ru["hook_ok_btn"],
        "Exit": ru["hook_exit_btn"],
        "Error Info": ru["hook_error_info_title"],
        "Get Config Failed": ru["hook_cfg_failed_title"],
        "Info": ru["hook_info_btn"],
        "Download": ru["hook_dl_btn"],
        "https://github.com/chinosk6/gakuen-imas-localify":
            "https://github.com/HunterKrendel234/APK-gakumasu-RU/releases/latest",
    })
    for name, entries in messages.items():
        path = kotlin / name
        text = path.read_text(encoding="utf-8")
        for original, translation in entries.items():
            literal = json.dumps(original, ensure_ascii=False)
            if literal not in text:
                print(f"::warning::Kotlin string changed in {name}: {literal}")
                continue
            text = text.replace(literal, json.dumps(translation, ensure_ascii=False))
        path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    app = Path(sys.argv[1]) / "app"
    main = app / "src/main"
    kotlin = main / "java/io/github/chinosk/gakumas/localify"
    uses_text_feed = configure(app, kotlin)
    strings, labels = translate_resources(main / "res")
    translate_menu(kotlin, labels)
    translate_messages(kotlin, strings, uses_text_feed)
