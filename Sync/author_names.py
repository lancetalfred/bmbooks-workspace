"""
Turn Bookscan author names into display names.

Bookscan stores authors in capitals, SURNAME first, then all given names, with
"/" between co-authors:  "LEWIS C S", "FITZGERALD F SCOTT", "DE BOTTON ALAIN",
"BRONTE ANNE / CHARLOTTE / EMILY". The old rule moved only the LAST word to the
front, which garbled every name with more than one given name or initial
("TOLKIEN J R R" -> "R Tolkien J R"). Found 4 Dec 2026; ~3,000 of 19,680 names.

format_author() is pure and has no dependencies, so it's tested directly
(Sync/test_author_names.py) and reused by bookscan_sync.py.
"""

import re

# Leading surname particles: "DE BOTTON ALAIN" -> Alain de Botton style surnames.
PARTICLES = {"AUF", "DE", "DEL", "DELLA", "DER", "DEN", "DI", "DA", "DOS", "DU", "LA", "LE",
             "VAN", "VON", "TEN", "TER", "ST", "ST.", "EL", "AL", "BIN", "MAC"}

# Not a person's name: shown as stored (title case), never reordered.
CORPORATE_WORDS = {"PLANET", "EDITORS", "EDITOR", "WEEKLY", "PUBLISHING", "PUBLISHERS",
                   "PRESS", "BOOKS", "STUDIO", "MAGAZINE", "COMPANY", "LTD", "LIMITED",
                   "KITCHEN", "MUSEUM", "SOCIETY", "SOC", "COUNCIL", "TRUST", "INSTITUTE",
                   "UNIVERSITY", "ASSOCIATION", "DEPARTMENT", "TEAM", "STAFF", "COLLECTIVE",
                   "GROUP", "FOUNDATION", "LIBRARY", "GUIDES", "TRAVEL", "INC", "&", "AND",
                   "OF", "THE", "V&A", "ANONYMOUS", "VARIOUS", "HUB", "WRITERS", "OBSERVATORY",
                   "IN", "GALLERY", "CLUB", "SCHOOL", "COLLEGE", "CENTRE", "CENTER", "NETWORK",
                   "MINISTRY", "AUTHORS", "POETS", "ARTISTS", "WOMEN'S", "CHILDREN'S", "GUILD",
                   "WORKBOOK", "WORKBOOKS", "ARTS", "POETRY", "PUZZLES", "GAMES", "GUIDE", "ZONE", "GARDENS"}
# Whole names that are brands/series rather than people (checked after removing punctuation).
CORPORATE_NAMES = {"DK", "USBORNE", "PAPERBLANKS", "BLUEY", "LEGO", "DISNEY", "MARVEL",
                   "LONELY PLANET", "STUDIO FLAME TREE", "TRAVEL DK", "PEPPA PIG",
                   "NATIONAL GEOGRAPHIC", "NATIONAL GEOGRAPHIC KIDS", "SCHOLASTIC", "POKEMON"}

# Known names the rules can't get right (double surnames without a particle, etc.).
OVERRIDES = {
    "GARCIA MARQUEZ GABRIEL": "Gabriel García Márquez",
    "J KURTZ ADAM": "Adam J. Kurtz",
    "JOVI JON BON": "Jon Bon Jovi",
    "TZU SUN": "Sun Tzu",
    "FINEL HONIGMAN ANA": "Ana Finel Honigman",
    "CHICHESTER CLARK EMMA": "Emma Chichester Clark",
    "SANCHEZ VEGARA MARIA ISABEL": "Maria Isabel Sánchez Vegara",
    "MCCALL SMITH ALEXANDER": "Alexander McCall Smith",
    "TYSON NEIL DEGRASSE": "Neil deGrasse Tyson",
    "JAH JAH JAHRI": "Jahri Jah Jah",
    "ALEX CLARK ART": "Alex Clark Art",
    "JENKINS REID TAYLOR": "Taylor Jenkins Reid",
    "TUHIWAI SMITH LINDA": "Linda Tuhiwai Smith",
    "ROSIE MADE A THING": "Rosie Made a Thing",
    "MCMORLAND HUNTER JANE": "Jane McMorland Hunter",
    "KIDS P I": "PI Kids",
    "EASTON ELLIS BRET": "Bret Easton Ellis",
    "CONAN DOYLE ARTHUR": "Arthur Conan Doyle",
    "AUTHORS VARIOUS": "Various Authors",
    "SMALL RYLAND PETERS &": "Ryland Peters & Small",
    "SCOTT FITZGERALD F": "F. Scott Fitzgerald",
    "SAINT-EXUPERY ANTOINE DE": "Antoine de Saint-Exupéry",
    "Z WIND UPS": "Z Wind Ups",  # toy brand, not a person
}

# Kept in capitals inside organisation names.
_ACRONYMS = {"DK", "V&A", "NZ", "UK", "USA", "BBC", "RSPB", "NASA", "UN", "WWF", "ABC", "NZME", "RNZ"}

# Small words kept lower case inside organisation names ("Museum of Natural History").
_SMALL = {"OF", "THE", "AND", "IN", "FOR", "ON", "AT", "TO"}

_EDITOR_SUFFIX = re.compile(r"\s+(?:-\s*)?\(?(EDS?|EDITORS?|ED\.)\)?\.?$")
_ET_AL = re.compile(r"\s*-?\s*ET\.?\s+AL\.?$")


def _word(token):
    """Title-case one word, keeping Mc/Mac, O', hyphens and apostrophes right."""
    def one(part):
        if not part:
            return part
        low = part.lower()
        if low.startswith("mc") and len(part) > 2:
            return "Mc" + part[2:].capitalize()
        if low.startswith("o'") and len(part) > 2:
            return "O'" + part[2:].capitalize()
        if "'" in part:                       # women's, d'arcy -> Women's, D'Arcy
            head, tail = part.split("'", 1)
            return head.capitalize() + "'" + (tail.lower() if len(tail) <= 1 else tail.capitalize())
        return part.capitalize()
    return "-".join(one(p) for p in token.split("-"))


def _given(tokens):
    """Given names/initials: 'C S' -> 'C.S.', 'F SCOTT' -> 'F. Scott'."""
    out, initials = [], []
    for t in tokens:
        bare = t.rstrip(".")
        if len(bare) == 1 and bare.isalpha():
            initials.append(bare.upper() + ".")
        else:
            if initials:
                out.append("".join(initials))
                initials = []
            out.append(_word(t))
    if initials:
        out.append("".join(initials))
    return " ".join(out)


def _person(raw, inherit_surname=None):
    """One person: 'SURNAME GIVEN...' -> 'Given Surname'."""
    tokens = raw.split()
    if not tokens:
        return ""
    if len(tokens) == 1:
        # A lone given name after "/" shares the previous author's surname (BRONTE ANNE / CHARLOTTE).
        return f"{_word(tokens[0])} {inherit_surname}" if inherit_surname else _word(tokens[0])
    # Surname: leading particles + the next word. "VAN DER KOLK BESSEL" -> Van Der Kolk.
    i = 0
    while i < len(tokens) - 1 and tokens[i] in PARTICLES:
        i += 1
    surname_tokens, given_tokens = tokens[: i + 1], tokens[i + 1:]
    # A particle stored at the end belongs to the surname: "BRETON GABRIELLA LE" -> Gabriella Le Breton.
    if len(given_tokens) > 1 and given_tokens[-1] in PARTICLES:
        surname_tokens = [given_tokens[-1]] + surname_tokens
        given_tokens = given_tokens[:-1]
    surname = " ".join(_word(t) for t in surname_tokens)
    return f"{_given(given_tokens)} {surname}".strip() if given_tokens else surname


def _join(names):
    names = [n for n in names if n]
    if len(names) <= 1:
        return names[0] if names else ""
    return ", ".join(names[:-1]) + " & " + names[-1]


def format_author(raw):
    """Bookscan author -> display name. Blank stays blank."""
    raw = re.sub(r"\s+", " ", (raw or "").strip()).upper()
    if not raw:
        return ""
    if raw in OVERRIDES:
        return OVERRIDES[raw]

    suffix = ""
    if _ET_AL.search(raw):
        raw, suffix = _ET_AL.sub("", raw).strip(" -"), " et al."
    m = _EDITOR_SUFFIX.search(raw)
    if m and len(raw.split()) > 2:
        raw = raw[: m.start()].strip()
        suffix = " (ed.)" + suffix

    if "," in raw and "/" not in raw:                        # "WELLS, MARTHA"
        last, first = [p.strip() for p in raw.split(",", 1)]
        return f"{_given(first.split())} {' '.join(_word(t) for t in last.split())}".strip() + suffix

    plain = re.sub(r"[^A-Z0-9& ]", "", raw)
    if plain in CORPORATE_NAMES or any(t in CORPORATE_WORDS for t in raw.replace("/", " ").split()):
        words = raw.split()
        return " ".join(w if w in _ACRONYMS else w.lower() if (i and w in _SMALL) else _word(w)
                        for i, w in enumerate(words)) + suffix

    people, surname = [], None
    for part in (p.strip() for p in raw.split("/")):
        if not part:
            continue
        name = _person(part, inherit_surname=surname)
        if len(part.split()) > 1:
            surname = name.split()[-1] if name else None
        people.append(name)
    return _join(people) + suffix
