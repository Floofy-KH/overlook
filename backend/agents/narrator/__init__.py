"""Narrator agent — turns resolved events into period-accurate 1970s prose.

The Narrator receives a NarratorProjection (events already filtered to what
the target character witnessed) and returns a NarrationDraft proposal.
Narration is presentation only and never mutates game state.
"""

from .narrator import NarrationDraft, Narrator, NarratorConfig

__all__ = ["Narrator", "NarrationDraft", "NarratorConfig"]
