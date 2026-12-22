"""Build a private, portable cache. Run via the cache-models workflow dispatch."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("/kaggle/working/model_cache")
# The same b13494 server and grammar as the original Linux job, built with CUDA.
RELEASE = "https://github.com/ggml-org/llama.cpp/releases/download/b13494/"
ARCHIVES = {
    "llama-b13494-bin-ubuntu-cuda-12.8-x64.tar.gz": "61188948e25ae88fb22334c82de41ef35598121f562ccccae15a93f0f92a5b4f",
    "cudart-llama-b13494-bin-ubuntu-cuda-12.8-x64.tar.gz": "c772979a0a63b34178b93a1b073ac85d5fd0679f27d05b3a33c021dd42080908",
}


def secret(name):
    try:
        from kaggle_secrets import UserSecretsClient
    except ImportError:
        value = os.getenv(name)
    else:
        try:
            value = UserSecretsClient().get_secret(name)
        except Exception:  # noqa: BLE001 - never echo the secret client response
            value = None
    if not value or not value.strip():
        raise RuntimeError(
            f"Missing secret {name}. Attach it to this kernel."
        ) from None
    return value.strip()


def environment():
    # No credentials in pip, llama downloads or the reusable dataset.
    env = os.environ.copy()
    for name in (
        "HF_TOKEN",
        "GEMINI_API_KEY",
        "ACENEWS_IMAGE_API_TOKEN",
        "FIREBASE_CREDENTIALS",
        "FIREBASE_SERVICE_ACCOUNT_JSON",
        "KAGGLE_KEY",
        "KAGGLE_API_TOKEN",
        "KAGGLE_USER_SECRETS_TOKEN",
    ):
        env.pop(name, None)
    env.update(
        HF_HUB_DISABLE_TELEMETRY="1",
        HF_HUB_DOWNLOAD_TIMEOUT="180",
        TOKENIZERS_PARALLELISM="false",
        USE_TF="0",
        USE_FLAX="0",
        PYTHONUNBUFFERED="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
    )
    return env


def install(work, env, wheels=None, *, build=False):
    """Reuse the image's torch and CUDA stack. Isolate overrides from the notebook."""
    from importlib.metadata import version

    venv = work / "venv"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "venv",
            "--system-site-packages",
            "--without-pip",
            str(venv),
        ],
        check=True,
        env=env,
    )
    python = str(venv / "bin/python")
    pip = [sys.executable, "-m", "pip", "--python", python]
    constraints = work / "image.txt"
    constraints.write_text("".join(f"{p}=={version(p)}\n" for p in ("torch", "numpy")))
    req = ["-c", str(constraints), "-r", str(ROOT / "requirements-models.txt")]
    if build:
        # Cache the direct requirements and the transitive packages missing
        # from this Kaggle image. Never resolve/download a second CUDA stack.
        report = work / "install.json"
        subprocess.run(
            pip + ["install", "-q", "--dry-run", "--report", str(report), *req],
            check=True,
            env=env,
        )
        planned = [
            item["metadata"] for item in json.loads(report.read_text())["install"]
        ]
        missing = [item["name"] + "==" + item["version"] for item in planned]
        subprocess.run(
            pip + ["wheel", "-q", "--no-deps", "-w", str(wheels), *req, *missing],
            check=True,
            env=env,
        )
    install_cmd = pip + ["install", "-q", "--no-compile", *req]
    if wheels and wheels.is_dir():
        result = subprocess.run(
            install_cmd + ["--no-index", "--find-links", str(wheels)],
            env=env,
            check=False,
        )
        if result.returncode == 0:
            print("Installed dependencies from Kaggle image and cached wheels")
            return python
        if build:
            raise RuntimeError("Offline wheel installation failed")
        print("Wheels incompatible with this image. Retrying from PyPI.")
    subprocess.run(install_cmd, check=True, env=env)
    return python


def hub_files():
    from acenews import indic, local_llm, models

    for repo, revision, names in [
        (models.GGUF, models.GGUF_REV, [models.GGUF_NAME]),
        (indic.MODEL, indic.REVISION, indic.ASSETS),
        (local_llm.REPO, local_llm.REVISION, [local_llm.NAME]),
    ]:
        snapshot = Path("models--" + repo.replace("/", "--")) / "snapshots" / revision
        for name in names:
            yield snapshot / name


def prepare_models(python, env, work, cache=None, *, export=False):
    """Verify both pinned weights and IndicTrans2 code before offline inference."""
    hub = work / "hub"
    hit = cache and all((cache / "hub" / path).is_file() for path in hub_files())
    if hit:
        hub = cache / "hub"
    env.update(
        HF_HUB_CACHE=str(hub),
        HF_HUB_OFFLINE="1" if hit else "0",
        HF_MODULES_CACHE=str(work / "modules"),
    )
    download = {} if hit else {"HF_TOKEN": secret("HF_TOKEN")}
    print("Model source", "private dataset" if hit else "pinned Hugging Face revisions")
    subprocess.run(
        [python, "-m", "acenews.models"], cwd=ROOT, check=True, env=env | download
    )
    env["HF_HUB_OFFLINE"] = "1"
    if export:
        # Hub snapshots contain relative links into blobs. Only export the
        # required files, as ordinary files that survive a dataset upload.
        for path in hub_files():
            dest = cache / "hub" / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(hub / path, dest)


def runtime(work, cache=None, *, export=False):
    """Verify the server and bundled CUDA libraries before extracting outside outputs."""
    for name, expected in ARCHIVES.items():
        # Opaque extension prevents automatic decompression during dataset creation.
        archive = (cache or work) / (name + ".bin")
        if not archive.is_file():
            archive = (cache if export else work) / (name + ".bin")
            with (
                urlopen(RELEASE + name, timeout=180) as response,
                archive.open("wb") as out,
            ):
                shutil.copyfileobj(response, out)
        with archive.open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise RuntimeError(f"Bad checksum for {name}")
        if not export:
            with tarfile.open(archive, "r:gz") as tar:
                tar.extractall(work, filter="data")
    if not export:
        binary = work / "llama-b13494"
        libraries = work / "cudart-llama-b13494-bin-ubuntu-cuda-12.8-x64"
        if (
            not (binary / "llama-server").is_file()
            or not (libraries / "libcudart.so.12").is_file()
        ):
            raise RuntimeError("Unexpected llama.cpp archive layout")
        return binary, libraries


def main():
    OUTPUT.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        env = environment()
        python = install(work, env, OUTPUT / "wheels", build=True)
        prepare_models(python, env, work, OUTPUT, export=True)
        runtime(work, OUTPUT, export=True)
        print("Private dataset ready at", OUTPUT)


if __name__ == "__main__":
    main()
