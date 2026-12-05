"""Tests for author_names.format_author. Usage: python3 Sync/test_author_names.py"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from author_names import format_author  # noqa: E402

CASES = {
    "Z WIND UPS": "Z Wind Ups",
    # simple and unchanged
    "DONALDSON JULIA": "Julia Donaldson",
    "": "",
    "ANONYMOUS": "Anonymous",
    # initials and middle names (the 4 Dec bug)
    "TOLKIEN J R R": "J.R.R. Tolkien",
    "LEWIS C S": "C.S. Lewis",
    "FITZGERALD F SCOTT": "F. Scott Fitzgerald",
    "GEORGE JEAN CRAIGHEAD": "Jean Craighead George",
    "SORKIN ANDREW ROSS": "Andrew Ross Sorkin",
    "WILLIAMS SONNY BILL": "Sonny Bill Williams",
    "LIN ROSALIE M.": "Rosalie M. Lin",
    # capitalisation
    "MCEWAN IAN": "Ian McEwan",
    "CAVE NICK / O'HAGAN SEAN": "Nick Cave & Sean O'Hagan",
    # particles
    "DE BOTTON ALAIN": "Alain De Botton",
    "VAN DER KOLK BESSEL": "Bessel Van Der Kolk",
    "LE GUIN URSULA": "Ursula Le Guin",
    "BRETON GABRIELLA LE": "Gabriella Le Breton",
    "AUF DER MAUR MELISSA": "Melissa Auf Der Maur",
    # co-authors
    "MORWOOD JAMES/TAYLOR JOHN": "James Morwood & John Taylor",
    "BRONTE ANNE / CHARLOTTE / EMILY": "Anne Bronte, Charlotte Bronte & Emily Bronte",
    # suffixes
    "KAMPFNER JOHN ED": "John Kampfner (ed.)",
    "HAMMONDS LUCY - ET AL": "Lucy Hammonds et al.",
    # organisations and brands keep their order
    "LONELY PLANET": "Lonely Planet",
    "DK": "DK",
    "TRAVEL DK": "Travel DK",
    "AUSTRALIAN WOMEN'S WEEKLY": "Australian Women's Weekly",
    "AMERICAN MUSEUM OF NATURAL HISTORY": "American Museum of Natural History",
    "MANAWATU WRITERS HUB": "Manawatu Writers Hub",
    "EDITORS OF ROCK POINT": "Editors of Rock Point",
    # comma form and overrides
    "WELLS, MARTHA": "Martha Wells",
    "GARCIA MARQUEZ GABRIEL": "Gabriel García Márquez",
    "FINEL HONIGMAN ANA": "Ana Finel Honigman",
    "SANCHEZ VEGARA MARIA ISABEL": "Maria Isabel Sánchez Vegara",
    "MCCALL SMITH ALEXANDER": "Alexander McCall Smith",
    "UNEMPLOYED PHILOSOPHERS GUILD": "Unemployed Philosophers Guild",
    "POETRY NEW ZEALAND": "Poetry New Zealand",
    "START RIGHT WORKBOOK": "Start Right Workbook",
    "ROYAL BOTANIC GARDENS KEW": "Royal Botanic Gardens Kew",
    "JENKINS REID TAYLOR": "Taylor Jenkins Reid",
    "CONAN DOYLE ARTHUR": "Arthur Conan Doyle",
}


def test_cases():
    bad = {raw: (format_author(raw), want) for raw, want in CASES.items() if format_author(raw) != want}
    assert not bad, bad


def test_lower_case_input_and_spacing():
    assert format_author("  tolkien   j r r ") == "J.R.R. Tolkien"


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"PASS  {t.__name__}")
    print(f"{len(tests)} tests passed")
