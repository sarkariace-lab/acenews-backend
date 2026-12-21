"""Turn one private Git commit into single-file Kaggle kernels. No PAT or .git."""

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Only the publisher's tracked code/config. Never archive a checkout or its secrets.
FILES = [
    "acenews/*.py",
    "acenews/config/*.json",
    "current_affairs.py",
    "education.py",
    "image_client.py",
    "refresh_images.py",
    "repair_images.py",
    "verify_image_pipeline.py",
    "backfill_compliance.py",
    "requirements.txt",
    "requirements-models.txt",
    "kaggle_setup/cache_models.py",
    "kaggle_runner/run_scraper.py",
]

# The CLI posts only code_file, so embed the matching runtime in that file.
BOOTSTRAP = """\
import base64, io, os, sys, tempfile, zipfile

os.environ.update({options!r})
with tempfile.TemporaryDirectory() as root:
    with zipfile.ZipFile(io.BytesIO(base64.b64decode("{bundle}"))) as archive:
        archive.extractall(root)
    sys.path.insert(0, root)
    from {module} import main
    main()
"""


def package(output):
    username = os.environ["KAGGLE_USERNAME"].strip().lower()
    if not re.fullmatch("[a-z0-9_-]+", username):
        raise ValueError("Set KAGGLE_USERNAME to your Kaggle account slug")
    sha = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    archive = subprocess.check_output(
        ["git", "archive", "--format=zip", sha, "--", *FILES], cwd=ROOT
    )
    options = {
        key: os.environ[key]
        for key in (
            "GITHUB_EVENT_NAME",
            "GITHUB_RUN_ID",
            "GITHUB_RUN_ATTEMPT",
            "ACENEWS_MODE",
            "ACENEWS_MAX_ARTICLES",
            "ACENEWS_RUN_SECONDS",
            "ACENEWS_REQUIRE_QUIZ",
            "CONTACT_EMAIL",
        )
        if os.getenv(key)
    }
    options["GITHUB_SHA"] = sha
    if options.get("ACENEWS_MODE") == "initialize":
        options["ACENEWS_MODE"] = "preview"
    for folder in ("kaggle_setup", "kaggle_runner"):
        dest = output / folder
        dest.mkdir(parents=True, exist_ok=True)
        meta = json.loads((ROOT / folder / "kernel-metadata.json").read_text())
        if meta["is_private"] is not True:
            raise ValueError("AceNews kernels must remain private")
        meta["id"] = username + "/" + meta["id"].split("/")[1]
        if folder == "kaggle_runner" and os.getenv("KAGGLE_CACHE_DATASET"):
            source = os.environ["KAGGLE_CACHE_DATASET"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+", source):
                raise ValueError("KAGGLE_CACHE_DATASET must be owner/dataset-slug")
            meta["dataset_sources"] = [source]
        config = dict(options)
        if meta["dataset_sources"]:
            config["KAGGLE_CACHE_DATASET"] = meta["dataset_sources"][0]
        code = BOOTSTRAP.format(
            options=config,
            bundle=base64.b64encode(archive).decode("ascii"),
            module=folder + "." + Path(meta["code_file"]).stem,
        )
        (dest / meta["code_file"]).write_text(code)
        (dest / "kernel-metadata.json").write_text(json.dumps(meta, indent=2) + "\n")


if __name__ == "__main__":
    package(Path(sys.argv[1]))
