"""Kaggle migration checks. No live APIs, weights or CUDA hardware required."""

import ast
import base64
import io
import json
import os
import sys
import zipfile
from collections import Counter
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from acenews import indic, models
from kaggle_runner import run_scraper as runner
from kaggle_setup import cache_models as cache
from scripts import package_kaggle


def test_schedule_preserves_publisher(monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setenv("ACENEWS_RUN_SECONDS", "7800")
    monkeypatch.setenv("ACENEWS_REQUIRE_QUIZ", "1")
    mode, env = runner.settings()
    assert mode == "publish"
    assert env["ACENEWS_MAX_ARTICLES"] == "50"
    assert env["ACENEWS_RUN_SECONDS"] == "7800"
    assert env["ACENEWS_FAIL_ON_ZERO"] == env["ACENEWS_PUBLISH"] == "1"
    assert env["ACENEWS_REQUIRE_QUIZ"] == env["ACENEWS_CUDA"] == "1"
    assert env["ACENEWS_LLM"] == "local"
    assert json.loads(env["ACENEWS_POLICY"])["article_seconds"] == 1500
    assert not any(key.startswith("GEMINI") for key in env)


@pytest.mark.parametrize("mode", sorted(runner.MODES))
def test_manual_permissions(monkeypatch, mode):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("ACENEWS_MODE", mode)
    monkeypatch.delenv("ACENEWS_MAX_ARTICLES", raising=False)
    _, env = runner.settings()
    assert env["ACENEWS_PUBLISH"] == (
        "1" if mode in {"publish", "quiz-backfill"} else "0"
    )
    assert env["ACENEWS_MAX_ARTICLES"] == "1"
    assert env["ACENEWS_FAIL_ON_ZERO"] == "0"
    assert env["ACENEWS_RUN_SECONDS"] == "3600"


@pytest.mark.parametrize(
    "mode,accepted,repair",
    [
        ("preview", 1, False),
        ("publish", 0, False),
        ("publish", 1, True),
    ],
)
def test_only_repair_after_verified_publication(
    monkeypatch, tmp_path, mode, accepted, repair
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("ACENEWS_MODE", mode)
    monkeypatch.setenv("ACENEWS_MAX_ARTICLES", "50")
    monkeypatch.setattr(runner, "credentials", lambda _: {"FIREBASE_SERVICE_ACCOUNT_JSON": "fixture"})
    monkeypatch.setattr(cache, "install", lambda *args: "python")
    monkeypatch.setattr(cache, "prepare_models", Mock())
    monkeypatch.setattr(cache, "runtime", lambda *_: (tmp_path, tmp_path))
    calls = []

    def child(command, *, env, cwd, check):
        calls.append(command)
        assert cwd == cache.ROOT and check
        if "repair_images.py" in command:
            return
        assert env["FIREBASE_SERVICE_ACCOUNT_JSON"] == "fixture" and "HF_TOKEN" not in env
        assert env["ACENEWS_LLM"] == "local" and "GEMINI_API_KEY" not in env
        outcome = "published_verified" if mode == "publish" else "preview_verified"
        Path(env["ACENEWS_REPORT"]).write_text(
            json.dumps(
                {
                    "outcome": outcome if accepted else "no_publication",
                    "accepted": accepted,
                }
            )
        )

    monkeypatch.setattr(runner.subprocess, "run", child)
    runner.main()
    assert calls[0][-2:] == ["--prepared", mode]
    assert ("repair_images.py" in calls[-1]) == repair


def test_missing_cuda_stops_before_publisher(monkeypatch):
    torch = Mock()
    torch.cuda.is_available.return_value = False
    monkeypatch.setitem(sys.modules, "torch", torch)
    with pytest.raises(RuntimeError, match="CUDA unavailable"):
        runner.execute("publish")


def test_firebase_uses_in_memory_credentials(monkeypatch, tmp_path):
    import current_affairs
    from acenews import storage

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "FIREBASE_SERVICE_ACCOUNT_JSON", '{"project_id":"acenews-a8c01"}'
    )
    db = Mock()
    monkeypatch.setattr(storage, "database", lambda: db)
    assert current_affairs.initialize_firebase() is db
    assert not list(tmp_path.iterdir())


def test_secrets_scoped_to_publisher(monkeypatch):
    monkeypatch.setitem(sys.modules, "kaggle_secrets", None)
    monkeypatch.setenv("FIREBASE_CREDENTIALS", '{"project_id":"wrong"}')
    assert runner.credentials("model-check") == {}
    with pytest.raises(RuntimeError, match="Wrong Firebase project"):
        runner.credentials("publish")
    client = Mock()
    secrets = {
        "FIREBASE_CREDENTIALS": '{"project_id":"acenews-a8c01"}',
        "GEMINI_API_KEY": "reviewer",
        "ACENEWS_IMAGE_API_TOKEN": "images",
    }
    client.UserSecretsClient.return_value.get_secret.side_effect = secrets.__getitem__
    monkeypatch.setitem(sys.modules, "kaggle_secrets", client)
    assert (
        runner.credentials("publish")["FIREBASE_SERVICE_ACCOUNT_JSON"]
        == secrets["FIREBASE_CREDENTIALS"]
    )
    # The open editor model replaces Gemini: no mode reads that secret.
    assert not any("GEMINI_API_KEY" in runner.credentials(m) for m in ("publish", "preview", "image-check"))
    assert "ACENEWS_IMAGE_API_TOKEN" not in runner.credentials("preview")
    with pytest.raises(RuntimeError, match="HF_TOKEN"):
        cache.secret("HF_TOKEN")
    for key, value in secrets.items():
        monkeypatch.setenv(key, value)
    assert not secrets.keys() & cache.environment().keys()


def test_dataset_mount_and_cold_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("KAGGLE_CACHE_DATASET", "owner/ace-cache")
    assert runner.dataset(tmp_path) is None
    mount = tmp_path / "datasets/owner/ace-cache/model_cache"
    (mount / "wheels").mkdir(parents=True)
    assert runner.dataset(tmp_path) == mount
    child = Mock()
    monkeypatch.setattr(cache.subprocess, "run", child)
    monkeypatch.setattr(cache, "secret", lambda name: "test-token")
    env = {}
    cache.prepare_models("python", env, tmp_path, mount)
    assert child.call_args.kwargs["env"]["HF_TOKEN"] == "test-token"
    assert env["HF_HUB_OFFLINE"] == "1" and "HF_TOKEN" not in env
    for path in cache.hub_files():
        target = mount / "hub" / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch()
    monkeypatch.setattr(
        cache, "secret", lambda _: pytest.fail("unnecessary secret read")
    )
    cache.prepare_models("python", env, tmp_path, mount)
    assert child.call_args.args[0] == ["python", "-m", "acenews.models"]
    assert child.call_args.kwargs["env"]["HF_HUB_OFFLINE"] == "1"
    assert env["HF_HUB_CACHE"] == str(mount / "hub")
    assert any(
        models.GGUF_REV in str(p) and p.name == models.GGUF_NAME
        for p in cache.hub_files()
    )
    assert any(
        indic.REVISION in str(p) and p.name == "model.safetensors"
        for p in cache.hub_files()
    )


def test_corrupt_runtime_never_extracted(tmp_path):
    (tmp_path / (next(iter(cache.ARCHIVES)) + ".bin")).write_bytes(b"bad archive")
    with pytest.raises(RuntimeError, match="checksum"):
        cache.runtime(tmp_path, tmp_path)


@pytest.mark.parametrize("count", [1, 2])
def test_indic_fp16_and_input_placement(monkeypatch, count):
    torch = MagicMock()
    torch.cuda.device_count.return_value = count
    transformers = MagicMock()
    for name, module in [
        ("torch", torch),
        ("transformers", transformers),
        ("IndicTransToolkit", MagicMock()),
    ]:
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(indic, "model_snapshot", lambda: "verified")
    monkeypatch.setenv("ACENEWS_CUDA", "1")
    engine = indic.IndicTransEngine()
    device = f"cuda:{count - 1}"
    loader = transformers.AutoModelForSeq2SeqLM.from_pretrained
    assert loader.call_args.kwargs["torch_dtype"] is torch.float16
    loader.return_value.to.assert_called_once_with(device)
    inputs = {"input_ids": MagicMock(shape=(1, 4)), "attention_mask": MagicMock()}
    engine.tokenizer.return_value = inputs
    engine.tokenizer.pad_token_id = 0
    engine.tokenizer.eos_token_id = 2
    engine.model.generate.return_value.cpu.return_value.tolist.return_value = [[1, 2]]
    engine.translate_batch(["synthetic"])
    for key, tensor in inputs.items():
        tensor.to.assert_called_once_with(device)
        assert engine.model.generate.call_args.kwargs[key] is tensor.to.return_value
    assert engine.model.generate.call_args.kwargs["num_beams"] == 2


def test_oom_split_preserves_order_and_rejects_single_failure(monkeypatch):
    engine = object.__new__(indic.IndicTransEngine)
    engine.device, engine.batch_size, engine.stats = "cuda:0", 4, Counter()
    engine.torch = MagicMock()
    engine.torch.cuda.OutOfMemoryError = MemoryError
    monkeypatch.setitem(sys.modules, "IndicTransToolkit", Mock())
    engine._translate_batch = Mock(
        side_effect=[MemoryError(), ["a", "b"], ["c", "d"], MemoryError()]
    )
    assert engine.translate_batch(["a", "b", "c", "d"]) == list("abcd")
    engine.torch.cuda.empty_cache.assert_called_once()
    with pytest.raises(indic.TranslationError, match="cuda_out_of_memory"):
        engine.translate_batch(["x"])


@pytest.mark.parametrize("layers", ["29/29", "0/29"])
def test_llama_requires_complete_cuda_offload(monkeypatch, layers):
    monkeypatch.setenv("ACENEWS_CUDA", "1")
    monkeypatch.setenv("GEMINI_API_KEY", "sensitive")
    monkeypatch.setattr(models, "cpu_path", lambda: models.GGUF_NAME)
    monkeypatch.setattr(models.requests, "Session", MagicMock())
    monkeypatch.setattr(models.atexit, "register", Mock())
    proc = Mock()
    proc.poll.return_value = None

    def start(args, **kwargs):
        assert args[args.index("-ngl") + 1] == "all"
        assert "CUDA0" in args and "GEMINI_API_KEY" not in kwargs["env"]
        os.write(
            kwargs["stderr"].fileno(), f"offloaded {layers} layers to GPU\n".encode()
        )
        return proc

    monkeypatch.setattr(models.subprocess, "Popen", start)
    models.cpu_writer.cache_clear()
    try:
        if layers == "29/29":
            assert models.cpu_writer()[0] is proc
        else:
            with pytest.raises(RuntimeError, match="fully offload"):
                models.cpu_writer()
            proc.terminate.assert_called_once()
    finally:
        models.cpu_writer.cache_clear()


def test_private_package_has_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("KAGGLE_USERNAME", "Example")
    monkeypatch.setenv("KAGGLE_KEY", "must-never-be-packaged")
    monkeypatch.setenv("KAGGLE_CACHE_DATASET", "example/private-models")
    monkeypatch.setenv("ACENEWS_MODE", "initialize")
    package_kaggle.package(tmp_path)
    for folder in ("kaggle_setup", "kaggle_runner"):
        path = tmp_path / folder
        meta = json.loads((path / "kernel-metadata.json").read_text())
        assert meta["is_private"] and meta["enable_internet"]
        assert meta["id"].startswith("example/")
        assert meta["enable_gpu"] == (folder == "kaggle_runner")
        if folder == "kaggle_runner":
            assert meta["machine_shape"] == "NvidiaTeslaT4"
            assert meta["dataset_sources"] == ["example/private-models"]
        else:
            assert not meta["dataset_sources"]
        script = (path / meta["code_file"]).read_text()
        assert "must-never-be-packaged" not in script
        assert "'ACENEWS_MODE': 'preview'" in script
        strings = [
            node.value
            for node in ast.walk(ast.parse(script))
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
        with zipfile.ZipFile(
            io.BytesIO(base64.b64decode(max(strings, key=len)))
        ) as bundle:
            names = set(bundle.namelist())
            assert {
                "current_affairs.py",
                "acenews/study.py",
                "acenews/config/model-code-hashes.json",
                "kaggle_runner/run_scraper.py",
                "kaggle_setup/cache_models.py",
            } <= names
            assert not any(
                "firebase-service-account" in n or ".git" in n for n in names
            )
