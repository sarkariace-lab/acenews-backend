# AceNews publishing and media changes

## A start of the app costs a handful of reads (25 December 2026)

- The app read every live article by itself. On 25 December that was 142 reads and 4.8 MB for every start, and more every day. The free plan of Firestore has 50,000 reads a day and 10 GiB of downloads a month for everything together, so about 70 starts a day would have used up the downloads, and Firestore then stays off until the month ends.
- acenews/feed.py writes the live articles into bundles, one for each half of a day in India, as gzipped JSON with the fields that the app shows. feed/index lists them with a version. The app (from 1.9 on) listens to the index and downloads only bundles with a new version: 7 reads and 0.6 MB for the first start, 2 reads for the next one, 3 after a new edition.
- current_affairs stays as it is. Older versions of the app read it, and a newer one does when there is no index or a bundle cannot be read.
- Everything that changes an article brings its bundle in step: the edition (every 15 minutes and at the end), the photo repair, the relevance job, the quiz backfill, corrections, hide, takedown and the tools that are started by hand. tests/test_feed.py finds a new tool that forgets it.
- At its end every edition looks again at the articles of the last 24 hours, in case a job died in between. feed.yml checks or rebuilds all bundles by hand, for example after a change in the Firebase console.
- The rules let everybody read a bundle by its name. Nobody can list or write them.
- The jobs share the same 10 GiB, and they used 78 MB a day, more than a fifth of it, because they read whole articles to look at one or two fields. relevance/publish.py and repair_images.py now ask only for the fields they need: 7 MB a day together with the bundles, and no longer more with every new article.

## Instant Premium, free checks and one photo per story (25 December 2026)

- A purchase opens Premium at once. The app hands the purchase token over as before, and the rules now open the exam questions for 15 minutes while premium/job.py asks Google Play. A refused purchase stays closed, and after a made-up one the reader waits for every answer for a day. Before, a reader waited for the job (27 seconds in the middle, up to five minutes), and at the end of each paid period the app showed a lock until the job had looked again.
- The rules also read the end date in premium_status, which reaches the phone before a new ID token does.
- An error while a purchase is acknowledged no longer rejects a paying reader.
- Every signed-in reader opens the exam questions of two stories a day free. free_checks/{uid} holds the stories of the day, the rules count them in Indian time, and the account cleanup deletes the document with the account.
- No photo comes twice. acenews/photos.py keeps a record of every photo that a story has had and sends it to the image service with each request. Before, a photo was used twice within seven days, and the story after that got a category card.
- repair_images.py runs after every edition and gives each story with a card, or with the photo of a newer story, one of its own. photos.yml starts it by hand.
- tests/test_rules_emulator.py checks the rules against the Firestore emulator.

## Exam-first selection

- The feed list covers PIB, Akashvani News and DD News, more sections of The Hindu, Indian Express and BusinessLine, and further open outlets. One outlet may have several feeds. Akashvani and DD News carry the whole story in the feed, so their pages are not fetched. PIB refuses crawlers in robots.txt and The Hindu's reports are behind its subscription. Neither is worked around. Their events are written from open outlets.
- acenews/desk.py replaces the keyword ranking. Gemini rates every headline for government exams, reports of one event are joined, the best events are compared with each other, and the chosen list is read once more as a whole for events that still appear twice. The keyword rules only order the day when Gemini is out of reach. A headline from a closed page still counts as a sign that the event matters.
- Each event has one queue row with its open reports. A report that is closed or too short is replaced by the next one before any model call. An important event whose first draft is rejected gets one more try from another outlet.
- The page reader keeps the paragraphs that belong to the story the publisher declares in its page data. Share prices, login windows, reader comments and other stories no longer reach the writer.
- Gemini outages are waited out within the run's time. A model whose daily requests are used up rests for 20 minutes before it is asked again, and the run saves what is ready when no model is left. The larger models, with few free requests, are kept for the one step that compares the best events. gemini-4-hydrogen comes first there, because it judged exam news best in a test on 150 headlines.
- Every accepted article is saved right away and on its own. A machine that stops loses only the article it was writing, and one that fails its last check no longer stops the ones after it.
- A sentence with a figure that no reference gives, such as an Article number from memory, is taken out if its section can do without it. Otherwise the editor gets the section back. A body above 75% of the report's length is shortened from the end, and required details stay.
- The Hindi checks accept ordinary spellings of names, dates, amounts and units, and translated words inside a name (Ltd, Act, Ministry). The number in a name such as HTT-40 may be said again. A changed figure still blocks the article.
- acenews/dates.py adds the calendar date behind a report's words such as today, Tuesday or in May. The editor writes that date, and the value check and the auditor accept it. A word that could mean two dates in one report gets none. Lists and ranges of days (November 5, 7 and 18) are read as dates in both languages.
- The run summary shows the desk's counts. The log lists every chosen event with its value and the reports joined to it.
- GitHub's late fallback only looks for an edition started since midnight in India. One started by hand during the day no longer cancels the next night's fallback.

## After the first 50-article night (22 December)

- Stories were lost to our own checks. "Subscriber" in a pension story was cut as website text, a day of publication that no report gives stopped a cricket story, and 218 MT was not read as 218 million tonnes. The website filter now only matches a site's own offers, such a date is taken out and its sentence kept, and MT, LMT and MMT are units.
- Two short reports of one event by independent outlets are joined: the longer one leads, the other is the second source, both are cited and their words count together. The log says SHORT REPORTS JOINED.
- If the only fault of an article is that its second source found no place in it, and the main report is long enough alone, it becomes a single-source edition after the full checks. The log says SECOND SOURCE UNUSED.
- The editor gets up to three passes instead of two. Several wrong figures are repaired in one request. The same faults twice still end the article.
- The exam desk's category decides where an article is filed. Keywords only refine it, so a visa story with the word technology is no longer filed under Science.
- Headlines name the scheme, law, body, place or person. The reader never sees "the source says".
- There is one Hindi prompt with names in Devanagari. A repeat tells what was wrong, and English words left in the Hindi text get one more try. Translated terms such as Foreign Portfolio Investors are left to the audit.
- Quiz labels are an enum in the request, and an answer such as "SSC_CGL/SSC_CHSL" is read as meant. It no longer costs the question.
- robots.txt is read as RFC 9309 defines it on every Python version: * and $ are wildcards and the longest rule wins. Python 3.11 ignored them. UN News currently refuses its feed to us with such a rule, so it is skipped as long as that rule stands.
- A manual run may have 25 articles with 320 model requests. The free quota is about 1,000 requests a day from 13:30 IST and a full edition takes up to 600, so a second full one does not fit on the same day.

## Right answers and current facts (23 December)

All 28 articles and 132 questions of the first long night were read. The stories were well chosen. The faults were in the quiz and in facts that had changed.

- The quiz reviewer no longer sees the key or the explanation. It marks every numbered statement as true, false or not given, and every option of a direct question as right or wrong. The code compares these marks with the key and drops a question if they differ. Shown the key, the reviewer had agreed with 132 of 135 questions, wrong ones among them. A second model does this review and the check of static GK, so that one model does not confirm its own mistake. Neither costs an extra request.
- acenews/mcq.py writes everything in a question that has a fixed form. The options of a statement question can always express the truth: a question whose explanation called statements 1 and 3 correct had been published with the key "1 only". The key follows the explanation, and a question that contradicts itself in either language is sent back.
- The right option of a direct question was the first one in 46 of 49 cases, and the false statement nearly always came last. The code now moves both. Statements only change places if each can stand alone, and the explanations are renumbered in both languages.
- Explanations state the fact. "The text states that" and "as per the provided text" are taken out. A number in an explanation must come from the article or the question.
- acenews/recent.py lists laws and official series that were replaced lately, such as the Foreigners Act, 1946 or the eight core industries. The static GK writer, its checker and the article auditor get the list. A static GK point or a quiz question that gives the old state as valid is dropped by the code. Add a line and a pattern there when a law or a series is replaced. Static GK also leaves out office-holders, ranks and counts that change from year to year.
- The standing sentence about the eight core industries at the end of the monthly report describes the old series and is left out when the report is read. Numbers written as they are read on the radio ("one thousand 660 crore") become 1,660 crore.
- Articles write December 22 instead of 22 Dec. A headline may not present a plan as done. Sentences about "the evidence" or "a research paper", and a replaced law in the article, get one repair and never cost the article.

## The whole day of the big papers (23 December)

- A feed shows only the last reports of its section. At midnight on 22 December the national feed of The Hindu reached back 3.7 hours, and 156 of its national reports of that day were never seen by the exam desk. NEWS_SITEMAPS in current_affairs.py lists the news sitemaps that five papers declare in robots.txt for news readers. Each has every report of about two days with headline and time. acenews/sitemaps.py takes the last 30 hours of the sections named there. City news, markets, entertainment and press releases stay out.
- The Hindu marks every page as paid (14 of 14 looked at). Its headline tells the desk that an event matters, and an open paper has the report. On 23 December 19 of its headlines had an open report among the feeds, with the sitemaps more than 60. Closed papers no longer use up the three tries for a second source.
- The Tribune is new. Its pages are open, and it has the agency reports in full. Indian Express and Financial Express answer 403 to GitHub's machines. The place and "(ANI)" at the start of such a report and the note at its end are taken off.
- The desk reads up to 2,400 headlines instead of 1,400. An edition has about 1,900, which costs about 11 more requests.

## Days, counts, Houses and studies that no report gives (23 December)

- An article on rare diseases was dated December 23, the day its report came out. The policy had changed the day before. The value check accepted the date because the source had the year 2026 in "2026-27". A date must now be given as exactly as the article states it. Only the year may be added to a day and month.
- "This financial support" was read as the financial year 2026-27, and "over the previous year" was counted from today even if the sentence spoke of 2025-26. Both are fixed in acenews/dates.py.
- A day stays only if a sentence or the headline of a report speaks of it. The day on which the second report came out no longer counts. "The RBI warned on December 22" also needs a report in which the RBI spoke that day: it had taken the day of the UN weather agency. Otherwise the day is taken out and the sentence kept. The log says DROPPED DATE.
- Of 141 days in the articles that were live, this takes out the wrong ones only.
- "Sorts diseases into two groups" is taken out if no report gives that number. The report had only named Group 1 and Group 2 for five new diseases. The log says DROPPED COUNT.
- "Parliament Approves Additional Funding" was the headline of a report in which only the Lok Sabha had approved it. If the reports know of one House only, the headline and the summary name that House. The log says RIGHT HOUSE.
- Hindi: "common trap" had become "सामान्य जाल" (a net) in 15 of 42 articles and "High Commissioner" "उच्च आयुक्त". Articles and quizzes now say "आम गलती" and "उच्चायुक्त".
- A research paper found by its words alone is no second source. It is looked for only if the report itself is about research. The four articles that had such a paper had long enough reports without it.
- "Ten trade agreements covering 39 countries" had become "39 trade agreements", with a quiz question on it. The value check only sees that 39 is in the report. The auditor now gets every day, and every number that stands before another word than in the report, together with the report's own sentence (values_to_check). Over 46 live articles that is about two days per article and nine numbers in all.
- "In 2026" had become "2026 Fiscal Year", which means 2025-26 in India. A fiscal year is now written as the report writes it. The log says RIGHT YEAR.
- A page with live updates mixes many events and changes all day. Such pages are left out when the reports are collected.
- Static facts have to be about something the story names or deals with, and for an index, award or day they say first who publishes or gives it. A tourism index had come with the Indian Forest Act.
- A quiz called "The Secretary approved the guidelines on December 20" correct. The article has a review on December 20 and an approval without a day. A statement that the key calls right now has to share a word for its event with a sentence of the article on that day, otherwise the question is asked for again (day_of_another_event). Among 246 live questions it finds this one only.
- "The report does not state that ..." is no answer for a student. The editor gets one chance to write it anew, as for other talk about sources.
- Hindi: millets are "श्री अन्न". "बाजरा" is pearl millet only.

## Big stories that small things cost, and English in the Hindi (23 December, afternoon)

- The run of the afternoon reached its 25 articles, but seven stories with an exam value above 80 fell on the way. Each reason is now gone or costs one repair instead of the story:
  - "two" as a word in a report was a missing figure for the India-Germany summit. A bare small count may now be missing or written as a digit.
  - "Mandhana, 30," and "30 वर्षीय" are the same age. The value check saw a number without its unit.
  - A detail of the second source that is cited but not explained costs one repair, never the article.
  - If the auditor refuses the second source as context, the article is written again from the main report alone. The log says SECOND SOURCE DROPPED.
  - Notes of the editor that are refused are asked for a second time, with the reasons. The log says EDITOR NOTES refused.
  - The shortest report has 154 words instead of 174 (body_margin 25). The three open reports on the new head of BSNL had 158 to 163.
- The exam desk waited 20 minutes for three overloaded models. All waiting of this kind together may now take 8 minutes, after that the next model is asked.
- The auditor writes a verdict on every sentence, with the words of the report that settle it, before it decides. It had approved "39 trade agreements" from a report on ten agreements with 39 countries, because it had to answer "approved" first. Tried on real articles with their reports and on five with one fact turned round: it finds the 39 agreements in all four places, a Security Council that "appoints" instead of recommending, and a wrong city, and it approves the right articles as before. One reversed statement of a politician still gets through. An edition with a contradicted sentence never passes, and the editor gets the sentence beside the words of the report.
- "Introduced the Bill on December 23" had the day of the debate, the Bill had come two days earlier. A step such as introduced, passed or signed keeps no day if the reports put the same step on another day. In 48 live articles this finds that Bill only. The log says DROPPED DATE.
- 21 of 53 articles had English in their Hindi: "Rs 24.77 lakh crore", "September 30, 2026", "Ministry of Commerce and Industry". The quiz writer had even been told that names may stay in Latin letters. acenews/hindi.py now writes amounts, dates and units in Hindi and takes the names of ministries and institutions from acenews/config/hindi_names.json. The ministries are those of the Hindi text of the Allocation of Business Rules. Other names of two or more words go through the local translator, and an answer with other figures or English left in it is not used. Acronyms, single names such as SpaceX and a name in brackets stay.
- The check after that clean-up still asked for the Latin letters of an acronym, so "14 अरब डॉलर" for "USD 14 billion" or "संयुक्त राष्ट्र महासभा" for "UN General Assembly" sent right Hindi back. The two runs of the day asked for 14 such repairs. A currency or unit beside a figure is now left to the number check, which compares it anyway, and UN, US, ODI, BC and some 20 other acronyms may be written out as newspapers do. A missing one still fails.

## A deleted account leaves nothing behind (23 December, night)

- 30 days after the request, `account-cleanup.yml` used to delete the sign-in account and the request. The Premium records (`premium_requests`, `premium_status`, `_purchases`) and the reports of wrong matches stayed with the account ID. They now go with the account, as the privacy policy says. The request itself is deleted last, so the next run finishes what an error left behind.
- The job checks first that it can read these records. Otherwise it stops before it deletes anything, and the app takes no new requests after two days.

## A desk that knows whose each number is (23 December, night)

- Nine of 53 published articles gave a right value to the wrong owner: 39 countries became 39 agreements, the day of a statement became the day of the event, one House became the whole Parliament, and a statement was turned round. Stricter audits did not solve this. In a trial with two auditors both passed four of the eight mistakes that were put back, and they stopped right articles.
- Now a data sheet is made before anything is written (`acenews/datadesk.py`). It lists every value, act and view with its owner, its meaning, its day and its direction, and the mix-ups that these reports invite. Code keeps only rows whose words and values stand in the report. The editor writes from the sheet, and the auditor and the correction get it too.
- The request that chooses the second source brings the sheet along, so it costs no request of its own unless a story has one report only. The model behind it is the small Gemini model that answers in about ten seconds. Gemma 4 31B was tried for it and took 57 to 166 seconds a sheet, Gemma 4 26B did not answer.
- The sheet replaces the notes and the draft of the small local model, which took two minutes an article and saw only the first 4,200 letters of a report. The local model still drafts when there is no usable sheet. These notes may keep the words of the report, since only the editor reads them; the finished article is checked for copied wording as before. Of the nine mistakes the editor repeated several when it was given the old draft beside the sheet. From the sheet and the reports alone it got seven right and one nearly right, and a rule of ours now corrects the ninth. A first edit took one or two requests.
- What the auditor refuses is now corrected in both languages by one request, or left out (`acenews/mending.py`). Until now one wrong sentence cost a second article of four or five requests, and the story was lost if that failed too. An approved article is not held back by a sentence that merely goes beyond the report.
- The model that wrote a quiz no longer reviews it. GitHub starts `current_affairs.py` as a script, so the parts in `acenews` got a second copy of it, and their choice of another model reached no request.
- When no Gemini model answers, or their free requests of the day are used up, Gemma 4 31B writes on (`acenews/reserve.py`). It has a quota of its own and needs about a minute an answer, so an edition gets slower where it used to end. A quick model that is merely busy gets a second chance first. On such a slow night static GK is left out, because its two requests are worth more in the next story. The log has a line `Reserve model` for every try.
- "Used up, try again tomorrow" is not Google's last word. On 22 December Gemini 3.5 Flash-Lite gave 21 more answers from 36 minutes after that on, and on 23 December 3.1 Flash-Lite all 14 that a trial asked for after 43 minutes. Such a model is now asked again every 20 minutes, also while the reserve is busy.
- The reserve gets the source plan and the data sheet one after the other. Both together got no answer in ten tries.
- When a corrected article needs new Hindi, only the fields that are wrong are asked for.
- "The House was adjourned until Wednesday" means the Wednesday to come. An article of 22 December said that the Assembly met again on December 16.
- A plan stays a plan. A report said that a minister "will move" a Bill, and the article said that he moved it. The sheet calls such an act not done yet, but neither the editor nor the auditor minded. `repairs.still_planned` now compares the verbs: if the report has only "will move" for this person and this Bill, the article gets "was scheduled to move" for a day that is over, and "will move" for others.
- The log shows what the auditor refused (`REFUSED`), how it was put right (`STUDY MEND`) and which plans were put right (`STILL PLANNED`).

## No big story missed (23 December, evening)

- The desk now also reads the complete lists of 20 more open outlets, about 3,300 reports a day: Economic Times and its trade desks, ThePrint, India Today, Business Today, Outlook, The Statesman, Times Now, Free Press Journal, ABP Live, Bar and Bench, Devdiscourse, Asianet Newsable and the full lists of Mint, LiveLaw and BusinessLine (`OPEN_SITEMAPS`). All answered GitHub's machines. PIB, RBI, Business Standard and the Express group refuse automated readers and stay out.
- Of these, only events that no other headline reports are rated by Gemini (about 700, 15 requests): keywords or a second outlet must speak for them. On 23 December this found the Coir scheme, the PLI for autos, NITI Aayog's IP policy, SEBI's new rules and five shipbuilding clusters.
- Strong events (70 and more), and events that only paid pages report, get up to five more open reports from these lists. Gemini confirms that they tell the same event (2 to 5 requests). They are the replacement when the first report is paid, too short or its article fails our checks. On 23 December 51 strong events would have had 124 more reports.
- A report whose article failed our checks is tried once more in the next edition, after the event's other reports.
- The log and the summary of a run now name every story of value 80 or more that got no article, and why (`BIG STORY MISSED`).
- Paid press releases in the frame of a news page are refused, and from Devdiscourse only what PTI, ANI and Reuters wrote is taken. Asianet's headlines are machine-made, so it is never the only source.

## Two editions a day (23 December, evening)

- The news runs twice a day: 50 articles at midnight in India and 25 at 13:30, when Gemini's free requests for the day have just been renewed. The Cloudflare Worker starts both (mode nightly and mode midday). GitHub's own schedule at 00:00 and 13:40 is only the fallback and publishes nothing if the Worker's edition of that time already ran.
- Both editions use the requests of one day, which begins at 13:30: at most 400 for the midday edition, and the night needs up to 620 of about 1,060.
- A story that is already published, or was refused for good, is not written again. What the night could not reach comes first at midday if it is still among the best.

## Corrections of published articles (23 December)

- Five of the 28 articles had facts or answers that were wrong when they went live. acenews/config/corrections/2026-12-23.json holds the exact old and new wording of each, the reason and the pages it was checked against. acenews/corrections.py replaces the wording in every copy, renews the hashes, runs the checks of a new article and writes the article and its questions in one transaction. A withdrawn, blocked or meanwhile changed article is left alone, and a second run changes nothing.
- Start the workflow "AceNews corrections" by hand. Without apply it only lists what would change. For a new correction add a file to that folder; to undo one, add a file with old and new exchanged. Pairs under "hi" change the Hindi side only.
- A month at the end of a statement no longer takes the number of the next one. "... in March." followed by "2." was read as March 2, which the Hindi does not have, so a right question was thrown away.

## Old articles out of the app (23 December)

- The app asks for every article with is_active true, so the articles of the earlier pipelines were still in its list. acenews/hide.py takes the articles saved before a given time out of the app. Nothing is deleted: text, picture, quiz and premium analysis stay, and the field hidden notes the former state.
- Start the workflow "AceNews hide articles" by hand. "check" only counts and lists the ids. "hide" and "restore" need the number that the check has shown and change nothing with any other. "ids" limits either to single articles.

## After run 118

- The newsroom now cleans both references before extracting facts. It removes bylines, disclosures, related links, calendars, market widgets and reading controls. The article plan keeps at most eight required values and names through every edit and replay. The shared English and Hindi parser handles equivalent monetary amounts, units, number words, ranges and partial dates. Unsupported values and coverage below 60% still block publication. Headline rewording, name case and absent currency labels receive separate treatment. See EDUCATION.md for the full policy.
- Literal diagnostics identify the section, expected and observed values, decision and total findings. A unique grounded unit correction is logged and rechecked. Other repairs target individual sentences or sections, including the title, repeated sections and short briefs. Recognized protected markers are resolved and boilerplate sentences removed before revalidation. Duplicate issue sets stop after two attempts. Editorial checks and source overlap still apply.
- Eight proposed quiz items compete for five places. Answer and evidence comparison normalizes punctuation and values, including partial dates supported by the evidence. Equivalent numeric options count as duplicates. Natural Hindi names are supported while numeric alignment, genuine acronyms, Devanagari sentences and approved evidence remain mandatory. Up to five local item repairs and one audit fit within the generation budget. A reviewed bilingual article can publish with a pending quiz by default. ACENEWS_REQUIRE_QUIZ enables strict mode. Backfill uses a transaction with content, status, source block and stale-write checks at the end of a run or in quiz-backfill mode.
- The AceNews2 Android contract is unchanged. Article.quizReady checks ready state, count and hash. ReaderScreen shows the pending message and keeps the article readable. Firestore rules restrict question reads to active ready editions. No Android migration is required for this state.
- Boundary-aware filters admit agricultural, border, justice, wildlife, inflation and disinvestment news, exclude trading tips and narrow promotion matching. Category floors were adjusted using logged headlines. The source minimum scales with body size and a 75% body cap. Feed failures and empty responses expose safe status and retry diagnostics. Page access, depth, reader score and research matching precede generation. Three subscription hits defer the publisher for the run.
- Private _source_stats records attempts, passes and preflight failures for queue ranking. Private _rejected_urls stores a hash, reason and code version. Subscription, insufficient depth and robots denials stay skipped until the record is cleared. Validator rejections expire on a changed version. Transient generation errors get one queue-tail retry. Preview skips database writes.
- Each generation attempt has six model requests and 120 seconds, with a 100-second Gemini timeout bounded by time left. The scheduled run reads ACENEWS_RUN_SECONDS from repository variables, defaults to 8,400 seconds and fails visibly on zero accepted stories. The publish job times out at 180 minutes. Manual runs default to a one-story preview. Diagnostics always attempt report upload and show estimated minutes.
- Replay accepts separate private exports from repeated runs. The offline tests check the source hash when available and record exact English failures. A replay pass alone does not establish Hindi quality, quiz availability or publication.

## Before enabling ads

These checks reduce copying and misleading imagery. They cannot establish copyright permission, factual accuracy, human review or Google approval. Verify each publisher's terms, manually review generated explanations and credits, and keep unreviewed content off monetised screens. Google lists automatically generated material without manual review or curation among its examples of replicated content. See [publisher policy](https://support.google.com/publisherpolicies/answer/11190248?hl=en), [Play functionality](https://support.google.com/googleplay/android-developer/answer/9898783?hl=en) and [Pexels attribution](https://help.pexels.com/hc/en-us/articles/900005852323-How-do-I-get-unlimited-requests).

## Operating the news repository

Use Python 3.12+ and a free-tier-only project for the existing Gemini integration. The code does not change provider, provision infrastructure or enable billing. Provider quotas and billing settings are controlled separately. Never commit keys, article exports or env files.

```sh
python -m pip install -r requirements.txt
python -m pytest -q
python current_affairs.py
```

The last command reads Firestore, fetches evidence and uses the configured model when available. Set ACENEWS_PUBLISH=1 only for a publishing run. The GitHub daily schedule keeps its original selection queue. Pushes run validation only. Workflow backfill-plan performs a bounded model-assisted preview without Firestore writes when credentials are configured. No source body or unredacted prompt should be logged.

- current_affairs.py calls acenews/publication.py for registry, fetch, guarded generation and publication. Existing category caps, IDs, model transport, retry policy and selection queue remain. The legacy browser-style session is disabled.
- acenews/fetch.py checks robots for each allowed origin and each redirect, paces hosts, handles HTTP 429 and Retry-After and bounds transient pages to an eight-item memory cache. Restricted, inaccessible or thin evidence cannot be used. Configure the feed list via RSS_SOURCES and the source override below.
- acenews/editor.py and pipeline.py extract facts, then separately write English sections, shorter story titles and optional revision cards. They screen headline similarity, quotation reuse, overlapping four- and five-word runs, numbers, repetition, concrete exam hooks and near duplicates. Up to three writes are attempted. The headline template still has to pass the gate. Hindi comes from the English rewrite. The existing translation review also checks factual consistency and returns English back-translations for overlap checks. A rejected or missing quiz yields null. Legacy fields remain, including top-level aliases and the bilingual mcqs subcollection.
- acenews/storage.py atomically writes the article, questions, private provenance, rejection reasons and durable rolling media usage. Client-readable current_affairs records do not carry raw evidence or the internal source title. The protected _article_sources collection holds the source URL, title, name, publication time, SHA-256, facts and the rewritten title for matching. Restrict _article_sources, _blocks, _takedowns, _reports, rejections and _media_usage to administrators. Review deployed Firestore rules separately. Do not replace unrelated mobile rules with this repository's sample rules.
- New gated records have status=published or held. Only hero-eligible new records have is_active=true because the current app promotes the first active item in each selection. Lower-scoring published briefs remain available via HTTP. Legacy rows still need a full rewrite. The offline audit does not validate source overlap.
- The Science repository uses factbot/guarded.py for batch extraction, card writing and Pexels photo/video selection. A rejected card never gets an extractive substitute. It retains the last published day when insufficient cards pass. Its shared acenews modules are vendored so the private jobs can deploy independently. Keep shared changes synchronized.
- image_client.py accepts only v4 credited media from the authenticated image resolver. Stock imagery is identified as illustrative. Old signed routes serve local category cards. No publisher files are downloaded for the export or migration.

## Configuration

Set CONTACT_EMAIL to a monitored mailbox. The workflows default to the existing AceNews public support address and allow a GitHub variable override. Use the ignored firebase-service-account.json for the original scheduler or FIREBASE_SERVICE_ACCOUNT_JSON in Actions. The API and migration commands also accept GOOGLE_APPLICATION_CREDENTIALS. Set ACENEWS_PROJECT only for the intended Firebase project. Science uses FIREBASE_SERVICE_ACCOUNT or GOOGLE_APPLICATION_CREDENTIALS and FIRESTORE_COLLECTION. Keep GEMINI_API_KEY, ACENEWS_IMAGE_API_TOKEN and PEXELS_API_KEY in the environment. The stock refresh uses PEXELS_API_KEY on its own host.

Existing options include GEMINI_PRIMARY_MODEL, GEMINI_FALLBACK_MODEL_1, GEMINI_FALLBACK_MODEL_2, DEEP_AI_ENABLED, ACENEWS_MAX_ARTICLES, ACENEWS_EDUCATION_MAX_CALLS and GEMINI_MODEL for Science. IMAGE_BACKEND_BASE_URL or ACENEWS_IMAGE_API_BASE selects the HTTPS resolver. IMAGE_PUBLIC_BASE_URL selects the image server's published base. MEDIA_DB selects its SQLite ledger. The Firestore ledger remains authoritative across deployments.

ACENEWS_POLICY accepts a JSON object on each service. The defaults and regex lists are in acenews/config.py. Example for a publisher without permission for full pages:

```sh
export ACENEWS_POLICY='{"sources":{"The Hindu":{"fetch_mode":"rss_summary"},"Example":{"blocked":true}},"hero_threshold":70,"exam_threshold":40}'
```

Use the exact registered name. Available modes are full_text, rss_summary and disabled. A blocked source is skipped. News source overrides may include feed and base_url. Science uses url and base_url. Google News is summary-only and the existing news ranking filter excludes aggregators. Other keys include headline_similarity, fourgram_fraction, section_overlap, duplicate_similarity, attempts, title_length, card_length, source_words, brief_min, brief_max, min_facts, host_delay, reports_per_minute, dangling, walls, boilerplate, filler, low_value, themes, hook, allowed_media, queries, colors, people, foreign, reuse, reuse_days and science_sources. Use the default value type. List and map overrides replace the whole setting.

## Migration and recovery

Start with previews. For each apply command use a private, durable backup path outside the checkout. Exports are mode 0600 JSONL containing document path, version and complete data before the write. They can contain legacy URLs and text. No media bytes are copied. Preserve them securely. Review versions before restoring individual records and keep unsafe records inactive. Legacy image restore plans cannot reintroduce a publisher image.

```sh
python migrate_images.py --dry-run
python sanitize_legacy.py
python audit_legacy.py
python refresh_stock.py --dry-run
python backfill_compliance.py --dry-run --limit 5
```

migrate_images.py replaces unverified media including covers with distinct generated cards. sanitize_legacy.py clears stored raw text, non-ready status values, errors and unsafe takeaways. audit_legacy.py soft-holds obvious failures, removes failing cards from published arrays after export and hides empty days. refresh_stock.py upgrades generated slots on active articles and stories with filtered Pexels photos. All four accept --apply --backup PATH. Run refresh_stock after migration so approved photos replace cards where possible. The category media ledger is shared between jobs. Always rerun a dry run after conflicts.

With no model credential, backfill_compliance.py prints a conservative offline report and refuses apply. A model-enabled preview refetches evidence where necessary and uses generated cards so no media slots are reserved. The source must be available to verify overlap, even with stored facts. An apply rewrites published articles and retryable legacy holds, replaces images, writes quiz documents and soft-holds failures. Transient outages stop apply before the affected record. A budget cap can require multiple passes. A local preview cursor is separate from the apply cursor next to the backup. Reuse the same backup path when resuming.

```sh
python backfill_compliance.py --apply --limit 5 --backup /secure/news.jsonl
python backfill_compliance.py --resume --apply --limit 25 --backup /secure/news.jsonl
```

## Takedown and reporting

```sh
python -m acenews.takedown --id DOCUMENT_ID --reason "Editorial withdrawal"
python -m acenews.takedown --url https://example.org/report --reason "Correction"
python -m acenews.takedown --source "The Hindu" --reason "Rights request"
```

Use --backup PATH to choose the export location. By default the CLI writes a dated ignored JSONL in the current directory. The block and audit log commit first. URLs are matched without query strings or fragments. A source block includes matching section aliases. The command deactivates matching parents, clears media references and filters the story editions. Source and image bytes are not stored by the API. Clients may retain saved or offline copies. A source-wide operation may take longer than an ID withdrawal.

## HTTP service

Run the new news Flask service separately from the existing image service. No new hosting is required for the publisher jobs. An accessible HTTPS deployment is needed for in-app reporting.

```sh
gunicorn --workers 1 --threads 4 --bind 0.0.0.0:8000 main:app
```

GET /v1/config exposes features.ask_ace=false. GET /v1/sources lists names and base URLs. GET /v1/articles and GET /v1/articles/{id} expose only passing publications and recheck the blocklist. POST /v1/report takes an unauthenticated JSON body such as `{"article_id":"one","reason":"Please review this item"}`. Optional contact is private. Rate limiting is per remote address per worker. Configure a trusted proxy and appropriate contact retention before public rollout. Android currently reads Firestore directly and has its own missing-quiz UI, Ask Ace strings, on-device media fetches, saved copies and hero selection. The new HTTP feature flags need client adoption.

## Curated images

Use the image repository's curated/<category>/ directories. Add around 30 owned or appropriately licensed, people-free JPEGs per category with reviewed matching .json sidecars such as `{"author":"AceNews Studio","license":"Owned by AceNews","approved":true}`. Use 1200 × 675 or larger under the configured limits. Only add assets for which local credit pages are sufficient. Keep credit_text and credit_url visible and clickable for Pexels media. Unsplash is outside the active allowlist.

## Reader section repair

The full reader renders the brief and article body. Deep Dive also renders each DNA field before the same body. The new writer requests a separate body paragraph. It moves a distinct optional detail into an empty body where possible and holds a hero with no additional body material. A low-score HTTP-only brief can have empty body fields. Translation validation uses the same separation. The section_bonus setting defaults to 15 when the subject is corroborated by keywords and the source category.

Run python repair_sections.py for a Firestore read-only preview of old concatenated editions. Use python repair_sections.py --apply --backup /secure/sections.jsonl to apply after reviewing counts. This tool edits existing material locally without external text generation. It aligns English and Hindi fields by index, drops repeated openings and unsupported exam and revision advice, uses supplementary paragraphs once, limits distinct bullets, and only retains quizzes that validate against the remaining material. It never writes image fields. Because the current client can promote any active record, it holds non-hero candidates, direct quotations, language mismatches and thin stories. Legacy text stays unverified for overlap and headline originality. Only backfill_compliance.py with generation enabled can perform that comparison and publish a passed report.

No live migration should be treated as editorial sign-off. Review the bylines, Pexels credits, claims, headlines, both languages, quiz support, and the actual rendered article. The old Android Revise and reader screens have hardcoded fallback strings for missing study material.
