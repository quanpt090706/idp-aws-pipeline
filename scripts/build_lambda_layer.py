"""Build the pinned AWS SDK Lambda layer used by every ZIP Lambda in the root stack.

AWS recommends shipping the SDK with the function instead of relying on the
runtime copy, whose version depends on the Region and changes over time.
The Document API needs botocore >= 1.35 to sign PutObject ``IfNoneMatch``.

Output: infra/build/aws-sdk-layer.zip (layer layout ``python/...``) and a
manifest with its SHA256. The archive is deterministic: fixed timestamps and
sorted entries, so the same pins give the same hash on every machine.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "lambdas" / "aws-sdk-layer" / "requirements.txt"
OUTPUT = ROOT / "infra" / "build" / "aws-sdk-layer.zip"
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def write_archive(stage: Path, target: Path) -> None:
    files = sorted(
        (path for path in stage.rglob("*") if path.is_file()),
        key=lambda path: path.relative_to(stage).as_posix(),
    )
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            relative = path.relative_to(stage)
            if "__pycache__" in relative.parts or path.suffix == ".pyc":
                continue
            # bin/* mang shebang trỏ tới Python của máy build; RECORD/INSTALLER/
            # direct_url.json chỉ phục vụ pip. Bỏ đi để hash giống nhau trên mọi máy.
            if relative.parts[0] == "bin" or (
                relative.parent.name.endswith(".dist-info")
                and relative.name in {"RECORD", "INSTALLER", "REQUESTED", "direct_url.json"}
            ):
                continue
            info = zipfile.ZipInfo(f"python/{relative.as_posix()}", date_time=FIXED_TIME)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())


def build(output: Path = OUTPUT) -> dict:
    requirements_hash = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="aws-sdk-layer-") as stage_name:
        stage = Path(stage_name)
        subprocess.run([
            sys.executable, "-m", "pip", "install",
            "--disable-pip-version-check", "--no-compile", "--quiet",
            "--platform", "manylinux2014_x86_64", "--implementation", "cp",
            "--python-version", "3.12", "--only-binary=:all:",
            "--target", str(stage), "-r", str(REQUIREMENTS),
        ], check=True)
        write_archive(stage, output)
    manifest = {
        "runtime": "python3.12",
        "architecture": "x86_64",
        "requirements": REQUIREMENTS.relative_to(ROOT).as_posix(),
        "requirements_sha256": requirements_hash,
        "file": output.relative_to(ROOT).as_posix() if output.is_relative_to(ROOT) else str(output),
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "bytes": output.stat().st_size,
    }
    output.with_suffix(".manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Built {manifest['file']} ({manifest['bytes']} bytes, sha256 {manifest['sha256']})")
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    build(parser.parse_args().output)
