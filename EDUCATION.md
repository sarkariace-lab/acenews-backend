# AceNews nightly publisher

The scheduled and manual runs share `current_affairs.py`. The requested start time is 23:59 Asia/Kolkata. Check the actual run time in Actions. Pushes only run tests. The Mac can stay offline during a scheduled run.

## From report to reader

1. Fetch permitted pages and RSS summaries, respect the source policy, robots rules and takedowns, then remove previously seen links. Exact duplicate checks query only the IDs in each feed. Approximate title and fact matching uses the last 200 updated records plus accepted stories from this run. The source blocklist remains mandatory.
2. Qwen2.5-1.5B-Instruct extracts notes from up to 4,200 cleaned characters. AceBrain compares other recent feed entries and fetches matching full reports through the same permission and takedown checks. It also searches the World Bank and Crossref indexes with a few topic keywords. It considers reports up to three days old and abstracts from the current or previous four calendar years. A missing second source puts the story on hold before drafting. A different website alone cannot establish independent reporting.
3. The backend builds a list of exact source names, dates and quantities. The sourcing model selects IDs from this list along with a specific detail from another document. Missing details in a Qwen draft go to the editor and a second independent check before translation. The code checks them against the primary text and asks Qwen to draft from filtered notes and these details. Calendar words do not count as search matches. An extra reference must contribute an identifiable detail to both a cited fact and the explanation. The existing Gemini service receives the draft and bounded evidence excerpts to edit and expand the English edition. Every edition needs distinct headlines, a 42–78 word brief, at least 145 words across 3–5 body paragraphs, an event summary, background, impact, an exam concept, three attributed facts and three revision questions with answers. The editor repairs fields that fail length, originality or evidence checks while preserving the other sections. After a truncated draft, Qwen tries a shorter response. Editors and translators can insert protected markers that the backend expands into original values. The code restores a reformatted date or quantity only when the original is unambiguous and the value and units agree. Every repaired field goes through validation again.
4. IndicTrans2 translates the approved fields. Gemini polishes the Hindi, audits both languages against the references and checks each indexed claim. One fact must cite the original report. A different fact must cite a retrieved document from another source and domain. The audit checks that this evidence contributes relevant dated context in the body or background. Duplicated reporting, tangential studies and misleading comparisons must be rejected. The pipeline also checks spelling, date order, numeric formatting, units, acronyms, paragraph counts and five bilingual MCQs with evidence and a separate quiz review. The Hindi text retains protected names and values in their original script. The quiz checks factual wording in stems, correct answers and explanations. A rejected question gets an individual repair before a fresh review of all five. Unverified editions stay out of the feed. Literal checks cannot establish that a number belongs to the right person or that every relevant name was extracted. A separate model review checks these relationships and can still make mistakes.
5. Run the image and final publication checks. Only reader-eligible stories enter the scheduled publication batch. A failed story is skipped and can be retried. No source-text fallback is allowed. A run with zero accepted stories fails visibly. These checks reduce copying and factual errors without guaranteeing originality, legal clearance, accuracy or monetization.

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

New articles use `content_schema_version=4`, `content_version=acebrain_study_v2`, English top-level fields and `localizations.en` and `localizations.hi`. Both maps contain title, brief, content, what_happened, background, key_facts, why_it_matters, exam_relevance and revision_points. Active stories require `publish_state=published` and `translation_status=ready`. Every new study edition requires five validated questions. Each entry of `fact_source_ids` maps the corresponding localized fact to a zero-based index in `evidence_sources` (label, URL, date). Index zero is the original report. Revision items use the format `question? → answer`.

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
