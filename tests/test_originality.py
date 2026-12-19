"""Synthetic source, titles, figures and bilingual outputs. No live calls."""
import json
from unittest.mock import Mock
from acenews import editor as E,pipeline as P,media as M
from education import Generator

TITLE="District launches river pilot after local budget vote"
LEDE="Officials approved six sampling stations for remote villages after lengthy public consultations."
SOURCE=LEDE+' A laboratory note said “Of the 84 readings we recorded, 79 were usable during March.” High readings will trigger a local alert instead of a monthly report.'
FACTS={"who":["district laboratory"],"what":["six river stations","automatic warning after unsafe readings","monthly reports replaced"],"where":["remote villages"],"when":["March"],"numbers":["84 readings","79 usable samples"],"named_entities":[]}
ROW={"id":"test","title":TITLE,"link":"https://example.org/river","source":"Test","category":"Economy"}

def test_changed_three_words_still_too_close():
    attempt="Officials authorised six sampling sites for remote villages following lengthy public consultations."
    # Every four-word group differs. Exact n-grams alone would miss this.
    guard=E.Guard(TITLE,SOURCE)
    assert not set(E.runs(E.norm(attempt).split(),4)) & guard.four
    assert not guard.ok(attempt)
    assert not E.headline(TITLE,guard,90)
    assert not E.headline("Local budget vote launches district river pilot",guard,90)

def test_trimmed_quote_and_fact_reuse():
    guard=E.Guard(TITLE,SOURCE)
    assert not guard.ok("84 readings we recorded, 79 were usable")
    assert guard.ok("The usable sample count was 79.")
    d=dict(brief="The laboratory accepted 79 samples from 84 readings in March.",
        what_happened="Of 84 readings, 79 were accepted.",
        key_facts=["Usable records totalled 79.","The district laboratory made 84 measurements."],
        background="March data yielded 79 usable samples out of 84 readings.",
        quick_revision=[dict(question="How many readings were usable?",answer="79")])
    out=P.sections(d,FACTS,True)
    assert not any(out[k] for k in ("what_happened","background","key_facts","quick_revision","revision_points"))

def test_real_adapter_fact_boundary_and_retry():
    calls=[]
    draft=dict(title="Six river stations to monitor remote villages",story_title="Village water checks get six stations",
        brief="Six stations will track river conditions for remote villages.",
        content="Unsafe readings now trigger an immediate warning instead of waiting for monthly reports.",
        what_happened="",background="",why_it_matters="",key_facts=[],
        exam_relevance="",quick_revision=[],key_takeaway="")
    hi=dict(title="दूरदराज के गाँवों की नदियों पर छह निगरानी केंद्र",brief="छह केंद्र दूरदराज के गाँवों की नदियों की निगरानी करेंगे।",
        content="खतरनाक स्तर मिलते ही चेतावनी जारी होगी। अब मासिक रिपोर्ट का इंतजार नहीं करना पड़ेगा।",
        what_happened="",background="",why_it_matters="",key_facts=[],exam_relevance="",revision_points=[])
    replies=iter([FACTS,{**draft,"title":TITLE},draft,hi,{"valid":True,"back_translation":[draft["brief"],draft["content"]]},
                  {"status":"insufficient_source","questions":[]}])
    def transport(payload):
        prompt=payload["contents"][0]["parts"][0]["text"]
        calls.append(prompt)
        return {"candidates":[{"content":{"parts":[{"text":json.dumps(next(replies))}]}}]},"fixture"
    article,internal=P.process(ROW,SOURCE,Generator(transport),resolve=lambda a:M.legacy(M.generated("general","test")))
    assert article["status"]=="published" and article["quality_report"]["passed"]
    assert SOURCE.split(".")[0] in calls[0] and all(LEDE not in p and TITLE not in p for p in calls[1:])
    assert all(json.loads(p.splitlines()[-1])==FACTS for p in calls[1:3])
    assert "Rephrase completely" in calls[2] and draft["brief"] in calls[3]
    assert article["quiz"] is None and article["content"]!=article["brief"]
    assert TITLE not in str(article) and SOURCE not in str(internal)
    assert internal["source_title"]==TITLE

def test_copying_model_cannot_publish():
    gen=Mock()
    gen.ask.side_effect=[FACTS]+[dict(title=TITLE,story_title=TITLE,brief=LEDE,content=LEDE)]*3
    result,_=P.process(ROW,SOURCE,gen)
    assert gen.ask.call_count==4 and not gen.translate.called
    assert result["status"]=="held" and not result["is_active"]
