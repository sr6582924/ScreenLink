import argparse
import os
from pathlib import Path
import subprocess
import sys
import venv


ROOT = Path(__file__).resolve().parent


def run(arguments):
    subprocess.run(arguments, cwd=ROOT, check=True)


def inside_project(path):
    resolved = (ROOT / path).resolve()
    if resolved == ROOT or not resolved.is_relative_to(ROOT):
        raise SystemExit(f"构建目录必须在项目内：{resolved}")
    return resolved


def build(platform, target):
    parser = argparse.ArgumentParser(description=f"在 {target} 本机打包 ScreenLink")
    parser.add_argument("--use-current-python", action="store_true", help="复用已安装构建依赖的 Python")
    parser.add_argument("--output-dir", help="自定义项目内的产物目录")
    if platform == "darwin":
        parser.add_argument("--sign-identity", help="可选的 macOS 代码签名身份")
    args = parser.parse_args()
    if sys.platform != platform:
        parser.exit(2, f"请在 {target} 上运行此脚本。PyInstaller 需要在目标平台打包。\n")
    if sys.version_info < (3, 11):
        parser.exit(2, "请使用 Python 3.11 或更新版本。\n")

    folder = "windows" if platform == "win32" else "macos"
    work = inside_project(f".build/{folder}")
    dist = inside_project(args.output_dir or f"dist/{folder}")
    work.mkdir(parents=True, exist_ok=True)
    if args.use_current_python:
        python = Path(sys.executable)
    else:
        environment = inside_project(work / "venv")
        python = environment / ("Scripts/python.exe" if platform == "win32" else "bin/python")
        if not python.is_file():
            venv.EnvBuilder(with_pip=True).create(environment)
        run([python, "-m", "pip", "--disable-pip-version-check", "install", "-r", "requirements-build.txt"])

    artwork = work / "ScreenLink.png"
    run([python, "-c", "import sys; from screenlink.brand import badge_image; "
         "sys.exit(0 if badge_image(512).save(sys.argv[1]) else 1)", artwork])
    os.environ.setdefault("PYINSTALLER_CONFIG_DIR", str(work / "cache"))
    options = [python, "-m", "PyInstaller", "--noconfirm", "--windowed", "--noupx", "--name", "ScreenLink",
               "--paths", ROOT, "--workpath", inside_project(work / "pyinstaller"), "--distpath", dist,
               "--specpath", work, "--icon", artwork, "--collect-data", "rapidocr",
               "--hidden-import", "rapidocr.inference_engine.onnxruntime",
               "--collect-binaries", "ctranslate2", "--exclude-module", "torch"]
    if platform == "win32":
        artifact = dist / "ScreenLink.exe"
        options += ["--onefile"]
    else:
        artifact = dist / "ScreenLink.app"
        options += ["--onedir", "--osx-bundle-identifier", "app.screenlink.client"]
        if args.sign_identity:
            options += ["--codesign-identity", args.sign_identity]
    inside_project(artifact)
    run([*options, ROOT / "screenlink" / "__main__.py"])
    if not artifact.exists():
        raise SystemExit(f"未找到打包产物：{artifact}")
    print(f"客户端：{artifact}")
    if platform == "darwin":
        archive = inside_project(dist / "ScreenLink-macOS.zip")
        run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", artifact, archive])
        print(f"分发压缩包：{archive}")
