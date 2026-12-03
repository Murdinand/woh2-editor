"""Common names (New Laurentia: the game's own names, from the official map legend;
Map02/Hub: standard names until checked) for the species keys (scientific, as ``Population.species_name`` returns)."""
from __future__ import annotations

import re

COMMON_NAMES: dict[str, str] = {
    # New Laurentia (Map01) and Hub
    "AlcesAlcesAndersoni": "Western Moose",
    "AnasPlatyrhynchos": "Mallard",
    "AntilocapraAmericana": "Rocky Mountain Pronghorn",
    "BisonBisonAthabascae": "Wood Bison",
    "CanisLupusOccidentalis": "Northwestern Wolf",
    "CervusCanadensisNelsoni": "Rocky Mountain Elk",
    "GuloGuloLuscus": "American Wolverine",
    "LagopusLeucura": "White-Tailed Ptarmigan",
    "LepusAmericanusAmericanus": "Snowshoe Hare",
    "MeleagrisGallopavoSilvestris": "Eastern Wild Turkey",
    "OdocoileusHemionusHemionus": "Rocky Mountain Mule Deer",
    "OdocoileusVirginianusBorealis": "White-Tailed Deer",
    "OvisDalliDalli": "Dall Sheep",
    "SusScrofaScrofa": "Central European Boar",
    "UrsusArctosHorribilis": "Grizzly Bear",
    # Map02 (African savanna)
    "AepycerosMelampusMelampus": "Impala",
    "AnasUndulataUndulata": "Yellow-billed Duck",
    "ConnochaetesTaurinusTaurinus": "Blue Wildebeest",
    "CrocodylusNiloticus": "Nile Crocodile",
    "CrocutaCrocuta": "Spotted Hyena",
    "DamaliscusPygargusPhillipsi": "Blesbok",
    "EquusZebraZebra": "Cape Mountain Zebra",
    "HippopotamusAmphibiusAmphibius": "Hippopotamus",
    "MellivoraCapensisCapensis": "Honey Badger",
    "PantheraLeoMelanochaita": "Southeast African Lion",
    "PhacochoerusAfricanusSundevallii": "Southern Warthog",
    "StruthioCamelusAustralis": "Southern African Ostrich",
    "SyncerusCafferCaffer": "Cape Buffalo",
    "TragelaphusStrepsicerosStrepsiceros": "Greater Kudu",
}


def common_name(key: str) -> str:
    """Common name, or the key split into words ('FooBarBaz' -> 'Foo Bar Baz')."""
    return COMMON_NAMES.get(key) or " ".join(re.findall(r"[A-Z][a-z0-9]*|[a-z0-9]+", key)) or key
