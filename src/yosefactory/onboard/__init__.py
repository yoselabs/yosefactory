"""How a repository joins the factory: look at it, measure whether its checks can be trusted, propose settings, give a verdict."""

from __future__ import annotations

from yosefactory.onboard.detect import detect
from yosefactory.onboard.model import Detection, Finding, Measurement, Options, Verdict
from yosefactory.onboard.report import HEADLINES
from yosefactory.onboard.run import CheckResult, Onboarding, check, onboard
from yosefactory.onboard.verbs import ALIASES, OnboardVerbs

__all__ = [
    "ALIASES",
    "OnboardVerbs",
    "HEADLINES",
    "CheckResult",
    "Detection",
    "Finding",
    "Measurement",
    "Onboarding",
    "Options",
    "Verdict",
    "check",
    "detect",
    "onboard",
]
