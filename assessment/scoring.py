from . import rules_config as rules

BANDS = {"LOW": (0, 34), "MEDIUM": (35, 65), "HIGH": (66, 100)}
BEHAVIORAL_RANGES = {
    "LOW": (6, rules.BEHAVIORAL_LOW_MAX),
    "MEDIUM": (rules.BEHAVIORAL_LOW_MAX + 1, rules.BEHAVIORAL_MEDIUM_MAX),
    "HIGH": (rules.BEHAVIORAL_MEDIUM_MAX + 1, 29),
}
ORDER = {"LOW": 1, "MEDIUM": 2, "HIGH": 3}
CAPS = {"LOW": 34, "MEDIUM": 64, "HIGH": 100}

def base_score(b):
    if b <= 13:
        return (b - 6) * 34 / 7
    if b <= 22:
        return 36 + (b - 14) * 28 / 8
    return 66 + (b - 23) * 34 / 6

def level_from_behavioral_score(score):
    if score <= rules.BEHAVIORAL_LOW_MAX:
        return "LOW"
    if score <= rules.BEHAVIORAL_MEDIUM_MAX:
        return "MEDIUM"
    return "HIGH"

def compute_risk_score(final_level, behavioral_score):
    return min(round(base_score(behavioral_score)), CAPS[final_level])


def profile_for_score(score):
    for level, (lo, hi) in BANDS.items():
        if lo <= score <= hi:
            return level
    raise ValueError(score)


def risk_title(score):
    return {"LOW": "محافظه‌کار", "MEDIUM": "متعادل", "HIGH": "تهاجمی"}[profile_for_score(score)]