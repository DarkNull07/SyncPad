"""Builds the Windows download: host/.venv/Scripts/python host/build_release.py"""
import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

HOST = Path(__file__).resolve().parent
ROOT = HOST.parent
sys.path.insert(0, str(HOST))
from syncpad import __version__  # noqa: E402

OUT = ROOT / "dist" / "release"
WORK = HOST / "build"


def version_file() -> Path:
    n = tuple(int(x) for x in __version__.split(".")) + (0,)
    p = WORK / "version.txt"
    p.parent.mkdir(parents=True, exist_ok=True)
    s = {"CompanyName": "SyncPad", "FileDescription": "SyncPad", "FileVersion": __version__, "InternalName": "SyncPad",
         "LegalCopyright": "Copyright (c) 2026 DarkNull07. MIT License.", "OriginalFilename": "SyncPad.exe",
         "ProductName": "SyncPad", "ProductVersion": __version__}
    rows = ", ".join(f"StringStruct({k!r}, {v!r})" for k, v in s.items())
    p.write_text(f"VSVersionInfo(ffi=FixedFileInfo(filevers={n}, prodvers={n}, mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)), "
                 f"kids=[StringFileInfo([StringTable('040904B0', [{rows}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])", "utf-8")
    return p


# iroh's library is found by name at run time; pywebview brings its WebView2 loader DLLs, its JS and pythonnet.
# The page itself goes to syncpad/webui inside the bundle, where webapp.WEBUI looks for it (sys._MEIPASS).
HEAD = """from PyInstaller.utils.hooks import collect_all
D, B, H = [], [], []
for pkg in ("iroh", "webview", "clr_loader", "pythonnet"):
    try:
        d, b, h = collect_all(pkg)
    except Exception:
        continue
    D += d; B += b; H += h
H += ["clr"]
D += [({webui!r}, "syncpad/webui")]
"""

SPEC = """
a = Analysis([{script!r}], pathex=[{host!r}], binaries=B, datas=D, excludes={excludes!r},
             hiddenimports=H + ["pystray._win32", "PIL._tkinter_finder"])
# Unpacked again at every start, and looked through by the virus scanner: leave out what is never read.
unused = ("_tcl_data/tzdata/", "_tcl_data/msgs/", "_tk_data/msgs/", "_tk_data/demos/", "_tk_data/images/", "iroh-")
a.datas = [d for d in a.datas if not d[0].replace("\\\\", "/").startswith(unused) or "dist-info/licenses" in d[0].replace("\\\\", "/")]
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, *([a.binaries, a.datas] if {onefile} else []), exclude_binaries=not {onefile}, name="SyncPad",
          console=False, upx=False, icon={icon!r}, version={version!r})
if not {onefile}:
    COLLECT(exe, a.binaries, a.datas, name="SyncPad", upx=False)
"""


def build(onefile: bool):
    """The single file is the simple download. The folder starts faster and is what the zip holds."""
    spec = WORK / ("one.spec" if onefile else "folder.spec")
    version = str(version_file())
    # iroh's library, for reaching the laptop from other networks, is found by name at run time.
    spec.write_text(HEAD.format(webui=str(HOST / "syncpad" / "webui"))
        # Link's input layer: hooks, Raw Input and the panic chord on their own thread (linkinput.find_dll).
        + f"B += [({str(HOST / 'syncpad' / 'bin' / 'syncpad_input.dll')!r}, 'bin')]\n" + SPEC.format(
        script=str(HOST / "syncpad_host.py"), host=str(HOST), onefile=onefile, icon=str(HOST / "syncpad.ico"), version=version,
        excludes=["numpy", "PIL._avif", "PIL._imagingft", "PIL._imagingcms", "unittest", "pydoc", "pip", "setuptools"]), "utf-8")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", str(OUT),
                    "--workpath", str(WORK / ("one" if onefile else "folder")), str(spec)], check=True, cwd=HOST)


def main():
    from syncpad.ui import icon_image
    icon_image(256).save(HOST / "syncpad.ico", sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
    build(onefile=True)
    build(onefile=False)
    app = OUT / "SyncPad"
    for n in ("LICENSE", "THIRD_PARTY.md"):
        (app / n).write_bytes((ROOT / n).read_bytes())
    z = OUT / "SyncPad-windows.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as f:
        for p in sorted(app.rglob("*")):
            if p.is_file():
                f.write(p, p.relative_to(OUT))
    sums = []
    for p in (OUT / "SyncPad.exe", OUT / "SyncPad.apk", z):
        if p.exists():
            sums.append(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}")
    (OUT / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", "utf-8", newline=chr(10))
    print("\n".join(sums))


if __name__ == "__main__":
    main()
