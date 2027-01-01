"""Compile the C# splash helper and embed pre-rendered static skins."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent


FRAMEWORK = Path(os.environ["SystemRoot"]) / "Microsoft.NET"
CSC = next((path for folder in ("Framework64", "Framework")
            if (path := FRAMEWORK / folder / "v4.0.30319/csc.exe").is_file()), None)
SOURCE = TOOLS / "BiliFlowSplash.cs"
BUILDS = ROOT / "build" / "splash"
SKINS = BUILDS / "skins"
ASSET = ROOT / "bilibili_downloader/gui/assets/xiaoliu_idle.png"
SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)
THEMES = (0, 1, 2, 3)


def compile_helper(out: Path, resources: list[tuple[Path, str]] | None = None):
    args = [
        str(CSC), "/nologo", "/target:winexe", "/optimize+", "/platform:anycpu",
        "/r:System.Drawing.dll", f"/out:{out}", str(SOURCE),
    ]
    for path, name in resources or []:
        args.append(f"/resource:{path},{name}")
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(result.stdout + result.stderr)
    warnings = [line for line in (result.stdout + result.stderr).splitlines() if "warning" in line.lower()]
    if warnings:
        print("\n".join(warnings[:5]))
    print("compiled", out, out.stat().st_size)


def main():
    if CSC is None:
        print("BiliFlowSplash requires the .NET Framework 4 C# compiler. Building without the startup card.")
        raise SystemExit(3)
    BUILDS.mkdir(parents=True, exist_ok=True)
    SKINS.mkdir(parents=True, exist_ok=True)
    base = BUILDS / "BiliFlowSplash-base.exe"
    compile_helper(base)
    resources = []
    for theme in THEMES:
        for scale in SCALES:
            percent = int(round(scale * 100))
            width = int(round(360 * scale))
            height = int(round(276 * scale))
            out = SKINS / f"skin_{theme}_{percent}.png"
            cmd = [
                str(base), "--skin", str(out),
                "--width", str(width), "--height", str(height),
                "--scale", f"{scale:.4f}", "--theme", str(theme),
                "--assets", str(ASSET),
            ]
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode != 0 or not out.exists():
                raise SystemExit(f"skin failed {theme} {scale}: {result.returncode} {result.stdout} {result.stderr}")
            resources.append((out, f"BiliFlowSplash.skins.skin_{theme}_{percent}.png"))
    final = BUILDS / "BiliFlowSplash.exe"
    compile_helper(final, resources)
    print("skins", len(resources))


if __name__ == "__main__":
    main()
