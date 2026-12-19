"""Layer SDK phải tái lập được: không chứa file phụ thuộc máy build."""
import importlib.util
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("build_lambda_layer", ROOT / "scripts" / "build_lambda_layer.py")
layer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(layer)


def _stage(root: Path, shebang: str) -> Path:
    (root / "boto3").mkdir(parents=True)
    (root / "boto3" / "__init__.py").write_text("__version__ = '1'\n", encoding="utf-8")
    (root / "boto3" / "__pycache__").mkdir()
    (root / "boto3" / "__pycache__" / "x.cpython-312.pyc").write_bytes(b"cache")
    (root / "bin").mkdir()
    (root / "bin" / "jp.py").write_text(f"#!{shebang}\n", encoding="utf-8")
    info = root / "jmespath-1.1.0.dist-info"
    info.mkdir()
    (info / "METADATA").write_text("Name: jmespath\n", encoding="utf-8")
    (info / "RECORD").write_text(f"bin/jp.py,sha256={shebang},1\n", encoding="utf-8")
    (info / "INSTALLER").write_text("pip\n", encoding="utf-8")
    return root


def test_archive_is_identical_across_build_machines(tmp_path):
    first, second = tmp_path / "a.zip", tmp_path / "b.zip"
    layer.write_archive(_stage(tmp_path / "s1", r"C:\py312\python.exe"), first)
    layer.write_archive(_stage(tmp_path / "s2", "/usr/bin/python3"), second)
    assert first.read_bytes() == second.read_bytes()
    names = zipfile.ZipFile(first).namelist()
    assert names == ["python/boto3/__init__.py", "python/jmespath-1.1.0.dist-info/METADATA"]
