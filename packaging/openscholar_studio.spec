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
        # Stdlib modules dynamically loaded by ppt-master scripts via runpy
        "argparse",
        "ast",
        "atexit",
        "base64",
        "binascii",
        "bisect",
        "codecs",
        "collections",
        "colorsys",
        "concurrent.futures",
        "copy",
        "csv",
        "ctypes",
        "dataclasses",
        "datetime",
        "decimal",
        "difflib",
        "enum",
        "errno",
        "filecmp",
        "fractions",
        "functools",
        "glob",
        "graphlib",
        "gzip",
        "hashlib",
        "heapq",
        "html",
        "http",
        "importlib",
        "inspect",
        "io",
        "ipaddress",
        "itertools",
        "json",
        "logging",
        "math",
        "mimetypes",
        "operator",
        "pathlib",
        "platform",
        "random",
        "re",
        "secrets",
        "shlex",
        "shutil",
        "signal",
        "socket",
        "ssl",
        "stat",
        "statistics",
        "string",
        "struct",
        "subprocess",
        "tempfile",
        "threading",
        "time",
        "traceback",
        "types",
        "typing",
        "unicodedata",
        "urllib",
        "uuid",
        "warnings",
        "xml.dom",
        "xml.dom.minidom",
        "xml.etree.ElementTree",
        "xml.sax",
        "xml.sax.saxutils",
        "zipfile",
        "zlib",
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
