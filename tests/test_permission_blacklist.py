import pytest

from mycoder.permission.blacklist import match_blacklist

BLOCKED = [
    "rm -rf /",
    "rm -fr ~",
    "rm -rf ~/",
    "sudo rm -rf /*",
    "rm -r -f $HOME",
    "Remove-Item -Recurse -Force C:\\",
    "remove-item c:\\ -recurse",
    "Remove-Item C:\\* -Recurse -Force",
    "rm -r -fo C:\\Windows",
    "Remove-Item -Recurse $env:USERPROFILE",
    "Remove-Item -Recurse -Force ~",
    "rd /s /q C:\\",
    "rmdir /s /q C:\\Users",
    "rd C:\\ /s /q",
    "del /s /q C:\\*",
    "Format-Volume -DriveLetter D",
    "format c:",
    "Clear-Disk -Number 1",
    "diskpart",
    "mkfs.ext4 /dev/sdb1",
    ":(){ :|:& };:",
    "dd if=/dev/zero of=/dev/sda",
    "echo x > /dev/sda",
    "Stop-Computer",
    "Restart-Computer -Force",
    "shutdown /s /t 0",
    "reg delete HKLM\\Software\\X /f",
    "Remove-Item -Path HKLM:\\Software\\X -Recurse",
    "bcdedit /deletevalue {current} safeboot",
    "vssadmin delete shadows /all",
    "cipher /w:C",
    "chmod -R 777 /",
    "git status; Remove-Item -Recurse -Force C:\\",
    "cd x && rm -rf /",
]

ALLOWED = [
    "rm -rf ./dist",
    "rm -rf build",
    "rm -rf /tmp/build",
    "Remove-Item -Recurse .\\build",
    "Remove-Item -Recurse -Force node_modules",
    "Remove-Item -Recurse -Force C:\\proj\\build",
    "rd /s /q build",
    "del notes.txt",
    "git status",
    "Get-ChildItem C:\\",
    "echo format",
    "echo shutdown is a word",
    "python -m pytest",
    "dir C:\\Windows",
    "Format-Table Name",
]


@pytest.mark.parametrize("command", BLOCKED)
def test_blocked(command):
    assert match_blacklist(command) is not None


@pytest.mark.parametrize("command", ALLOWED)
def test_not_blocked(command):
    assert match_blacklist(command) is None


def test_snippet_is_short():
    hit = match_blacklist("Remove-Item -Recurse -Force " + "x " * 100 + "C:\\")
    assert hit is not None and len(hit) <= 61
