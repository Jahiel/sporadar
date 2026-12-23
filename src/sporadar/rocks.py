"""Rock classes: sorts the free-text descriptions of the BRGM geological map into 15 families."""

import re
import unicodedata

NAMES = {
    0: "roche non décrite",
    1: "calcaire ou craie",
    2: "dolomie",
    3: "marne ou argile",
    4: "grès, sable ou quartzite",
    5: "dépôts de pente",
    6: "alluvions récentes",
    7: "terrasses anciennes de galets",
    8: "molasse, flysch ou conglomérat",
    9: "eau, marais ou remblai",
    10: "sable de dune ou de plage",
    11: "granite ou gneiss",
    12: "schiste ou ardoise",
    13: "roche volcanique",
    14: "limon ou argile décalcifiée",
    15: "moraine",
}

# The first rock named in a description is the dominant one, so the leftmost match wins.
# At the same position, the order of this list decides.
_WORDS = [
    (
        9,
        r"hydro\w*|\blacs?\b|etangs?\b|cours d.eau|marais|marecag|tourb|\bvas(?:e|es|eu\w+)\b"
        r"|remblai|anthropi|slikke|schorre|polder|sous-marin|gravieres|glaciers? et neve|nevee?s?\b"
        r"|terril|halde|estuarien|fluvio-marin",
    ),
    (
        10,
        r"\bdun(?:e|es|aire|aires)\b|sables? (?:dunaire|eolien|littora|des espaces interdun)"
        r"|cordons? (?:littora|dunaire)|plages?\b|estran|greve,",
    ),
    (
        14,
        r"limons? (?:des? )?(?:plateau|eolien|loess|a silex|d.alteration)|loess|lehm"
        r"|argiles? (?:rouges? )?(?:a|et) (?:silex|meuliere|chaille)|meuliere|alterite"
        r"|alloterite|residuel|decalcifi|terra rossa|terre des causses|biefs? a silex|bauxit"
        r"|siderolit",
    ),
    (15, r"morain|glaciaire|glacio|fluvio-?glaciaire|\btill\b"),
    (
        7,
        r"alluvions?[^.;:(]{0,45}(?:ancien|perchee|(?:basse|moyenne|haute)s? (?:et \w+ )?terrasse)"
        r"|(?:basse|moyenne|haute)s? terrasse|terrasses?\b|cailloutis|villafranch|nappes? alluv"
        r"|(?:riss|gunz|mindel) : alluv|alluvions a galets",
    ),
    (6, r"alluvi|limons?\b|holocene : limon"),
    (
        5,
        r"colluvi|eboul|versants?\b|pentes?\b|solifl|gelifr|grezes?\b|groies?\b|groizes?\b"
        r"|grouine|graveluche|\bheads?\b|\bcones?\b|glacis\b|glissement|chaos",
    ),
    (
        4,
        r"(?:conglomer|poudingue|breche)(?=.*(?:buntsandstein|quartz|siliceu|permien|houiller"
        r"|carbonif|stephan|devon|cambri|ordov|arkos))",
    ),
    (8, r"molass|flysch|conglomer|poudingue|breche|macigno|falun|calcaren"),
    (
        3,
        r"calcschiste|schistes?[- ]carton|terres? noire|marn|argil|gyps|evaporit|glaise|keuper"
        r"|lettenkohle",
    ),
    (2, r"dolomi|cargneul|cornieule"),
    (
        1,
        r"calcair|craie|crayeu|marbre|oolit|lumachell|travertin|tufs? calcaire|urgon|muschelkalk"
        r"|recif|carbonate|jurassique indif",
    ),
    (
        13,
        r"basalt|volcan|trachy|andesit|phonolit|scorie|pouzzolan|\blaves?\b|coulees?\b|pyroclast"
        r"|ankaramit|basanit|dolerit|diabase|gabbro|ignimbrit|cinerit|lahar|hawai|mugearit|spilit"
        r"|serpentin|peridotit|ophi(?:olit|te)|amphibolit|eclogit|\btufs?\b|tephr|rhyodacit|dacit",
    ),
    (
        11,
        r"granit|gneiss|migmatit|anatexi|diatexi|metatexi|diorit|monzonit|syenit|rhyolit|aplit"
        r"|pegmatit|lamprophyr|kersantit|porphyr|leptynit|granulit|granophyr|tonalit|filon|arenes?\b"
        r"|pyromerid|leucocrat|mylonit|cristalloph|corneenne|vaugnerit|microgrenu",
    ),
    (
        12,
        r"schist|phyllad|ardois|pelit|siltit|grauwack|wacke|ampelit|argilit|brioveri|sericit"
        r"|houiller",
    ),
    (
        4,
        r"\bgres\b|greseu|sables?\b|sableu|sablon|quartz|arkos|gaize|radiolarit|silic|jaspe"
        r"|buntsandstein|phtanit|ocres?\b|gravier|galets?\b",
    ),
]
_PATTERN = re.compile("|".join(f"(?P<g{i}>{words})" for i, (_, words) in enumerate(_WORDS)))


def classify(description: str | None) -> int:
    """Class of the first rock named in the description, 0 when none is recognised."""
    text = unicodedata.normalize("NFD", (description or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    match = _PATTERN.search(text)
    return _WORDS[int(match.lastgroup[1:])][0] if match else 0
