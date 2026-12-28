# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for OpenScholar Studio standalone Windows executable."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
SRC = ROOT / "src"

datas = [
    (str(SRC / "openscholar_mcp" / "studio" / "static"), "openscholar_mcp/studio/static"),
    (str(SRC / "openscholar_mcp" / "assets"), "openscholar_mcp/assets"),
]

ppt_master_skill = ROOT / "engines" / "ppt-master" / "skills" / "ppt-master"
if ppt_master_skill.is_dir():
    datas.append((str(ppt_master_skill), "engines/ppt-master/skills/ppt-master"))

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("starlette")
    + collect_submodules("openscholar_mcp")
    + [
        "aiosqlite",
        "httpx",
        "pydantic_settings",
        "pptx",
        "PIL",
        "pypdf",
        "webview",
    ]
)

a = Analysis(
    [str(SRC / "openscholar_mcp" / "studio" / "desktop.py")],
    pathex=[str(SRC)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="OpenScholarStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    icon=str(ROOT / "packaging" / "app_icon.ico"),
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
