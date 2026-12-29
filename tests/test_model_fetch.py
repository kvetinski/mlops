import shutil
import subprocess
from pathlib import Path


def test_mismatched_model_is_rejected_without_overwrite(tmp_path):
    script = Path("module06/scripts/fetch_model.sh")
    checksum = Path("module06/homework/model.sha256")
    for source in (script, checksum):
        (tmp_path / source.parent).mkdir(parents=True, exist_ok=True)
        shutil.copy(source, tmp_path / source)

    model = tmp_path / "module04/homework/model.bin"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"unverified model")
    result = subprocess.run(
        ["bash", str(script)], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert result.returncode != 0
    assert model.read_bytes() == b"unverified model"
