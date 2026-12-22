"""Constants for the relevance job. Starting guesses; tune them on the labelled set."""

# Columns every subject CSV must have. A file missing any of them fails loudly.
REQUIRED = [
    "question_id", "exam", "year", "subject", "topic", "question_en",
    "option_a_en", "option_b_en", "option_c_en", "option_d_en",
    "correct_option", "verification_status",
]
EXAM_MAP_COLUMNS = ["raw_exam", "canonical", "family", "is_pyq"]

# build_index fails if rows with exam names missing from exam_map.csv
# make up more than this share of the usable rows.
UNKNOWN_EXAM_MAX_SHARE = 0.05

# Category points (section 8). Categories come from the Qwen tagging step.
TYPE_POINTS = {
    "polity_law": 30, "government_scheme": 30, "report_index": 30,
    "environment": 30, "art_culture": 25, "economy": 25, "defence": 25,
    "award": 25, "appointment": 20, "science_tech": 20,
    "international": 20, "sports": 15, "other": 5,
    "local_crime_entertainment": 0,
}
CATEGORY_LABELS = {
    "polity_law": "Polity & Law", "government_scheme": "Government Scheme",
    "report_index": "Reports & Indices", "environment": "Environment",
    "art_culture": "Art & Culture", "economy": "Economy", "defence": "Defence",
    "award": "Awards", "appointment": "Appointments",
    "science_tech": "Science & Tech", "international": "International",
    "sports": "Sports", "other": "Other",
    "local_crime_entertainment": "Local / Crime / Entertainment",
}

# Score (section 8).
EVIDENCE_MAX = 60
EVIDENCE_SCALE = 22
HEAT_MAX = 15
HEAT_PER_PYQ = 1.5
HIGH_MIN = 60      # and at least one direct PYQ match
MEDIUM_MIN = 30
