# AceNews nightly publisher

The scheduled and manual runs share `current_affairs.py`. The requested start time is 23:59 Asia/Kolkata. Check the actual run time in Actions. Pushes only run tests. The Mac can stay offline during a scheduled run.

## From report to reader

1. The publisher reads permitted feeds, deduplicates stories and checks each page before sending it to the AI queue. It respects robot rules, access restrictions and takedowns. An inaccessible page does not disqualify other pages on that domain. The reader score uses the headline and up to 2,600 cleaned characters. Scores below 70, primary reports under 250 cleaned words and blocked pages stop here. Reading-time banners and standalone sharing controls are removed before counting.
2. The research step looks for matching reports from other feeds, World Bank documents and Crossref abstracts. It excludes repeated reporting and calendar words as search signals. The editor chooses from retrieved documents only. A second source must contribute an identifiable detail in the explanation and its own evidence fact. A report from a priority publisher can run in `single_source` mode when research is unavailable or irrelevant. This requires a full report of at least 250 cleaned words and three facts supported by that report. The priority list is in `acenews/quality.py`. An RSS snippet cannot qualify for this exception.
3. Qwen extracts notes and drafts the story. AceBrain uses the existing Gemini editor for source selection, editing and review. Names, dates and quantities are selected by ID and checked against the original text. A unique equivalent formatting can be restored automatically. Missing values, invented claims, changed values and copied sentences block publication. The originality check excludes protected details and scores eight-word matches across the whole edition. Small matches trigger a warning. Substantial copying stays blocked.
4. The Brief targets 40–50 words. A length outside 36–78 triggers a dedicated brief repair. The main body needs at least 145 words over 3–5 paragraphs. A complete edition includes what happened, background, impact, an exam concept, three cited facts and three revision questions with answers. IndicTrans2 translates the English edition. An editorial pass checks each language and five bilingual quiz questions. These checks reduce mistakes and copying. They cannot guarantee accuracy, legal clearance or monetization.
5. On a live run a near miss with a generated draft goes to `_pending_review/{id}` with `status=pending_review`, `is_active=false`, issues, source links, a hash of the retrieved primary text, selected source details and any quiz rejection reason. Review these privately in the Firebase console. Pending items are separate from the public collection and do not consume the ID there. A verified publication for that ID removes the pending entry in the same transaction. A preview writes neither pending nor public records. No raw passages are included in the diagnostics. A zero-yield editorial run reports `no_publication` and a warning. Infrastructure and verification failures still surface as errors.
6. Download the `acenews-report` artifact from the run for the next seven days. Its JSON includes counts, stop reason, item title, domain, access reason, score, word count, model calls, validation issues and warnings when available. The 1-article manual mode budgets 1,500 seconds. The nightly job budgets 8,400 seconds. Model calls already in progress can finish past that point.

## Offline diagnosis

Run `python replay_pending.py PATH_TO_FIXTURES --report ../replay.json` from the backend checkout with its test dependencies. A single private export or a directory of JSON exports works. Keep these files outside Git. The command does not call a model, fetch pages or access Firebase.

Each fixture contains a `firestore` object holding the inactive document, a `retrieved` object with primary text and optional SHA-256, and a `secondary` map from referenced URLs to text. For exports without a source title, include the run report item as `report`. A changed primary hash stops replay. Older documents lack the selected details. Their replay skips the missing-value and required-context checks. The report cannot certify publication.

If the same section issues persist on consecutive attempts, automatic editing stops. Repairs retain the other sections. A failed quiz can trigger at most two individual question repairs and a second audit. The runner records the final reason and holds the draft if any of the five questions still fail.

## GitHub Actions

Choose **AceNews Daily Current Affairs** in Actions. The manual default is `preview`. For a bounded test select an article limit of 1.

| Mode | Result |
| --- | --- |
| `validate` | Isolated tests without model downloads or publication credentials |
| `model-check` | Prepare caches and exercise both local models on synthetic input without Firestore |
| `preview` | Read feeds and Firestore, run generation and review with a local image placeholder, skip writes |
| `publish` | Write up to the selected limit and read back key bilingual fields |
| `backfill-plan` | Inspect five legacy rewrites without applying them |
| `image-check` | Exercise the image service |

The daily target is up to 50 articles. Actual volume depends on source access, review results and CPU time. `ACENEWS_RUN_SECONDS` limits when new model work can start. The scheduled default is 8,400 seconds. `ACENEWS_EDUCATION_MAX_CALLS` limits remote generation requests to 220 before transport retries. The summary records cache hits, rejection counts, accepted writes and read-back IDs. Check these counts before assuming an edition went live.

The Linux runner restores a Python 3.11 environment and pinned Qwen Q8 GGUF and IndicTrans2 snapshots. A cache miss triggers installation or download. Verify the model hashes before saving the cache. When changing a model revision update the corresponding cache key and hashes. The CPU runtime is checksum-verified and stored alongside the weights. The dependency caches exclude credentials. Keep the existing `HF_TOKEN` with gated IndicTrans2 access, `GEMINI_API_KEY`, `ACENEWS_IMAGE_API_TOKEN` and `FIREBASE_SERVICE_ACCOUNT_JSON` in repository secrets. Model downloads use the HF token only during preparation.

## Mac checks

Use Python 3.11 with `requirements-ai.txt`. The Mac uses the existing full Qwen checkpoint. In the backend directory run the following checks.

```sh
.venv-acebrain/bin/python -m pytest -q
.venv-acebrain/bin/python -m acenews.models
HF_HUB_OFFLINE=1 .venv-acebrain/bin/python -m acenews.smoke
```

A local preview requires the existing Firebase service account file, `CONTACT_EMAIL` and the Gemini key. Leave `ACENEWS_PUBLISH` unset for a preview. Never commit credentials, article exports or model weights.

## Firestore contract

The publisher writes `current_affairs/{id}` and private `_article_sources/{id}` in a transaction with a stale-write check and a final takedown check. The public source reference uses the publisher name and link. The private record has a source title, hash, extracted notes and the URLs and hashes of retrieved research. The transaction checks takedowns for all cited sources. The workflow verifies study fields on read-back and logs section counts. Raw report bodies stay out of Firestore.

New articles use `content_schema_version=4`, `content_version=acebrain_study_v2`, English top-level fields and `localizations.en` and `localizations.hi`. Both maps contain title, brief, content, what_happened, background, key_facts, why_it_matters, exam_relevance and revision_points. Active stories require `publish_state=published` and `translation_status=ready`. Every new study edition requires five validated questions. Each entry of `fact_source_ids` maps the corresponding localized fact to a zero-based index in `evidence_sources` (label, URL, date). Index zero is the original report. The source_mode field is single_source or multi_source. Revision items use the format `question? → answer`.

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

The JSON above is a fictitious schema example.

Quiz generation produces five bilingual questions with four options each and a shared answer index. Structural validation checks metadata, evidence quotations, extractive correct answers, option uniqueness, duplicate/near-duplicate stems and both languages. Malformed individual questions receive at most two targeted repairs. A separate model review checks entailment, ambiguity, distractors, translation alignment and exam relevance. These checks reduce hallucinations; model review is not a mathematical proof of factual correctness. The conservative extractive-answer requirement can reject otherwise valid conceptual/statement questions.

## Legacy records

Normal runs leave existing document IDs alone. To preview five older stories run `python current_affairs.py --backfill --limit 5`. This can call the models and updates a local cursor. Applying a backfill with `--apply` regenerates content and can put unsuitable articles on hold. It exports prior records to a private local JSONL file. Use `--after DOCUMENT_ID` for the next page.

## Android

The saved global language setting selects already-loaded localized content across feed, search, Vault and reader without network translation. English-only or failed Hindi articles retain readable English and a visible reader fallback. Local snapshots retain both maps. Hindi uses the existing Devanagari font with expanded line height. Static interface strings are Android resources selected without recreating navigation.

Reader → Test your understanding → `quiz/{articleId}`. Learn lists prepared article quizzes. The repository loads questions only on quiz entry (five documents, defensive limit six), validates count/IDs/hash, uses a bounded memory cache and Firestore disk cache, and offers server retry on errors. The test ViewModel uses SavedStateHandle for choices, position and submitted state. Results calculate locally, show correct/incorrect/unanswered counts, explanations and retake. Language switching preserves selections and result. Latest attempts stay in existing local preferences; scoring is for learning, not competitive ranking security.
