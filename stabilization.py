"""Shared stabilization gate: holding the low is mandatory."""
def passed(score, missing):
    if missing is None:
        return False
    return score >= 2 and '止跌' not in missing and not all(x in missing for x in ('缩量', '承接'))
