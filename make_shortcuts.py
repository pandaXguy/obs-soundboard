"""Creates Soundboard shortcuts (this folder, Desktop, Start menu) with the app's icon.

Each shortcut carries the same AppUserModelID the running app uses, so Windows
links the taskbar button to the shortcut and pinning keeps the icon.
Run it again if you move this folder.
"""

import os
import shutil
import sys

import pythoncom
from win32com.client import Dispatch
from win32com.propsys import propsys, pscon
from win32com.shell import shellcon

from soundboard import APP_ID, ICON_PATH

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "soundboard.py")


def pythonw():
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return exe if os.path.exists(exe) else shutil.which("pythonw")


def make_shortcut(path):
    shell = Dispatch("WScript.Shell")
    link = shell.CreateShortcut(path)
    link.TargetPath = pythonw()
    link.Arguments = f'"{SCRIPT}"'
    link.WorkingDirectory = HERE
    link.IconLocation = f"{ICON_PATH},0"
    link.Description = "Soundboard"
    link.Save()

    store = propsys.SHGetPropertyStoreFromParsingName(path, None, shellcon.GPS_READWRITE,
                                                      propsys.IID_IPropertyStore)
    store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
    store.Commit()


def main():
    shell = Dispatch("WScript.Shell")
    targets = [
        os.path.join(HERE, "Soundboard.lnk"),
        os.path.join(shell.SpecialFolders("Desktop"), "Soundboard.lnk"),
        os.path.join(shell.SpecialFolders("Programs"), "Soundboard.lnk"),  # Start menu
    ]
    for path in targets:
        make_shortcut(path)
        print("Created", path)


if __name__ == "__main__":
    main()
