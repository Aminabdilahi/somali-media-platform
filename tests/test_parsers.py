"""Parsers for package-manager output (pure functions; run on any OS)."""

from snapcast.catalog.library import detect_format, guess_arch, guess_name_version
from snapcast.detection.system_info import normalize_arch, parse_os_release
from snapcast.detection.usb import linux_mount_for, parse_mounts
from snapcast.platforms.linux.apt import (parse_dpkg_query, parse_dpkg_search, parse_policy_candidate,
                                          parse_simulation, parse_upgradable)
from snapcast.platforms.linux.appimage import name_version_from_filename
from snapcast.platforms.linux.desktop import parse_desktop_entry
from snapcast.platforms.linux.dnf import parse_check_update, parse_rpm_qa, parse_transaction
from snapcast.platforms.linux.flatpak import parse_flatpak_list, parse_remote_info_version, parse_size
from snapcast.platforms.linux.snap import parse_snap_table
from snapcast.platforms.windows.appx import humanize, parse_appx_json
from snapcast.platforms.windows.cmdline import msi_product_code, parse_uninstall_string, split_windows_cmdline
from snapcast.platforms.windows.registry import build_uninstall, entry_is_listable
from snapcast.platforms.windows.winget import parse_winget_table


def test_dpkg_query():
    out = ("vlc\t3.0.20-3build6\tamd64\t120\tUbuntu Developers <u@x>\tii \tmultimedia player\n"
           "oldpkg\t1.0\tamd64\t10\tX\trc \tremoved but config\n")
    rows = parse_dpkg_query(out)
    assert len(rows) == 1 and rows[0]["name"] == "vlc" and rows[0]["size"] == 120 * 1024


def test_dpkg_search():
    out = "vlc-bin, vlc: /usr/share/applications/vlc.desktop\ndpkg-query: no path found matching pattern x\n"
    assert parse_dpkg_search(out) == {"/usr/share/applications/vlc.desktop": "vlc-bin"}


def test_apt_upgradable_and_policy():
    out = "Listing...\nfirefox/noble-updates 126.0+build1 amd64 [upgradable from: 125.0.3+build1]\n"
    assert parse_upgradable(out) == [("firefox", "125.0.3+build1", "126.0+build1")]
    assert parse_policy_candidate("htop:\n  Installed: (none)\n  Candidate: 3.3.0-4\n") == "3.3.0-4"
    assert parse_policy_candidate("x:\n  Candidate: (none)\n") is None


def test_apt_simulation():
    out = ("Inst libfoo (1.2 Ubuntu:24.04/noble [amd64])\nInst vlc [3.0.19] (3.0.20 Ubuntu [amd64])\n"
           "Remv bar [2.0]\nConf vlc (3.0.20)\n")
    inst, rem = parse_simulation(out)
    assert inst[0] == "libfoo 1.2" and "upgrade from 3.0.19" in inst[1]
    assert rem == ["bar"]


def test_rpm_and_dnf():
    rows = parse_rpm_qa("firefox\t0:125.0-1.fc40\tx86_64\t2000\tFedora Project\tWeb browser\n"
                        "gpg-pubkey\t0:abc-1\t(none)\t0\t(none)\tkey\n")
    assert rows == [dict(name="firefox", version="125.0-1.fc40", arch="x86_64", size=2000, vendor="Fedora Project",
                         summary="Web browser")]
    cu = parse_check_update("\nfirefox.x86_64   126.0-1.fc40   updates\nkernel.x86_64 6.9.1-200.fc40 updates\n"
                            "Obsoleting Packages\nfoo.noarch 1 updates\n")
    assert cu == [("firefox", "126.0-1.fc40", "updates"), ("kernel", "6.9.1-200.fc40", "updates")]
    txn = ("Dependencies resolved.\n Package  Arch  Version  Repository  Size\n"
           "Removing:\n htop  x86_64  3.3.0-1.fc40  @fedora  400 k\n"
           "Removing dependent packages:\n htop-extra  x86_64  1-1  @fedora  2 k\nTransaction Summary\n")
    inst, rem = parse_transaction(txn)
    assert rem == ["htop 3.3.0-1.fc40", "htop-extra 1-1"] and inst == []


def test_flatpak():
    out = "org.videolan.VLC\tVLC\t3.0.21\tstable\tflathub\tuser\t95.2 MB\tx86_64\n"
    rows = parse_flatpak_list(out)
    assert rows[0]["app_id"] == "org.videolan.VLC" and rows[0]["installation"] == "user"
    assert rows[0]["size"] == 95_200_000
    assert parse_size("1,5 GB") == 1_500_000_000
    assert parse_remote_info_version("        ID: org.x.Y\n   Version: 1.2.3\n") == "1.2.3"


def test_snap_table():
    out = ("Name      Version   Rev    Tracking       Publisher   Notes\n"
           "core22    20240111  1122   latest/stable  canonical✓  base\n"
           "firefox   126.0-2   4336   latest/stable  mozilla✓    -\n")
    rows = parse_snap_table(out)
    assert [r["name"] for r in rows] == ["core22", "firefox"]
    assert rows[0]["notes"] == "base" and rows[1]["version"] == "126.0-2"


def test_winget_table():
    out = ("\r   - \r \\ \r"
           "Name                 Id                     Version     Available   Source\n"
           "-----------------------------------------------------------------------------\n"
           "Mozilla Firefox (x64) Mozilla.Firefox       125.0.3     126.0       winget\n"
           "7-Zip 23.01 (x64)    7zip.7zip              23.01                   winget\n"
           "Some ARP App         ARP\\Machine\\X64\\Foo   1.0\n"
           "2 upgrades available.\n")
    rows = parse_winget_table(out)
    ids = [r["id"] for r in rows]
    assert "7zip.7zip" in ids
    seven = next(r for r in rows if r["id"] == "7zip.7zip")
    assert seven["version"] == "23.01" and seven["source"] == "winget" and seven["available"] == ""


def test_windows_cmdline_rules():
    assert split_windows_cmdline(r'"C:\Program Files\A\u.exe" /S') == [r"C:\Program Files\A\u.exe", "/S"]
    assert split_windows_cmdline(r'a.exe "x y" z\\"q"') == ["a.exe", "x y", 'z\\q']
    assert split_windows_cmdline(r'a.exe a\"b') == ["a.exe", 'a"b']
    assert split_windows_cmdline('a.exe ""') == ["a.exe", ""]


def test_uninstall_string_unquoted_path_with_spaces():
    exists = lambda p: p == r"C:\Program Files\App\uninst.exe"  # noqa: E731
    argv = parse_uninstall_string(r"C:\Program Files\App\uninst.exe /S /D=x", exists=exists)
    assert argv == [r"C:\Program Files\App\uninst.exe", "/S", "/D=x"]


def test_msi_uninstall_built_from_product_code():
    key = "{12345678-1234-1234-1234-1234567890AB}"
    cmds, method, silent_ok = build_uninstall({"WindowsInstaller": 1, "UninstallString": "MsiExec.exe /I" + key},
                                              key, silent=True, hive="HKLM")
    assert cmds[0].argv == ["msiexec.exe", "/x", key, "/norestart", "/qn"] and cmds[0].needs_admin
    assert msi_product_code("MsiExec.exe /X{12345678-1234-1234-1234-1234567890ab}") == key


def test_registry_filtering():
    assert entry_is_listable({"DisplayName": "App", "UninstallString": "u.exe"})
    assert not entry_is_listable({"DisplayName": "KB123", "UninstallString": "u", "ParentKeyName": "Office"})
    assert not entry_is_listable({"DisplayName": "Driver", "UninstallString": "u", "SystemComponent": 1})
    assert not entry_is_listable({"UninstallString": "u"})


def test_appx():
    rows = parse_appx_json('{"Name":"Microsoft.WindowsCalculator","PackageFullName":"Microsoft.WindowsCalculator_1_x64__8w"}')
    assert rows[0]["Name"] == "Microsoft.WindowsCalculator"
    assert humanize("Microsoft.WindowsCalculator") == "Windows Calculator"
    assert parse_appx_json("garbage") == []


def test_desktop_entry():
    e = parse_desktop_entry("[Desktop Entry]\nName=VLC\nName[de]=VLC-DE\nExec=vlc %U\nNoDisplay=false\n"
                            "[Desktop Action new]\nName=Other\n")
    assert e.name == "VLC" and e.exec == "vlc %U" and not e.no_display


def test_os_release_and_arch():
    d = parse_os_release('NAME="Linux Mint"\nVERSION="21.3 (Virginia)"\nID=linuxmint\nID_LIKE="ubuntu debian"\n')
    assert d["NAME"] == "Linux Mint" and d["ID_LIKE"] == "ubuntu debian"
    assert normalize_arch("AMD64").value == "x64"
    assert normalize_arch("aarch64").value == "arm64"
    assert normalize_arch("i686").value == "x86"


def test_mounts():
    mounts = parse_mounts("/dev/sda1 / ext4 rw 0 0\n/dev/sdb1 /media/me/MY\\040USB vfat rw 0 0\n")
    assert mounts[1][1] == "/media/me/MY USB"
    from pathlib import Path

    dev, mp, fs = linux_mount_for(Path("/media/me/MY USB/SnapCast"), mounts)
    assert (dev, mp, fs) == ("/dev/sdb1", "/media/me/MY USB", "vfat")


def test_library_filename_heuristics():
    assert detect_format("VLC-3.0.21-win64.exe", "windows") == "exe"
    assert detect_format("tool.tar.gz", "linux") == "portable-tar"
    assert detect_format("notes.txt", "linux") is None
    assert detect_format("setup.exe", "linux") is None
    assert guess_arch("app-x86_64.AppImage") == "x64" and guess_arch("tool-win32.exe") == "x86"
    assert guess_name_version("vlc-3.0.21-win64.exe") == ("vlc", "3.0.21")
    assert name_version_from_filename("Krita-5.2.2-x86_64.appimage") == ("Krita", "5.2.2")
