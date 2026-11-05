# AceNews 3.0 pre-change audit — 2026-11-05

## Repository selection and preservation

`~/Desktop/news` points to `sarkariace-lab/acenews-backend`, at `48e16df`.
Its `requirements.txt` is staged and modified; `education.py`, `current_affairs.py`,
`backfill.py`, `EDUCATION.md`, and tests are untracked. Do not reset or restage these.
`~/Desktop/acenews-publisher-actions` is the clean production checkout of the same
repository at `4495c355cfe501c87f37e42ac97bfc7bdd0297b3`, matching remote main.
It includes the education implementation plus subsequent image fixes. Integrate
there, then bring the requested `news` checkout forward without changing its index.

`~/AndroidStudioProjects/AceNews2` exists. It has no own `.git`; Git resolves to an
unrelated repository in the home directory. Never commit that parent repository.
File-level source backups and SHA-256 manifests were captured before edits.

## Dependency map

* `current_affairs.py`: requests → RSS/feedparser → BeautifulSoup extraction →
  category/dedup/quality → existing Gemini fallback/circuit breaker → image_client
  → education.Generator/publish → Firebase Admin.
* `main.py` is empty in production; the older `news/main.py` is a standalone legacy
  scraper. Preserve it; production runs `current_affairs.py`.
* `education.py`: bilingual Gemini generation, numeric/acronym validation, quiz
  validation, per-document lease, compare-and-set Firestore transaction.
* `backfill.py`: ordered bounded scan (1–25), cursor, read-only default.
* `image_client.py`, `refresh_images.py`, `repair_images.py`,
  `verify_image_pipeline.py`: photo provenance, retry, safe image-only repair.
* Workflow `.github/workflows/current_affairs.yml`: one nightly scheduler,
  manual dispatch, push validation, 180-minute publish job. Python 3.12, unpinned
  dependencies; no IndicTrans2 or model cache yet.
* Android: FirestoreEditionSource → FeedCoordinator → LocalStore/NewsViewModel →
  Today, search, vault, ReaderScreen, sharing. QuizRepository reads five `mcqs`.
  ML Kit currently translates through HindiTranslations/MlKitHindiEngine and a
  separate file cache. Language preference lives in LocalStore.

## Publication and data contract

`current_affairs/{sha256(original URL)[:40]}` contains English `title`, `brief`,
`content`, educational sections, `date`, `is_active`, image provenance, nested
`localizations.en/hi`, `translation_status`, and quiz version/hash/count fields.
`current_affairs/{id}/mcqs/q01..q05` contains schema version 1, shared answer index,
English/Hindi question/options/explanation, evidence, exam tags and difficulty.
Do not change these IDs or flatten content. Existing clients require these names.

Current publication writes article and questions in one transaction after AI work.
A `_publisher_locks` lease avoids duplicate work. However failed translation
replaces localization metadata and failed quizzes delete prior questions. Fix this
to preserve last-known-good data. Publication dates must not become run dates.
Source text used by Gemini is not currently retained separately for quiz grounding.

Firestore rules allow public reads only for active articles and ready five-question
quizzes; all client publishing is denied. No index file exists. Bookmarks, history,
notes, preferences and quiz attempts are device-local; preserve their formats.
Firestore uses one listener and disk persistence. FeedCoordinator suppresses partial
cache replacement but initially exposes old disk articles even while online loading.

## Security and service boundaries

Four remote secret names verified: HF_TOKEN, FIREBASE_SERVICE_ACCOUNT_JSON,
GEMINI_API_KEY, ACENEWS_IMAGE_API_TOKEN. Values were not read. HF access is reported
granted by the user; real runner access still requires verification.
An ignored Firebase credential exists only in `news`; keep it private. No credential
file or private-key/HF-token/Google-key pattern was found in the reachable history
of the two backend checkouts (1 and 10 commits respectively). This is a bounded
pattern scan, not proof that no secret has ever been exposed elsewhere.

The image service already uses a Render URL. Retain that existing integration;
do not provision or move the Python publisher to Render. All new AI work runs in
finite GitHub Actions jobs. No additional service or paid model is introduced.

## Intended flow

Existing scheduler → bounded RSS scrape and source extraction → existing Gemini
editorial processing → normalization/dedup → single pinned CPU IndicTrans2 instance
with official processor → field/chunk validation and durable content cache →
source-grounded MCQs and validation → existing image contract → atomic safe
Firestore publication → read-back verification → job summary/freshness marker →
Android selects published language locally without AI or model downloads.
