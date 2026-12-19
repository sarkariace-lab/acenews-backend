"""Manual offline inference check, no Firestore credentials or API calls."""

from .acebrain import AceBrain
from .editor import Guard
from education import validate_pair


def main():
    report = (
        "The district laboratory approved a water sampling scheme for 12 villages in April. "
        "Technicians will examine wells each week and alert councils when tests show contamination. "
        "The pilot replaces monthly reporting. Officials plan a July review before expanding the service."
    )
    brain = AceBrain(None)
    print("Starting offline fact extraction")
    facts = brain.extract(report, Guard("Village water tests change", report))
    print("Verified notes", len(facts["what"]))
    draft = brain.draft(facts, 0)
    print("Draft complete")
    text = "The RBI kept the repo rate at 6.5% in April."
    hi = brain.translator.translate(text)
    validate_pair(text, hi, "smoke")
    print(
        "AceBrain and IndicTrans2 inference OK",
        len(facts["what"]),
        len(draft["content"]),
        hi,
    )


if __name__ == "__main__":
    main()
