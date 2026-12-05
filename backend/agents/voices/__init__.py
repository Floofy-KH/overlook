"""NPC Voices agents — one instance per NPC with knowledge slices + belief modes.

Voices answer only from their NPC's knowledge slice and belief mode. They
receive NPC projections (sanitized views) and return DialogueLine proposals.
They never mutate game state.
"""

from .voices import DialogueLine, NPCVoiceProposal, NPCVoices, NPCVoicesConfig

__all__ = ["NPCVoices", "NPCVoiceProposal", "DialogueLine", "NPCVoicesConfig"]
