# AceNews nightly publisher

The scheduled and manual runs share `current_affairs.py`. The requested start time is 23:59 Asia/Kolkata. Check the actual run time in Actions. Pushes only run tests. The Mac can stay offline during a scheduled run.

## From report to reader

1. Feed requests report the robots decision, HTTP status or exception type. Transient failures and empty feeds get up to two retries with backoff. Takedowns, robots denials, paywalls and subscription markers stop access. A subscription page is skipped on its own, and the next story of the outlet is tried. The exam desk (acenews/desk.py) rates every headline for government exams, joins reports of one event and puts the most useful events first.
2. Preflight checks the page and reader score before generation. The cleaner removes navigation, author boxes, disclaimers, timelines, related links and price widgets. The source minimum is ceil(MIN_BODY_WORDS / 0.8). The body may use at most 75% of cleaned source words. With a 145-word minimum this means 182 words for the first test and 194 to fit a complete article. Research checks other feeds, World Bank and Crossref before using a model. A second source must contribute relevant, cited evidence. A priority full report can qualify alone with three supported facts.
3. AceBrain freezes up to eight primary details in the source plan. Quantities in the headline and lead, calendar dates and qualifying multiword names have priority. Decimal amounts, currencies, percentages, units, ranges, partial dates and Hindi forms compare by value. Unsupported figures or less than 60% coverage of required figures and dates across the edition block approval. Each evidence fact must match its cited source. Missing names, case differences and an omitted currency on an otherwise matching amount produce warnings. A different currency blocks approval. The final bilingual audit still checks identity, roles and scope.
4. Qwen drafts from notes. The editor targets a 40–50 word Brief, 3–5 complete paragraphs, background, impact, an exam concept, three facts with sources and three revision cards. The cleaner removes filler sentences and handles protected name markers before checks. Copied passages remain blocked. Repairs target the failing field. A unique same-unit error with shared context can be corrected automatically, then rechecked. Ambiguous comparisons never use fuzzy name guesses. Two identical issue sets stop retries. A draft held for review stays inactive in the private _pending_review collection.
5. IndicTrans2 translates the approved English sections. Hindi must preserve values, meaningful acronyms and protected identities. Natural Hindi equivalents are allowed. Both languages must pass editorial review before quiz work. The quiz writer proposes eight questions. acenews/mcq.py gives statement questions their fixed options, takes the key from the explanation and moves the right answer. Local checks compare evidence and answers including supported partial dates, reject equivalent answer options, replaced laws and contradictions between key and explanation, and enforce language rules. All that pass go to one review, which solves them without the key. The five best of those it answers the same way are kept. At most five individual repairs are allowed within the call budget.
6. By default a fully approved story can publish with quiz_status=pending, a reason code and no questions. Set ACENEWS_REQUIRE_QUIZ=1 to require five approved questions immediately. Remaining time can fill pending quizzes. The quiz-backfill mode runs separately. Each update checks the active state, content hash, latest document version and source blocks before writing the questions and readiness fields together.
7. A generation attempt has a 120-second deadline and six Qwen or Gemini calls including transport retries. Gemini requests use up to 100 seconds within the remaining time. In-flight CPU work can finish late. A service outage gets one retry at the queue tail when budget permits. No outage is recorded as a permanent rejection. Preview never writes. Scheduled zero yield raises an error. The job summary reports accepted stories and estimated minutes. Download the acenews-report artifact within seven days for details. Diagnostics contain bounded values and codes, never source bodies.

## Offline diagnosis

Run `python replay_pending.py PATH_TO_FIXTURES --report ../replay.json` from the backend checkout with its test dependencies. A single private export or a directory of JSON exports works. Keep these files outside Git. The command does not call a model, fetch pages or access Firebase.

Each fixture contains a `firestore` object holding the inactive document, a `retrieved` object with primary text and optional SHA-256, and a `secondary` map from referenced URLs to text. For exports without a source title, include the run report item as `report`. A changed primary hash stops replay. Replay reuses a frozen source plan when available. For older exports it derives required details from cleaned evidence and reports reconstruction limits. The report cannot certify publication.

Run ACENEWS_PRIVATE_FIXTURES=/private/path python -m pytest -q to include private replay exports. Store each run in a separate subfolder to preserve repeated story IDs. No export belongs in source control.

## GitHub Actions

Choose **AceNews Daily Current Affairs** in Actions. The manual default is `preview`. The default limit is one article.

| Mode | Result |
| --- | --- |
| `validate` | Isolated tests without model downloads or publication credentials |
| `model-check` | Prepare caches and exercise both local models on synthetic input without Firestore |
| `preview` | Read feeds and Firestore, run generation and review with a local image placeholder, skip writes |
| `publish` | Write up to the selected limit and read back key bilingual fields |
| `backfill-plan` | Inspect five legacy rewrites without applying them |
| `quiz-backfill` | Fill pending quizzes on active study articles only |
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

New articles use `content_schema_version=4`, `content_version=acebrain_study_v2`, English top-level fields and `localizations.en` and `localizations.hi`. Both maps contain title, brief, content, what_happened, background, key_facts, why_it_matters, exam_relevance and revision_points. Active stories require `publish_state=published` and `translation_status=ready`. Ready quizzes require five validated questions. Pending quizzes have has_quiz=false, quiz_question_count=0, null quiz and null quiz_content_hash. Each entry of `fact_source_ids` maps the corresponding localized fact to a zero-based index in `evidence_sources` (label, URL, date). Index zero is the original report. The source_mode field is single_source or multi_source. Revision items use the format `question? → answer`.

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

Quiz generation produces five bilingual questions with four options each and a shared answer index. Structural validation checks metadata, evidence quotations, extractive correct answers, option uniqueness, duplicate/near-duplicate stems and both languages. Malformed individual questions receive at most two targeted repairs. A separate model review solves the questions without seeing the key or the explanation. Its marks must equal the key. It also checks ambiguity, distractors, translation alignment and exam relevance. These checks reduce hallucinations; model review is not a mathematical proof of factual correctness. The conservative extractive-answer requirement can reject otherwise valid conceptual/statement questions.

## Legacy records

Normal runs leave existing document IDs alone. To preview five older stories run `python current_affairs.py --backfill --limit 5`. This can call the models and updates a local cursor. Applying a backfill with `--apply` regenerates content and can put unsuitable articles on hold. It exports prior records to a private local JSONL file. Use `--after DOCUMENT_ID` for the next page.

## Android

The saved global language setting selects already-loaded localized content across feed, search, Vault and reader without network translation. English-only or failed Hindi articles retain readable English and a visible reader fallback. Local snapshots retain both maps. Hindi uses the existing Devanagari font with expanded line height. Static interface strings are Android resources selected without recreating navigation.

Reader → Test your understanding → `quiz/{articleId}`. Learn lists prepared article quizzes. The repository loads questions only on quiz entry (five documents, defensive limit six), validates count/IDs/hash, uses a bounded memory cache and Firestore disk cache, and offers server retry on errors. The test ViewModel uses SavedStateHandle for choices, position and submitted state. Results calculate locally, show correct/incorrect/unanswered counts, explanations and retake. Language switching preserves selections and result. Latest attempts stay in existing local preferences; scoring is for learning, not competitive ranking security.
