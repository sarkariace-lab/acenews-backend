"""Run the checked-out AceNews publisher in a private Kaggle script."""

import json
import os
import runpy
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from kaggle_setup import cache_models as cache

MODES = {
    "preview",
    "publish",
    "backfill-plan",
    "quiz-backfill",
    "image-check",
    "model-check",
}
LIMITS = {"1", "5", "15", "50"}


def settings():
    scheduled = os.getenv("GITHUB_EVENT_NAME") == "schedule"
    mode = "publish" if scheduled else os.getenv("ACENEWS_MODE", "preview")
    limit = "50" if scheduled else os.getenv("ACENEWS_MAX_ARTICLES", "1")
    if mode not in MODES or limit not in LIMITS:
        raise ValueError("Unknown publisher mode or article limit")
    seconds = (
        os.getenv("ACENEWS_RUN_SECONDS", "8400")
        if scheduled
        # The open editor model on a T4 is slower per request than Gemini.
        else ("3600" if limit == "1" else "8400")
    )
    return mode, {
        "ACENEWS_CUDA": "1",
        "ACENEWS_CPU_THREADS": "2",
        "ACENEWS_PUBLISH": "1" if mode in {"publish", "quiz-backfill"} else "0",
        "ACENEWS_MAX_ARTICLES": limit,
        "ACENEWS_RUN_SECONDS": seconds,
        "ACENEWS_FAIL_ON_ZERO": "1" if scheduled else "0",
        "ACENEWS_REQUIRE_QUIZ": os.getenv("ACENEWS_REQUIRE_QUIZ", "0"),
        "CONTACT_EMAIL": os.getenv("CONTACT_EMAIL", "sarkariace@gmail.com"),
        "DEEP_AI_ENABLED": "true",
        "ACENEWS_EDUCATION_MAX_CALLS": "220",
        # Every editorial request goes to the pinned open model on the GPU.
        # No Gemini key, quota or billing is involved.
        "ACENEWS_LLM": "local",
        # One article makes up to 20 editor calls at T4 speed.
        "ACENEWS_POLICY": json.dumps({"article_seconds": 1500}),
        "IMAGE_BACKEND_BASE_URL": "https://acenews-image-backend.onrender.com",
    }


def credentials(mode):
    if mode == "model-check":
        return {}
    raw = cache.secret("FIREBASE_CREDENTIALS")
    try:
        account = json.loads(raw)
    except ValueError:
        raise RuntimeError(
            "FIREBASE_CREDENTIALS must be service-account JSON"
        ) from None
    if not isinstance(account, dict) or account.get("project_id") != "acenews-a8c01":
        raise RuntimeError("Wrong Firebase project")
    values = {"FIREBASE_SERVICE_ACCOUNT_JSON": raw, "ACENEWS_PROJECT": "acenews-a8c01"}
    if mode in {"publish", "image-check"}:
        values["ACENEWS_IMAGE_API_TOKEN"] = cache.secret("ACENEWS_IMAGE_API_TOKEN")
    return values


def dataset(inputs=Path("/kaggle/input")):
    source = os.getenv("KAGGLE_CACHE_DATASET")
    if source:
        owner, slug = source.split("/")
        for mount in (
            inputs / "datasets" / owner / slug,
            inputs / slug,
            inputs / owner / slug,
        ):
            for folder in (mount / "model_cache", mount):
                if (folder / "hub").is_dir() or (folder / "wheels").is_dir():
                    return folder
        print("Cache dataset not mounted. Using upstream sources.")
    return None


def execute(mode):
    """In the isolated interpreter, load each model once and reuse it for every article."""
    if mode not in {"quiz-backfill", "image-check"}:
        import torch

        from acenews import indic, local_llm, models

        if not torch.cuda.is_available():
            raise RuntimeError(
                "CUDA unavailable. Check the Kaggle T4 accelerator and quota."
            )
        # With two T4s the editor model gets GPU 1 to itself. Qwen and
        # IndicTrans2 are small and share GPU 0.
        two = torch.cuda.device_count() > 1
        os.environ["ACENEWS_LLM_DEVICE"] = "CUDA1" if two else "CUDA0"
        os.environ["ACENEWS_INDIC_DEVICE"] = "cuda:0"
        print("GPUs", torch.cuda.device_count())
        models.cpu_writer()
        indic.shared_engine()
        if local_llm.enabled():
            local_llm.server()
    if mode == "model-check":
        from acenews.smoke import main

        main()
    elif mode == "quiz-backfill":
        runpy.run_module("acenews.quiz_backfill", run_name="__main__")
    elif mode == "image-check":
        from verify_image_pipeline import main

        main()
    else:
        sys.argv = ["current_affairs.py"]
        if mode == "backfill-plan":
            sys.argv.extend(["--backfill", "--limit", "5"])
        runpy.run_path("current_affairs.py", run_name="__main__")


def main():
    started = time.monotonic()
    mode, options = settings()
    print("AceNews", mode, "commit", os.getenv("GITHUB_SHA", "local"))
    keys = credentials(mode)
    source = dataset()
    output = Path("/kaggle/working") if Path("/kaggle/working").is_dir() else Path.cwd()
    report = output / "rejection-report.json"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        env = cache.environment() | options
        python = cache.install(work, env, source / "wheels" if source else None)
        if mode not in {"quiz-backfill", "image-check"}:
            cache.prepare_models(python, env, work, source)
            binary, libraries = cache.runtime(work, source)
            env["ACENEWS_LLAMA_BIN"] = str(binary)
            # Restrict the bundled CUDA 12 libraries to llama.cpp. PyTorch
            # continues using Kaggle's native build and its own dependencies.
            env["ACENEWS_LLAMA_LIB"] = str(libraries)
        print("Setup seconds", round(time.monotonic() - started, 1))
        env["ACENEWS_REPORT"] = str(report)
        subprocess.run(
            [python, "-u", "-m", "kaggle_runner.run_scraper", "--prepared", mode],
            cwd=cache.ROOT,
            env=env | keys,
            check=True,
        )
        if mode in {"publish", "preview"}:
            data = json.loads(report.read_text())
            print("Accepted", data.get("accepted", 0), "outcome", data["outcome"])
            if (
                mode == "publish"
                and options["ACENEWS_MAX_ARTICLES"] == "50"
                and data["outcome"] == "published_verified"
                and data["accepted"] > 0
            ):
                subprocess.run(
                    [python, "-u", "repair_images.py", "--limit", "150"],
                    cwd=cache.ROOT,
                    env=env | keys,
                    check=True,
                )
    print("Total elapsed seconds", round(time.monotonic() - started, 1))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--prepared"]:
        execute(sys.argv[2])
    else:
        main()
