# PyInstaller recipe: turns the backend into one folder `dist/suju-backend/` with a
# program `suju-backend` inside (no Python install needed). The desktop app's
# `npm run package` copies that folder into SuJu.app (desktop/scripts/package.mjs).
#
# Build (from backend/):  .venv/bin/pyinstaller --noconfirm packaging/suju-backend.spec
#
# The templates, static files and config/ go next to the code, so app/config.py's
# BACKEND_DIR (folder of the code) still finds them.
from PyInstaller.utils.hooks import collect_submodules, copy_metadata

import os
import sys

HERE = SPECPATH  # backend/packaging
ROOT = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, ROOT)  # so collect_submodules("app") can find the app package

hidden = (
    collect_submodules("app")  # includes the routers loaded by name (OPTIONAL_ROUTERS)
    + collect_submodules("uvicorn")  # uvicorn picks its loop / protocol modules at run time
    + collect_submodules("keyring.backends")
)
assert "app.main" in hidden, "app package not found; run from backend/"

a = Analysis(
    [HERE + "/entry.py"],
    pathex=[ROOT],
    datas=[
        (ROOT + "/templates", "templates"),
        (ROOT + "/static", "static"),
        (ROOT + "/config", "config"),
        *copy_metadata("keyring"),  # keyring finds the macOS Keychain backend via metadata
    ],
    hiddenimports=hidden,
    excludes=["pytest", "ruff", "tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="suju-backend", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="suju-backend")
