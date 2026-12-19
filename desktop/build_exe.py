"""
Build script for the self-contained KAI Sanctuary CRM Windows executable (KAI-CRM.exe).

Usage:
    python desktop/build_exe.py                    # Full Next.js + PyInstaller build
    python desktop/build_exe.py --skip-next-build  # Reuse existing .next/standalone
    python desktop/build_exe.py --zip              # Also create dist/KAI-CRM-Windows-x64.zip
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
DESKTOP_DIR = REPO_ROOT / "desktop"
BUILD_DIR = REPO_ROOT / "build"
STAGE_DIR = BUILD_DIR / "desktop_stage"
DIST_DIR = REPO_ROOT / "dist"
APP_DIST_DIR = DIST_DIR / "KAI-CRM"


def generate_square_icon() -> tuple[Path, Path]:
    """Generates a razor-sharp multi-resolution square .ico and splash .png from public/kai-logo.png."""
    src_logo = REPO_ROOT / "public" / "kai-logo.png"
    if not src_logo.is_file():
        raise FileNotFoundError(f"Logo source not found: {src_logo}")

    dst_png = DESKTOP_DIR / "kai-logo.png"
    dst_ico = DESKTOP_DIR / "kai-crm.ico"
    shutil.copy2(src_logo, dst_png)

    im = Image.open(src_logo).convert("RGBA")
    side = max(im.width, im.height)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    offset = ((side - im.width) // 2, (side - im.height) // 2)
    canvas.paste(im, offset, im)

    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    canvas.save(dst_ico, format="ICO", sizes=sizes)
    print(f"[build] Generated square multi-res icon: {dst_ico}")
    return dst_ico, dst_png


def build_nextjs_standalone() -> None:
    """Runs `npm run build` to produce .next/standalone and .next/static."""
    print("[build] Running Next.js production build (standalone output)...")
    env = os.environ.copy()
    env.pop("VERCEL", None)
    env["NEXT_TELEMETRY_DISABLED"] = "1"
    env.setdefault("FASTAPI_BACKEND_URL", "http://127.0.0.1:8972")

    npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm_cmd, "run", "build"], cwd=str(REPO_ROOT), env=env, check=True)


def _ignore_env_files(_directory: str, names: list[str]) -> set[str]:
    """Never bake developer .env secrets into the distributable executable."""
    ignored: set[str] = set()
    for name in names:
        if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
            ignored.add(name)
    return ignored


def stage_next_runtime() -> Path:
    """Prepares the self-contained Next.js standalone runtime (server.js + static + public + node.exe)."""
    standalone_src = REPO_ROOT / ".next" / "standalone"
    static_src = REPO_ROOT / ".next" / "static"
    public_src = REPO_ROOT / "public"

    if not (standalone_src / "server.js").is_file():
        raise FileNotFoundError(
            f"Next.js standalone server not found at {standalone_src / 'server.js'}. "
            "Run without --skip-next-build first."
        )

    node_bin = shutil.which("node")
    if not node_bin:
        raise FileNotFoundError("Could not locate `node` on PATH to bundle node.exe.")

    next_stage = STAGE_DIR / "next_runtime"
    if next_stage.exists():
        shutil.rmtree(next_stage)
    next_stage.parent.mkdir(parents=True, exist_ok=True)

    print(f"[build] Staging standalone Next.js runtime -> {next_stage}")
    shutil.copytree(standalone_src, next_stage, ignore=_ignore_env_files)
    shutil.copytree(static_src, next_stage / ".next" / "static", dirs_exist_ok=True)
    shutil.copytree(public_src, next_stage / "public", dirs_exist_ok=True)

    node_dst = next_stage / ("node.exe" if os.name == "nt" else "node")
    shutil.copy2(node_bin, node_dst)
    print(f"[build] Bundled Node.js runtime: {node_dst} ({node_dst.stat().st_size / (1024 * 1024):.1f} MB)")
    return next_stage


def run_pyinstaller(icon_path: Path, logo_png: Path) -> None:
    """Compiles desktop/launcher.py + FastAPI backend + WebView2 into dist/KAI-CRM/KAI-CRM.exe."""
    sep = ";" if os.name == "nt" else ":"

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name", "KAI-CRM",
        "--icon", str(icon_path),
        "--distpath", str(DIST_DIR),
        "--workpath", str(BUILD_DIR / "pyinstaller_work"),
        "--specpath", str(BUILD_DIR),
        "--paths", str(REPO_ROOT),
        "--add-data", f"{icon_path}{sep}desktop",
        "--add-data", f"{logo_png}{sep}desktop",
        # Application packages
        "--collect-submodules", "backend",
        "--collect-submodules", "desktop",
        # Native desktop WebView2 & .NET bridge
        "--collect-all", "webview",
        "--collect-all", "clr_loader",
        "--collect-all", "pythonnet",
        # Crypto / Argon2 native CFFI bindings
        "--collect-all", "argon2",
        "--hidden-import", "_cffi_backend",
        "--hidden-import", "cffi",
        # FastAPI / Uvicorn / Pydantic / SQLAlchemy / HTTPX stack
        "--collect-submodules", "uvicorn",
        "--collect-submodules", "starlette",
        "--collect-submodules", "fastapi",
        "--collect-submodules", "pydantic",
        "--collect-submodules", "pydantic_settings",
        "--collect-submodules", "email_validator",
        "--collect-submodules", "sqlalchemy",
        "--collect-submodules", "psycopg2",
        "--collect-submodules", "httpx",
        "--collect-submodules", "httpcore",
        "--collect-submodules", "anyio",
        "--collect-submodules", "multipart",
        "--collect-submodules", "pypdf",
        "--collect-all", "rapidfuzz",
        "--hidden-import", "jwt",
        "--hidden-import", "bs4",
        "--hidden-import", "requests",
        "--hidden-import", "twilio",
        "--hidden-import", "sqlite3",
        "--hidden-import", "uvicorn.logging",
        "--hidden-import", "uvicorn.loops.auto",
        "--hidden-import", "uvicorn.protocols.http.auto",
        "--hidden-import", "uvicorn.protocols.websockets.auto",
        "--hidden-import", "uvicorn.lifespan.on",
        # Exclude test suites and unrelated heavy global packages (ML/data/browser libs)
        # so the desktop executable stays lean (~180 MB) and avoids plugin hooks like logfire.
        "--exclude-module", "pytest",
        "--exclude-module", "logfire",
        "--exclude-module", "_logfire_sdk",
        "--exclude-module", "grpc",
        "--exclude-module", "google",
        "--exclude-module", "torch",
        "--exclude-module", "torchvision",
        "--exclude-module", "torchaudio",
        "--exclude-module", "bitsandbytes",
        "--exclude-module", "polars",
        "--exclude-module", "_polars_runtime_32",
        "--exclude-module", "cv2",
        "--exclude-module", "spacy",
        "--exclude-module", "thinc",
        "--exclude-module", "blis",
        "--exclude-module", "pyarrow",
        "--exclude-module", "scipy",
        "--exclude-module", "numpy",
        "--exclude-module", "pandas",
        "--exclude-module", "matplotlib",
        "--exclude-module", "sklearn",
        "--exclude-module", "transformers",
        "--exclude-module", "tokenizers",
        "--exclude-module", "huggingface_hub",
        "--exclude-module", "hf_xet",
        "--exclude-module", "onnxruntime",
        "--exclude-module", "tensorflow",
        "--exclude-module", "keras",
        "--exclude-module", "PIL",
        "--exclude-module", "yt_dlp",
        "--exclude-module", "curl_cffi",
        "--exclude-module", "primp",
        "--exclude-module", "botocore",
        "--exclude-module", "boto3",
        "--exclude-module", "playwright",
        "--exclude-module", "selenium",
        "--exclude-module", "PyQt5",
        "--exclude-module", "PyQt6",
        "--exclude-module", "PySide2",
        "--exclude-module", "PySide6",
        "--exclude-module", "tkinter",
        "--exclude-module", "IPython",
        "--exclude-module", "jupyter",
        "--exclude-module", "notebook",
        "--exclude-module", "lxml",
        "--exclude-module", "openai",
        "--exclude-module", "anthropic",
        "--exclude-module", "litellm",
        "--exclude-module", "langchain",
        "--exclude-module", "chromadb",
        "--exclude-module", "qdrant_client",
        "--exclude-module", "neo4j",
        "--exclude-module", "redis",
        "--exclude-module", "celery",
        "--exclude-module", "backend.conftest",
        "--exclude-module", "backend.test_api",
        "--exclude-module", "backend.test_mapping_llm",
        "--exclude-module", "backend.test_portal_session",
        "--exclude-module", "backend.test_staff_access",
        "--exclude-module", "backend.sidecar.test_crm_e2e_pipeline",
        "--exclude-module", "backend.sidecar.test_portal_stress",
        "--exclude-module", "backend.sidecar.test_round3_deep_adversarial",
        "--exclude-module", "backend.sidecar.test_expanded_edge_cases",
        "--exclude-module", "backend.sidecar.test_guest_portal_lifecycle",
        "--exclude-module", "backend.sidecar.test_drafts_execution",
        "--exclude-module", "backend.sidecar.test_system_hardening",
        "--exclude-module", "backend.sidecar.test_voice_allergy",
        "--exclude-module", "backend.sidecar.test_voice_and_continuity",
        "--exclude-module", "backend.sidecar.test_suggested_plan",
        str(DESKTOP_DIR / "launcher.py"),
    ]

    print("[build] Running PyInstaller to build KAI-CRM.exe...")
    subprocess.run(cmd, cwd=str(REPO_ROOT), check=True)


def assemble_distribution(next_stage: Path) -> None:
    """Copies the staged Next.js runtime into dist/KAI-CRM/_internal/next_runtime and adds helpers."""
    internal_dir = APP_DIST_DIR / "_internal"
    if not internal_dir.is_dir():
        raise RuntimeError(f"Expected PyInstaller _internal directory at {internal_dir}")

    target_next = internal_dir / "next_runtime"
    if target_next.exists():
        shutil.rmtree(target_next)
    shutil.copytree(next_stage, target_next)
    print(f"[build] Installed bundled Next.js runtime -> {target_next}")

    readme_text = """KAI Wellness Retreats — Sovereign CRM (Desktop Edition)
======================================================

HOW TO RUN
----------
1. Double-click `KAI-CRM.exe` to launch the desktop application.
   (No Docker, terminal, Python, or Node.js installation is required.)
2. Optional: Double-click `Create-Desktop-Shortcut.vbs` once to add a
   "KAI Sanctuary CRM" icon to your Windows Desktop and Start Menu.

FIRST-TIME SIGN IN
------------------
- Default Admin Email:    admin@kaiwellnessretreats.com
- Default Admin Password: kai_admin_2026
  (You can change your password or add staff accounts inside the CRM
   under Staff Access, or customize credentials in `.env`.)

DATA & CONFIGURATION
--------------------
All your CRM data, SQLite database, uploads, and logs are safely stored in:
  %LOCALAPPDATA%\\KAI-CRM\\

To connect to a live cloud PostgreSQL (Neon) database, enable Groq AI
Concierge, or enable live Resend/SMTP email dispatch:
- Open `Tools -> Open Configuration (.env)` from the top menu bar, OR
- Place a custom `.env` file directly next to `KAI-CRM.exe` and restart.

KEEPING THE FOLDER INTACT
-------------------------
Keep `KAI-CRM.exe` and the `_internal` folder together in the same directory
when moving or sharing the application.
"""
    (APP_DIST_DIR / "README.txt").write_text(readme_text, encoding="utf-8")

    shortcut_vbs = r'''Set oWS = WScript.CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
sDir = fso.GetParentFolderName(WScript.ScriptFullName)
sExe = sDir & "\KAI-CRM.exe"
sIco = sDir & "\_internal\desktop\kai-crm.ico"

If Not fso.FileExists(sExe) Then
  MsgBox "Could not find KAI-CRM.exe in " & sDir, vbCritical, "KAI Sanctuary CRM"
  WScript.Quit 1
End If

' Desktop shortcut
sDesktop = oWS.SpecialFolders("Desktop")
Set oLink = oWS.CreateShortcut(sDesktop & "\KAI Sanctuary CRM.lnk")
oLink.TargetPath = sExe
oLink.WorkingDirectory = sDir
oLink.Description = "KAI Wellness Retreats — Sovereign Travel CRM"
If fso.FileExists(sIco) Then oLink.IconLocation = sIco
oLink.Save

' Start Menu shortcut
sPrograms = oWS.SpecialFolders("Programs")
Set oStart = oWS.CreateShortcut(sPrograms & "\KAI Sanctuary CRM.lnk")
oStart.TargetPath = sExe
oStart.WorkingDirectory = sDir
oStart.Description = "KAI Wellness Retreats — Sovereign Travel CRM"
If fso.FileExists(sIco) Then oStart.IconLocation = sIco
oStart.Save

MsgBox "Created 'KAI Sanctuary CRM' shortcuts on your Desktop and Start Menu!", vbInformation, "KAI Sanctuary CRM"
'''
    (APP_DIST_DIR / "Create-Desktop-Shortcut.vbs").write_text(shortcut_vbs, encoding="utf-8")


def create_portable_zip() -> Path:
    zip_base = DIST_DIR / "KAI-CRM-Windows-x64"
    archive_path = Path(shutil.make_archive(str(zip_base), "zip", root_dir=str(DIST_DIR), base_dir="KAI-CRM"))
    print(f"[build] Created portable archive: {archive_path} ({archive_path.stat().st_size / (1024 * 1024):.1f} MB)")
    return archive_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build KAI-CRM.exe Windows desktop executable.")
    parser.add_argument("--skip-next-build", action="store_true", help="Skip `npm run build` and reuse .next/standalone.")
    parser.add_argument("--zip", action="store_true", help="Also package dist/KAI-CRM-Windows-x64.zip.")
    args = parser.parse_args()

    icon_path, logo_png = generate_square_icon()
    if not args.skip_next_build:
        build_nextjs_standalone()
    next_stage = stage_next_runtime()
    run_pyinstaller(icon_path, logo_png)
    assemble_distribution(next_stage)

    exe_path = APP_DIST_DIR / "KAI-CRM.exe"
    total_mb = sum(f.stat().st_size for f in APP_DIST_DIR.rglob("*") if f.is_file()) / (1024 * 1024)
    print(f"\n[build] SUCCESS! Executable ready at: {exe_path}")
    print(f"[build] Total self-contained package size: {total_mb:.1f} MB")

    if args.zip:
        create_portable_zip()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
