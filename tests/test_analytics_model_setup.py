import hashlib
from pathlib import Path

import pytest
import responses

from regulations_public_comments.analytics import embeddings, setup_model

ASSETS = {"tokenizer.json": b"example tokenizer", embeddings.MINILM_ARTIFACT: b"example model"}
BASE = f"https://huggingface.co/{embeddings.MINILM_REPOSITORY}/resolve/{embeddings.MINILM_REVISION}"


@pytest.fixture(autouse=True)
def model_checksums(monkeypatch):
    monkeypatch.setattr(
        setup_model,
        "_MINILM_CHECKSUMS",
        {name: hashlib.sha256(data).hexdigest() for name, data in ASSETS.items()},
    )


@responses.activate
def test_setup_default_directory_and_reuse(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    for name, data in ASSETS.items():
        responses.get(f"{BASE}/{name}", body=data)
    assert setup_model.main([]) == 0
    destination = embeddings._default_minilm_directory()
    assert destination.is_relative_to(tmp_path)
    assert {name: (destination / name).read_bytes() for name in ASSETS} == ASSETS
    assert f"MiniLM is ready at {destination}" in capsys.readouterr().out
    responses.reset()
    assert setup_model.main([]) == 0
    assert not responses.calls


@responses.activate
def test_setup_checksum_failure_leaves_existing_file_and_can_retry(tmp_path, capsys):
    target = tmp_path / "tokenizer.json"
    target.write_bytes(b"previous file")
    responses.get(f"{BASE}/tokenizer.json", body=b"bad download")
    with pytest.raises(SystemExit) as result:
        setup_model.main(["--directory", str(tmp_path)])
    assert result.value.code == 1
    assert "Checksum mismatch" in capsys.readouterr().err
    assert target.read_bytes() == b"previous file"
    assert list(tmp_path.iterdir()) == [target]

    for name, data in ASSETS.items():
        responses.get(f"{BASE}/{name}", body=data)
    assert setup_model.main(["--directory", str(tmp_path)]) == 0
    assert target.read_bytes() == ASSETS[target.name]


@responses.activate
def test_setup_http_error_reports_failure(tmp_path, capsys):
    responses.get(f"{BASE}/tokenizer.json", status=503)
    with pytest.raises(SystemExit) as result:
        setup_model.main(["--directory", str(tmp_path)])
    assert result.value.code == 1
    assert "Model setup failed" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())
