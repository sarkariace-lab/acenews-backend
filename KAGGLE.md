# AceNews on Kaggle

GitHub submits a private Python script at **00:00 IST** (`30 18 * * *` UTC).
The 10-minute timeout covers submission only. Kaggle runs the full publisher
asynchronously. GitHub and Kaggle queues can delay the actual start.

## One-time setup

1. Check that your Kaggle account can use Internet and a T4. In
   [Kaggle API settings](https://www.kaggle.com/settings/api) choose **Create Legacy API Key**.
   Add the `username` and `key` from the downloaded JSON to
   [GitHub Actions secrets](https://github.com/sarkariace-lab/acenews-backend/settings/secrets/actions)
   as **KAGGLE_USERNAME** and **KAGGLE_KEY**. Keep the file private.
   If using **Generate New Token**, put the entire `KGAT_` token in
   **KAGGLE_KEY** and use the account slug for **KAGGLE_USERNAME**.
2. In [AceNews Daily Current Affairs](https://github.com/sarkariace-lab/acenews-backend/actions/workflows/current_affairs.yml)
   select **Run workflow** on the migration branch and choose **initialize**.
   This saves both scripts privately with `--no-run`. The workflow substitutes
   your username in the metadata. Open both scripts in Kaggle's editor and
   use **Add-ons → Secrets** to create and enable the labels below for each script.
3. Run **cache-models** once. Wait for **AceNews Cache Models** to finish.
   Select **Output → Create Dataset** and make a **private** dataset named `acenews-model-cache`
   containing `/kaggle/working/model_cache`. Keep the directory structure,
   including `hub/`, `wheels/` and both `.bin` archives. Never publish gated weights.
4. Add a [GitHub Actions variable](https://github.com/sarkariace-lab/acenews-backend/settings/variables/actions)
   named **KAGGLE_CACHE_DATASET** with the exact dataset slug
   `your-kaggle-username/acenews-model-cache`. Each push attaches this dataset
   via `dataset_sources`. The runner accepts the cache at the dataset root or
   inside `model_cache/`. Until the variable is set it downloads from source.
5. Run **model-check**, then **preview** with limit **1**. Wait for each Kaggle run
   to finish. Look for full Qwen CUDA offload, IndicTrans2 float16, successful
   inference, then `preview_verified` when a story passes. Neither mode writes to
   Firestore. Merge the tested branch to `main` for the nightly schedule.
   **publish** with limit **1** makes a real, bounded publication attempt.

| Kaggle Secrets label | Cache Models | Daily | Value |
| --- | --- | --- | --- |
| `HF_TOKEN` | Yes | For cold starts | Hugging Face read token with access to [IndicTrans2](https://huggingface.co/ai4bharat/indictrans2-en-indic-dist-200M) |
| `FIREBASE_CREDENTIALS` | No | Yes | Full service-account JSON for `acenews-a8c01`, the same value as `FIREBASE_SERVICE_ACCOUNT_JSON`. Paste the JSON directly, preserving escaped newlines. |
| `ACENEWS_IMAGE_API_TOKEN` | No | Yes | Existing image resolver token |

Use the original credential sources. GitHub secrets do not transfer automatically.
No GitHub PAT, Pexels key or Firebase file is required by the daily script.
The local Python entry points accept the same labels as environment variables.

If the GitHub form still shows the old choices from `main`, use a signed-in
GitHub CLI to dispatch the branch version. Run the first command, attach the
secrets in Kaggle, then run the second. Use the same command with
`-f mode=model-check` and `-f mode=preview` after attaching the cache.

```sh
gh workflow run current_affairs.yml -R sarkariace-lab/acenews-backend --ref codex/kaggle-t4-publisher -f mode=initialize
gh workflow run current_affairs.yml -R sarkariace-lab/acenews-backend --ref codex/kaggle-t4-publisher -f mode=cache-models
```

## Gemini-free editor

The Kaggle runner sets `ACENEWS_LLM=local`. Source planning, editing, repairs,
the bilingual audit, static GK and quizzes then use the pinned open model
`unsloth/gemma-4-12b-it-GGUF` (`gemma-4-12b-it-Q5_K_M.gguf`, Apache-2.0,
SHA-256 checked) on a loopback llama-server. It takes GPU 1 when Kaggle gives
two T4s; Qwen and IndicTrans2 share GPU 0. No `GEMINI_API_KEY` is read and no
request goes to Google, so there is no quota or bill. Each article gets 1,500
seconds; a one-article manual run gets 3,600. The GitHub CPU workflow on `main`
still uses Gemini.

## Operations

- **A green submission means Kaggle accepted the job.** Check the private
  **AceNews Daily** log for `FIRESTORE VERIFIED` and its output
  `rejection-report.json` for `published_verified` and the accepted count.
  The private `scraper_runs` document still records the Actions run ID and commit.
  A zero-yield scheduled edition fails on Kaggle. Check the latest run before
  submitting another publication because GitHub releases its concurrency lock
  after the push. Re-running a saved publish version on Kaggle repeats the job.
- The scheduled limit stays at 50 with an 8,400-second budget. Existing variables
  `ACENEWS_RUN_SECONDS`, `ACENEWS_REQUIRE_QUIZ` and `CONTACT_EMAIL` still work.
  Feed pacing, network retries and external review calls can dominate runtime.
  Use the logged setup and total seconds to measure a warm run. See
  [all manual modes and the Firestore schema](EDUCATION.md).
- The workflow packages the triggering Git commit using `scripts/package_kaggle.py`.
  It embeds tracked runtime files in each script because the CLI uploads a single
  code file. Use the workflow for every push. Editing the generated script in the
  Kaggle UI will not change GitHub. Keep both kernels private.
- The runner requests `NvidiaTeslaT4`. Qwen uses the same Q8_0 GGUF, grammar,
  context and llama.cpp b13494 with CUDA 12.8. IndicTrans2 uses GPU 1 when present
  and shares GPU 0 otherwise. Both are loaded once per process. Translation
  retains the original beam count and retries smaller batches on memory pressure.
- Rebuild the dataset after changes to dependencies, model revisions or runtime
  archives. The cache holds ordinary snapshot files, the additional wheels for
  the Kaggle image and checksum-verified runtime archives. Models load offline
  on a cache hit. The live publisher still needs Internet. For a bad checksum,
  rebuild the private dataset or unset the variable and retry from source.
- Python 3.13 uses SentencePiece 0.2.1 for wheel support. The existing 0.2.0 pin
  stays on earlier Python versions. Kaggle supplies CUDA PyTorch and NumPy.
  The original CPU/Mac `requirements-ai.txt` remains available for local checks.

See [Kaggle kernel commands and secrets](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md)
and [kernel metadata](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels_metadata.md).
