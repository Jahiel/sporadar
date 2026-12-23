"""Tree classes: groups the national forest map (BD Forêt V2) into the types that matter here."""

NAMES = {
    0: "",
    1: "pins d'Alep ou pins pignons",
    2: "pins sylvestres",
    3: "pins noirs ou pins laricio",
    4: "pins maritimes",
    5: "pins de montagne",
    6: "sapins ou épicéas",
    7: "douglas",
    8: "mélèzes",
    9: "conifères variés",
    10: "feuillus et conifères mêlés",
    11: "chênes verts ou chênes-lièges",
    12: "chênes à feuilles caduques",
    13: "hêtres",
    14: "châtaigniers",
    15: "robiniers",
    16: "feuillus variés",
    17: "peupliers",
    18: "lande ou broussailles",
    19: "pelouse naturelle",
    20: "coupe ou jeune plantation",
}
PURE_CONIFERS, ANY_CONIFER = range(1, 9), 9
MIXED = 10
PURE_BROADLEAF, ANY_BROADLEAF = range(11, 16), 16
POPLAR, HEATH, GRASS, CLEARED = 17, 18, 19, 20

_BY_SPECIES = {
    "Pin sylvestre": 2,
    "Pin laricio, pin noir": 3,
    "Pin maritime": 4,
    "Pin à crochets, pin cembro": 5,
    "Sapin, épicéa": 6,
    "Douglas": 7,
    "Mélèze": 8,
    "Mixte": MIXED,
    "Chênes sempervirents": 11,
    "Chênes décidus": 12,
    "Hêtre": 13,
    "Châtaignier": 14,
    "Robinier": 15,
    "Peuplier": POPLAR,
}


def classify(properties: dict) -> int:
    """Tree class of one polygon, from its `tfv` (type of stand) and `essence` (species)."""
    stand, species = properties["tfv"].lower(), properties["essence"]
    if stand.startswith("lande"):
        return HEATH
    if stand.startswith("formation herb"):
        return GRASS
    if "sans couvert" in stand:
        return CLEARED
    if species in _BY_SPECIES:
        return _BY_SPECIES[species]
    if "Alep" in species or species == "Pin autre":
        return 1
    return ANY_CONIFER if "onifère" in species or "Pin" in species else ANY_BROADLEAF
