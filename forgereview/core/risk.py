"""Severity-based review score used in reports and the dashboard."""

from collections.abc import Mapping


def risk_assessment(counts: Mapping) -> tuple[int, str]:
    """Return a fixed severity score independent of finding count."""
    for name, score in (("CRITICAL", 90), ("HIGH", 70), ("MEDIUM", 45), ("LOW", 20), ("INFO", 5)):
        if any(str(severity).upper() == name and count > 0 for severity, count in counts.items()):
            return score, name.title()
    return 0, "None detected"
