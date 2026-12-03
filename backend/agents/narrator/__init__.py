"""Narrator agent — turns resolved events into period-accurate 1970s prose.

The Narrator receives a NarratorProjection (events already filtered to what
the target character witnessed) and returns a NarrationDraft proposal. Output
is scanned by an entity-scan guard that rejects entity names not present in
state. Never mutates game state.
"""

from .narrator import Narrator, NarrationDraft, EntityScanResult, NarratorConfig

__all__ = ["Narrator", "NarrationDraft", "EntityScanResult", "NarratorConfig"]
