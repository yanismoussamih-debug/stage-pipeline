"""Adapters de collecte. Welcome to the Jungle est exclu des sources automatiques (bloque l'UA honnête) : Colombus et
Bartle passent par Consultor et, en phase 7, par les alertes email."""

from . import ashby, capgemini, consultor, generic, greenhouse, lever, recruitee, smartrecruiters, teamtailor, workday, yello

BOARD_ADAPTERS = {
    "greenhouse": greenhouse.collect,
    "lever": lever.collect,
    "smartrecruiters": smartrecruiters.collect,
    "workday": workday.collect,
    "teamtailor": teamtailor.collect,
    "recruitee": recruitee.collect,
    "ashby": ashby.collect,
}
EXCLUDED_ATS = {
    "wttj": "Welcome to the Jungle exclu des sources automatiques (anti-robot) : Consultor + alertes email (phase 7)",
    "none": "pas d'outil de recrutement (candidature spontanée)",
    "consultor": "offres collectées via la source Consultor",
}
