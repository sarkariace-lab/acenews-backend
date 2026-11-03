# AceNews bilingual publishing and practice

The existing publisher, quality gate, deterministic article IDs, image backend and legacy fields remain authoritative. `python current_affairs.py` and the scheduled/manual GitHub workflow call the same enrichment/persistence service. No Android AI calls are added.

## Contract

Articles remain at `current_affairs/{existingId}`. Existing top-level English content and attribution stay intact. New fields:

- `content_schema_version: 2`
- `localizations.en` and, only when validated, `localizations.hi`: `title`, `brief`, `content`, `what_happened`, `background`, `key_facts[]`, `why_it_matters`, `exam_relevance`, `revision_points[]`.
- `translation_status`: `ready`, `pending`, `failed`; `translation_version: 1`, `translation_content_hash`, `translation_error`.
- `quiz_status`: `ready`, `pending`, `failed`, `insufficient_source`; `quiz_question_count`: 5 only when ready, otherwise 0.
- `quiz_schema_version: 1`, `quiz_generation_version: 1`, `quiz_content_hash`, `quiz_error`, `quiz_updated_at` (server timestamp).

Questions live in `current_affairs/{existingId}/mcqs/q01` through `q05`:

```json
{
  "question_id": "q01",
  "schema_version": 1,
  "content_hash": "sha256 of canonical English content/category/source URL",
  "exam_tags": ["SSC_CGL"],
  "difficulty": "easy",
  "question_type": "institution",
  "localizations": {
    "en": {"question": "Which institution leads the programme?", "options": ["ISRO", "RBI", "Election Commission", "Finance Commission"], "explanation": "The source identifies ISRO as the lead institution."},
    "hi": {"question": "कार्यक्रम का नेतृत्व कौन सी संस्था करती है?", "options": ["ISRO", "RBI", "निर्वाचन आयोग", "वित्त आयोग"], "explanation": "स्रोत में ISRO को प्रमुख संस्था बताया गया है।"}
  },
  "correct_option_index": 0,
  "source_evidence": "The programme is led by ISRO."
}
```

This is an illustrative schema example, not a claim about a real programme. A complete article example uses the same English keys above and a matching Hindi map; it retains top-level `title`, `brief`, `content`, `image_url`, source and link. No credentials belong in these documents.

## Reliability and validation

Translation uses the existing Gemini model fallback, timeouts, exponential retries and circuit breaker. One structured request covers all supported fields, followed by a separate semantic review. When the English body is composed from the educational sections, the Hindi body is deterministically composed from their translations; the same facts are not translated twice. Failed fields receive at most two targeted repairs, with exact missing-acronym and numeric-token diagnostics. Validators reject omitted fields, changed list counts, changed numeric tokens/acronyms, absent Devanagari, and incomplete primary content. An unchanged content hash/version reuses validated localization.

Quiz generation produces five bilingual questions with four options each and a shared answer index. Structural validation checks metadata, evidence quotations, extractive correct answers, option uniqueness, duplicate/near-duplicate stems and both languages. Malformed individual questions receive at most two targeted repairs. A separate model review checks entailment, ambiguity, distractors, translation alignment and exam relevance. These checks reduce hallucinations; model review is not a mathematical proof of factual correctness. The conservative extractive-answer requirement can reject otherwise valid conceptual/statement questions.

All statuses and five questions commit in one Firestore transaction. A private 30-minute per-article lease prevents overlapping local/Actions generation; an update-time comparison rejects stale writers. Abandoned leases expire. Unexpected additional MCQ documents are removed with the replacement; unusually large collections stop for manual review. No model call occurs inside a retryable transaction. Empty image responses never erase stored image metadata. Updating localization replaces its map to remove stale Hindi.

The default budget is `ACENEWS_EDUCATION_MAX_CALLS=220` model requests per run (underlying HTTP fallback/retries are additional). Four model requests per newly generated article are typical. Validators and repairs can increase cost. Set a smaller budget to cap work; exhausted articles remain pending. If every committed article has a non-ready quiz, the process exits with an error after preserving the articles. Mixed results produce explicit counters and per-article diagnostics.

## Repair

Read-only plan (no AI calls or database writes):

```sh
python current_affairs.py --backfill --limit 5
```

After reviewing the plan, apply exactly that bounded page:

```sh
python current_affairs.py --backfill --limit 5 --apply
```

Use `--after DOCUMENT_ID` to resume. The hard limit is 25 documents per invocation. Applying checks ready content and its question documents before reuse. Backfill preserves document IDs and image/user metadata. Never launch an unbounded historical migration.

## Android

The saved global language setting selects already-loaded localized content across feed, search, Vault and reader without network translation. English-only or failed Hindi articles retain readable English and a visible reader fallback. Local snapshots retain both maps. Hindi uses the existing Devanagari font with expanded line height. Static interface strings are Android resources selected without recreating navigation.

Reader → Test your understanding → `quiz/{articleId}`. Learn lists prepared article quizzes. The repository loads questions only on quiz entry (five documents, defensive limit six), validates count/IDs/hash, uses a bounded memory cache and Firestore disk cache, and offers server retry on errors. The test ViewModel uses SavedStateHandle for choices, position and submitted state. Results calculate locally, show correct/incorrect/unanswered counts, explanations and retake. Language switching preserves selections and result. Latest attempts stay in existing local preferences; scoring is for learning, not competitive ranking security.

## Operations and security

The workflow retains 23:59 Asia/Kolkata scheduling and manual publishing. Pushes run validation only; they do not publish news. Manual `article_limit=1` performs bounded live verification; scheduled publishing retains the 50-article default. `ACENEWS_MAX_ARTICLES` is bounded to 1–50 locally. Manual `mode=validate` runs tests only; `mode=backfill-plan` inspects five historical documents without writes. Existing runner-only temporary credential setup and cleanup remain unchanged. No local JSON configuration or credential files are modified.

`firestore.rules` preserves article reads for active articles and denies all client writes. MCQ reads additionally require an active parent with a ready five-question quiz. Publisher leases and all unrelated collections remain inaccessible. Rules deployment is separate from the publisher workflow.

Run isolated unit tests with `python -m unittest discover -s tests -v`. No paid APIs or production database writes are needed. Actual Firestore emulator and Android instrumentation verification are described in the delivery report.

Atomicity design follows [Firestore transactions documentation](https://firebase.google.com/docs/firestore/manage-data/transactions). The existing timezone schedule is supported by [GitHub workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax).
