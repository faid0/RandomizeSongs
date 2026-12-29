#!/usr/bin/env python3
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess


# --------------------------------------------------
# Configuration
# --------------------------------------------------

HOST_NAME = "randomizesongs_host"
FIREFOX_EXTENSION_ID = "randomizesongs@randomizeme.local"

BACKEND_DIR = Path(__file__).resolve().parent
HOST_SCRIPT = BACKEND_DIR / "native_host" / "host.py"

HOME = Path.home()

# Standard Linux Firefox path
FIREFOX_PRIMARY_TARGET = (
    HOME / ".mozilla" / "native-messaging-hosts" / f"{HOST_NAME}.json"
)

# Additional Linux Gecko/sandboxed browser paths (installed if parent profile exists)
EXTRA_GECKO_TARGETS = [
    (
        HOME / "snap" / "firefox" / "common" / ".mozilla",
        HOME / "snap" / "firefox" / "common" / ".mozilla" / "native-messaging-hosts" / f"{HOST_NAME}.json",
    ),
    (
        HOME / ".var" / "app" / "org.mozilla.firefox" / ".mozilla",
        HOME / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "native-messaging-hosts" / f"{HOST_NAME}.json",
    ),
    (
        HOME / ".librewolf",
        HOME / ".librewolf" / "native-messaging-hosts" / f"{HOST_NAME}.json",
    ),
    (
        HOME / ".zen",
        HOME / ".zen" / "native-messaging-hosts" / f"{HOST_NAME}.json",
    ),
    (
        HOME / ".floorp",
        HOME / ".floorp" / "native-messaging-hosts" / f"{HOST_NAME}.json",
    ),
]

CHROME_TARGETS = [
    HOME / ".config" / "google-chrome" / "NativeMessagingHosts" / f"{HOST_NAME}.json",
    HOME / ".config" / "chromium" / "NativeMessagingHosts" / f"{HOST_NAME}.json",
]

WIN_FIREFOX_REG_KEY = rf"HKCU\Software\Mozilla\NativeMessagingHosts\{HOST_NAME}"
WIN_CHROME_REG_KEY = rf"HKCU\Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}"


# --------------------------------------------------
# WSL / Windows helpers
# --------------------------------------------------

def is_wsl() -> bool:
    if os.getenv("WSL_DISTRO_NAME"):
        return True
    try:
        return "microsoft" in Path("/proc/version").read_text().lower()
    except OSError:
        return False


def _windows_cwd() -> str | None:
    return "/mnt/c" if Path("/mnt/c").exists() else None


def _get_windows_localappdata() -> tuple[str, Path] | None:
    cmd_exe = shutil.which("cmd.exe")
    wslpath = shutil.which("wslpath")
    if not cmd_exe or not wslpath:
        return None

    win_dir = subprocess.check_output(
        [cmd_exe, "/c", "echo", "%LOCALAPPDATA%"],
        cwd=_windows_cwd(),
        text=True,
        stderr=subprocess.DEVNULL,
    ).strip()

    if not win_dir or win_dir == "%LOCALAPPDATA%":
        return None

    wsl_dir = subprocess.check_output(
        [wslpath, "-u", win_dir],
        text=True,
    ).strip()
    return win_dir, Path(wsl_dir)


def install_wsl_windows_host(chrome_id: str | None = None) -> None:
    reg_exe = shutil.which("reg.exe")
    if not reg_exe:
        print("WSL detected, but reg.exe was not found in PATH; skipping Windows registration.")
        return

    local_app_data = _get_windows_localappdata()
    if local_app_data is None:
        print("WSL detected, but could not resolve Windows %LOCALAPPDATA%; skipping Windows registration.")
        return

    win_base, wsl_base = local_app_data
    wsl_install_dir = wsl_base / "RandomizeSongs"
    wsl_install_dir.mkdir(parents=True, exist_ok=True)
    win_install_dir = f"{win_base}\\RandomizeSongs"

    distro = os.getenv("WSL_DISTRO_NAME")
    distro_args = f"-d {distro} " if distro else ""
    bat_content = f"@echo off\r\nwsl.exe {distro_args}-- {HOST_SCRIPT}\r\n"

    wsl_bat = wsl_install_dir / "host.bat"
    wsl_bat.write_bytes(bat_content.encode("utf-8"))
    win_bat = f"{win_install_dir}\\host.bat"

    firefox_manifest = {
        "name": HOST_NAME,
        "description": "Auto-starts the RandomizeSongs local backend in WSL",
        "path": win_bat,
        "type": "stdio",
        "allowed_extensions": [FIREFOX_EXTENSION_ID],
    }

    wsl_ff_manifest = wsl_install_dir / f"{HOST_NAME}.json"
    write_manifest(wsl_ff_manifest, firefox_manifest)
    win_ff_manifest = f"{win_install_dir}\\{HOST_NAME}.json"

    subprocess.run(
        [
            reg_exe,
            "add",
            WIN_FIREFOX_REG_KEY,
            "/ve",
            "/t",
            "REG_SZ",
            "/d",
            win_ff_manifest,
            "/f",
        ],
        cwd=_windows_cwd(),
        check=True,
        stdout=subprocess.DEVNULL,
    )
    print(f"Registered Windows Firefox native host in Registry: {WIN_FIREFOX_REG_KEY}")

    if chrome_id:
        chrome_manifest = {
            "name": HOST_NAME,
            "description": "Auto-starts the RandomizeSongs local backend in WSL",
            "path": win_bat,
            "type": "stdio",
            "allowed_origins": [f"chrome-extension://{chrome_id}/"],
        }
        wsl_chrome_manifest = wsl_install_dir / f"{HOST_NAME}_chrome.json"
        write_manifest(wsl_chrome_manifest, chrome_manifest)
        win_chrome_manifest = f"{win_install_dir}\\{HOST_NAME}_chrome.json"

        subprocess.run(
            [
                reg_exe,
                "add",
                WIN_CHROME_REG_KEY,
                "/ve",
                "/t",
                "REG_SZ",
                "/d",
                win_chrome_manifest,
                "/f",
            ],
            cwd=_windows_cwd(),
            check=True,
            stdout=subprocess.DEVNULL,
        )
        print(f"Registered Windows Chrome native host in Registry: {WIN_CHROME_REG_KEY}")


def uninstall_wsl_windows_host() -> None:
    reg_exe = shutil.which("reg.exe")
    if reg_exe:
        for key in [WIN_FIREFOX_REG_KEY, WIN_CHROME_REG_KEY]:
            subprocess.run(
                [reg_exe, "delete", key, "/f"],
                cwd=_windows_cwd(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    local_app_data = _get_windows_localappdata()
    if local_app_data is not None:
        _, wsl_base = local_app_data
        install_dir = wsl_base / "RandomizeSongs"
        for filename in ["host.bat", f"{HOST_NAME}.json", f"{HOST_NAME}_chrome.json"]:
            target = install_dir / filename
            if target.exists():
                target.unlink()
                print(f"Removed: {target}")


# --------------------------------------------------
# Installer
# --------------------------------------------------

def write_manifest(target: Path, payload: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"Installed native host manifest: {target}")


def install(chrome_id: str | None = None) -> None:
    # Ensure host.py is executable
    mode = HOST_SCRIPT.stat().st_mode
    HOST_SCRIPT.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    firefox_manifest = {
        "name": HOST_NAME,
        "description": "Auto-starts the RandomizeSongs local backend",
        "path": str(HOST_SCRIPT),
        "type": "stdio",
        "allowed_extensions": [FIREFOX_EXTENSION_ID],
    }

    write_manifest(FIREFOX_PRIMARY_TARGET, firefox_manifest)

    for probe_dir, target in EXTRA_GECKO_TARGETS:
        if probe_dir.exists():
            write_manifest(target, firefox_manifest)

    if chrome_id:
        chrome_manifest = {
            "name": HOST_NAME,
            "description": "Auto-starts the RandomizeSongs local backend",
            "path": str(HOST_SCRIPT),
            "type": "stdio",
            "allowed_origins": [f"chrome-extension://{chrome_id}/"],
        }
        for target in CHROME_TARGETS:
            write_manifest(target, chrome_manifest)

    if is_wsl():
        print("WSL detected — registering Windows Native Messaging host...")
        install_wsl_windows_host(chrome_id=chrome_id)

    if not chrome_id:
        print(
            "Tip: pass --chrome-id <extension-id> to also register for Chrome/Chromium."
        )


def uninstall() -> None:
    all_targets = [
        FIREFOX_PRIMARY_TARGET,
        *[target for _, target in EXTRA_GECKO_TARGETS],
        *CHROME_TARGETS,
    ]
    for target in all_targets:
        if target.exists():
            target.unlink()
            print(f"Removed: {target}")

    if is_wsl():
        uninstall_wsl_windows_host()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Register RandomizeSongs native messaging host so the extension can auto-start the backend."
    )
    parser.add_argument(
        "--chrome-id",
        help="Optional Chrome/Chromium extension ID from chrome://extensions",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove installed native host manifests",
    )
    args = parser.parse_args()

    if args.uninstall:
        uninstall()
    else:
        install(chrome_id=args.chrome_id)


if __name__ == "__main__":
    main()
