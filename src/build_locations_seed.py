"""Build dbt_project/seeds/ph_locations.csv from PSA 2024 Census + GeoNames PH.zip.

Combines two verifiable official/open reference datasets:
1. PSA 2024 Census of Population (data/reference/1A6DPAG0.xlsx):
   Rolls up all 118 PSA All-Ages rows (18 regions, 82 provinces, 17 NCR LGUs,
   17 provincial HUCs, City of Isabela, and BARMM Special Geographic Area) into
   83 provincial units with 100.0% reconciliation to the 112,325,293 national total.
2. GeoNames Philippines Gazetteer (data/reference/PH.zip, CC-BY 4.0):
   Extracts WGS84 latitude/longitude for each provincial capital/hub by explicit
   geoname_id (zero hardcoded coordinates), keeping geoname_id for data lineage.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Set, Tuple

import openpyxl

from src.config import (
    GEONAMES_PH_ZIP,
    PH_BOUNDING_BOX,
    PH_LOCATIONS_SEED_CSV,
    PSA_POPULATION_XLSX,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

POPULATION_YEAR = 2024


@dataclass(frozen=True)
class ProvinceMeta:
    location_id: str
    city: str
    province: str
    region: str
    geoname_id: int  # Official GeoNames ID looked up in data/reference/PH.zip


# Explicit catalog of all 83 provincial units (82 provinces + Metro Manila NCR).
# Coordinates are NOT hardcoded here; they are extracted from data/reference/PH.zip
# using each provincial capital/hub's official GeoNames ID (https://www.geonames.org/<id>).
PROVINCE_CATALOG: Dict[str, ProvinceMeta] = {
    # National Capital Region
    "Metro Manila": ProvinceMeta("NCR_METRO_MANILA", "Manila", "Metro Manila", "National Capital Region (NCR)", 1701668),
    # CAR
    "Abra": ProvinceMeta("CAR_ABRA", "Bangued", "Abra", "Cordillera Administrative Region (CAR)", 1727214),
    "Apayao": ProvinceMeta("CAR_APAYAO", "Kabugao", "Apayao", "Cordillera Administrative Region (CAR)", 1709886),
    "Benguet": ProvinceMeta("CAR_BENGUET", "Baguio", "Benguet", "Cordillera Administrative Region (CAR)", 1728930),
    "Ifugao": ProvinceMeta("CAR_IFUGAO", "Lagawe", "Ifugao", "Cordillera Administrative Region (CAR)", 1708130),
    "Kalinga": ProvinceMeta("CAR_KALINGA", "Tabuk", "Kalinga", "Cordillera Administrative Region (CAR)", 8031389),
    "Mountain Province": ProvinceMeta("CAR_MOUNTAIN_PROVINCE", "Bontoc", "Mountain Province", "Cordillera Administrative Region (CAR)", 1723983),
    # Region I
    "Ilocos Norte": ProvinceMeta("R01_ILOCOS_NORTE", "Laoag", "Ilocos Norte", "Region I (Ilocos Region)", 1707404),
    "Ilocos Sur": ProvinceMeta("R01_ILOCOS_SUR", "Vigan", "Ilocos Sur", "Region I (Ilocos Region)", 1679980),
    "La Union": ProvinceMeta("R01_LA_UNION", "San Fernando", "La Union", "Region I (Ilocos Region)", 1690033),
    "Pangasinan": ProvinceMeta("R01_PANGASINAN", "Lingayen", "Pangasinan", "Region I (Ilocos Region)", 1706188),
    # Region II
    "Batanes": ProvinceMeta("R02_BATANES", "Basco", "Batanes", "Region II (Cagayan Valley)", 1726449),
    "Cagayan": ProvinceMeta("R02_CAGAYAN", "Tuguegarao", "Cagayan", "Region II (Cagayan Valley)", 1680932),
    "Isabela": ProvinceMeta("R02_ISABELA", "Ilagan", "Isabela", "Region II (Cagayan Valley)", 1711146),
    "Nueva Vizcaya": ProvinceMeta("R02_NUEVA_VIZCAYA", "Bayombong", "Nueva Vizcaya", "Region II (Cagayan Valley)", 1725729),
    "Quirino": ProvinceMeta("R02_QUIRINO", "Cabarroguis", "Quirino", "Region II (Cagayan Valley)", 1721777),
    # Region III
    "Aurora": ProvinceMeta("R03_AURORA", "Baler", "Aurora", "Region III (Central Luzon)", 1728264),
    "Bataan": ProvinceMeta("R03_BATAAN", "Balanga", "Bataan", "Region III (Central Luzon)", 1728523),
    "Bulacan": ProvinceMeta("R03_BULACAN", "Malolos", "Bulacan", "Region III (Central Luzon)", 1702540),
    "Nueva Ecija": ProvinceMeta("R03_NUEVA_ECIJA", "Palayan", "Nueva Ecija", "Region III (Central Luzon)", 1696165),
    "Pampanga": ProvinceMeta("R03_PAMPANGA", "San Fernando", "Pampanga", "Region III (Central Luzon)", 1690039),
    "Tarlac": ProvinceMeta("R03_TARLAC", "Tarlac City", "Tarlac", "Region III (Central Luzon)", 1682812),
    "Zambales": ProvinceMeta("R03_ZAMBALES", "Iba", "Zambales", "Region III (Central Luzon)", 1711437),
    # Region IV-A
    "Batangas": ProvinceMeta("R4A_BATANGAS", "Batangas City", "Batangas", "Region IV-A (CALABARZON)", 1726280),
    "Cavite": ProvinceMeta("R4A_CAVITE", "Trece Martires", "Cavite", "Region IV-A (CALABARZON)", 1681339),
    "Laguna": ProvinceMeta("R4A_LAGUNA", "Santa Cruz", "Laguna", "Region IV-A (CALABARZON)", 1688253),
    "Quezon": ProvinceMeta("R4A_QUEZON", "Lucena", "Quezon", "Region IV-A (CALABARZON)", 1705357),
    "Rizal": ProvinceMeta("R4A_RIZAL", "Antipolo", "Rizal", "Region IV-A (CALABARZON)", 1730501),
    # MIMAROPA
    "Marinduque": ProvinceMeta("R4B_MARINDUQUE", "Boac", "Marinduque", "MIMAROPA Region", 1724576),
    "Occidental Mindoro": ProvinceMeta("R4B_OCCIDENTAL_MINDORO", "Mamburao", "Occidental Mindoro", "MIMAROPA Region", 1702263),
    "Oriental Mindoro": ProvinceMeta("R4B_ORIENTAL_MINDORO", "Calapan", "Oriental Mindoro", "MIMAROPA Region", 1720561),
    "Palawan": ProvinceMeta("R4B_PALAWAN", "Puerto Princesa", "Palawan", "MIMAROPA Region", 1692685),
    "Romblon": ProvinceMeta("R4B_ROMBLON", "Romblon", "Romblon", "MIMAROPA Region", 1691538),
    # Region V
    "Albay": ProvinceMeta("R05_ALBAY", "Legazpi", "Albay", "Region V (Bicol Region)", 1706889),
    "Camarines Norte": ProvinceMeta("R05_CAMARINES_NORTE", "Daet", "Camarines Norte", "Region V (Bicol Region)", 1716287),
    "Camarines Sur": ProvinceMeta("R05_CAMARINES_SUR", "Pili", "Camarines Sur", "Region V (Bicol Region)", 1693794),
    "Catanduanes": ProvinceMeta("R05_CATANDUANES", "Virac", "Catanduanes", "Region V (Bicol Region)", 1679802),
    "Masbate": ProvinceMeta("R05_MASBATE", "Masbate City", "Masbate", "Region V (Bicol Region)", 1700712),
    "Sorsogon": ProvinceMeta("R05_SORSOGON", "Sorsogon City", "Sorsogon", "Region V (Bicol Region)", 1685755),
    # Region VI
    "Aklan": ProvinceMeta("R06_AKLAN", "Kalibo", "Aklan", "Region VI (Western Visayas)", 1709632),
    "Antique": ProvinceMeta("R06_ANTIQUE", "San Jose de Buenavista", "Antique", "Region VI (Western Visayas)", 1689540),
    "Capiz": ProvinceMeta("R06_CAPIZ", "Roxas City", "Capiz", "Region VI (Western Visayas)", 1691444),
    "Guimaras": ProvinceMeta("R06_GUIMARAS", "Jordan", "Guimaras", "Region VI (Western Visayas)", 1710116),
    "Iloilo": ProvinceMeta("R06_ILOILO", "Iloilo City", "Iloilo", "Region VI (Western Visayas)", 1711005),
    # Negros Island Region (NIR)
    "Negros Occidental": ProvinceMeta("NIR_NEGROS_OCCIDENTAL", "Bacolod", "Negros Occidental", "Negros Island Region (NIR)", 1729564),
    "Negros Oriental": ProvinceMeta("NIR_NEGROS_ORIENTAL", "Dumaguete", "Negros Oriental", "Negros Island Region (NIR)", 1714201),
    "Siquijor": ProvinceMeta("NIR_SIQUIJOR", "Siquijor", "Siquijor", "Negros Island Region (NIR)", 1686066),
    # Region VII
    "Bohol": ProvinceMeta("R07_BOHOL", "Tagbilaran", "Bohol", "Region VII (Central Visayas)", 1684497),
    "Cebu": ProvinceMeta("R07_CEBU", "Cebu City", "Cebu", "Region VII (Central Visayas)", 1717512),
    # Region VIII
    "Biliran": ProvinceMeta("R08_BILIRAN", "Naval", "Biliran", "Region VIII (Eastern Visayas)", 1697879),
    "Eastern Samar": ProvinceMeta("R08_EASTERN_SAMAR", "Borongan", "Eastern Samar", "Region VIII (Eastern Visayas)", 1723893),
    "Leyte": ProvinceMeta("R08_LEYTE", "Tacloban", "Leyte", "Region VIII (Eastern Visayas)", 1684712),
    "Northern Samar": ProvinceMeta("R08_NORTHERN_SAMAR", "Catarman", "Northern Samar", "Region VIII (Eastern Visayas)", 1717926),
    "Samar": ProvinceMeta("R08_SAMAR", "Catbalogan", "Samar", "Region VIII (Eastern Visayas)", 1717911),
    "Southern Leyte": ProvinceMeta("R08_SOUTHERN_LEYTE", "Maasin", "Southern Leyte", "Region VIII (Eastern Visayas)", 1704758),
    # Region IX
    "Zamboanga del Norte": ProvinceMeta("R09_ZAMBOANGA_DEL_NORTE", "Dipolog", "Zamboanga del Norte", "Region IX (Zamboanga Peninsula)", 1714674),
    "Zamboanga del Sur": ProvinceMeta("R09_ZAMBOANGA_DEL_SUR", "Pagadian", "Zamboanga del Sur", "Region IX (Zamboanga Peninsula)", 1696710),
    "Zamboanga Sibugay": ProvinceMeta("R09_ZAMBOANGA_SIBUGAY", "Ipil", "Zamboanga Sibugay", "Region IX (Zamboanga Peninsula)", 1710612),
    "Sulu": ProvinceMeta("R09_SULU", "Jolo", "Sulu", "Region IX (Zamboanga Peninsula)", 1710141),
    # Region X
    "Bukidnon": ProvinceMeta("R10_BUKIDNON", "Malaybalay", "Bukidnon", "Region X (Northern Mindanao)", 1702934),
    "Camiguin": ProvinceMeta("R10_CAMIGUIN", "Mambajao", "Camiguin", "Region X (Northern Mindanao)", 1702348),
    "Lanao del Norte": ProvinceMeta("R10_LANAO_DEL_NORTE", "Tubod", "Lanao del Norte", "Region X (Northern Mindanao)", 1681149),
    "Misamis Occidental": ProvinceMeta("R10_MISAMIS_OCCIDENTAL", "Oroquieta", "Misamis Occidental", "Region X (Northern Mindanao)", 1697006),
    "Misamis Oriental": ProvinceMeta("R10_MISAMIS_ORIENTAL", "Cagayan de Oro", "Misamis Oriental", "Region X (Northern Mindanao)", 1721080),
    # Region XI
    "Davao de Oro": ProvinceMeta("R11_DAVAO_DE_ORO", "Nabunturan", "Davao de Oro", "Region XI (Davao Region)", 1698887),
    "Davao del Norte": ProvinceMeta("R11_DAVAO_DEL_NORTE", "Tagum", "Davao del Norte", "Region XI (Davao Region)", 1684269),
    "Davao del Sur": ProvinceMeta("R11_DAVAO_DEL_SUR", "Davao City", "Davao del Sur", "Region XI (Davao Region)", 1715348),
    "Davao Occidental": ProvinceMeta("R11_DAVAO_OCCIDENTAL", "Malita", "Davao Occidental", "Region XI (Davao Region)", 1702649),
    "Davao Oriental": ProvinceMeta("R11_DAVAO_ORIENTAL", "Mati", "Davao Oriental", "Region XI (Davao Region)", 1700360),
    # Region XII
    "Cotabato": ProvinceMeta("R12_COTABATO", "Kidapawan", "Cotabato", "Region XII (SOCCSKSARGEN)", 1708824),
    "Sarangani": ProvinceMeta("R12_SARANGANI", "Alabel", "Sarangani", "Region XII (SOCCSKSARGEN)", 1731744),
    "South Cotabato": ProvinceMeta("R12_SOUTH_COTABATO", "Koronadal", "South Cotabato", "Region XII (SOCCSKSARGEN)", 1708522),
    "Sultan Kudarat": ProvinceMeta("R12_SULTAN_KUDARAT", "Isulan", "Sultan Kudarat", "Region XII (SOCCSKSARGEN)", 1710470),
    # Region XIII
    "Agusan del Norte": ProvinceMeta("R13_AGUSAN_DEL_NORTE", "Butuan", "Agusan del Norte", "Region XIII (Caraga)", 1722186),
    "Agusan del Sur": ProvinceMeta("R13_AGUSAN_DEL_SUR", "Prosperidad", "Agusan del Sur", "Region XIII (Caraga)", 1692747),
    "Dinagat Islands": ProvinceMeta("R13_DINAGAT_ISLANDS", "San Jose", "Dinagat Islands", "Region XIII (Caraga)", 1689549),
    "Surigao del Norte": ProvinceMeta("R13_SURIGAO_DEL_NORTE", "Surigao City", "Surigao del Norte", "Region XIII (Caraga)", 1685218),
    "Surigao del Sur": ProvinceMeta("R13_SURIGAO_DEL_SUR", "Tandag", "Surigao del Sur", "Region XIII (Caraga)", 1683302),
    # BARMM
    "Basilan": ProvinceMeta("BARMM_BASILAN", "Lamitan", "Basilan", "Bangsamoro Autonomous Region In Muslim Mindanao (BARMM)", 1707761),
    "Lanao del Sur": ProvinceMeta("BARMM_LANAO_DEL_SUR", "Marawi", "Lanao del Sur", "Bangsamoro Autonomous Region In Muslim Mindanao (BARMM)", 1701053),
    "Maguindanao del Norte": ProvinceMeta("BARMM_MAGUINDANAO_DEL_NORTE", "Datu Odin Sinsuat", "Maguindanao del Norte", "Bangsamoro Autonomous Region In Muslim Mindanao (BARMM)", 1714781),
    "Maguindanao del Sur": ProvinceMeta("BARMM_MAGUINDANAO_DEL_SUR", "Buluan", "Maguindanao del Sur", "Bangsamoro Autonomous Region In Muslim Mindanao (BARMM)", 1722818),
    "Tawi-Tawi": ProvinceMeta("BARMM_TAWI_TAWI", "Bongao", "Tawi-Tawi", "Bangsamoro Autonomous Region In Muslim Mindanao (BARMM)", 1724088),
}

# Explicit geographic rollup map for the 17 provincial HUCs and 2 special PSA areas
HUC_AND_SPECIAL_TO_PROVINCE: Dict[str, Tuple[str, str]] = {
    "City of Baguio": ("Benguet", "Province + HUC Combined"),
    "City of Angeles": ("Pampanga", "Province + HUC Combined"),
    "City of Olongapo": ("Zambales", "Province + HUC Combined"),
    "City of Lucena": ("Quezon", "Province + HUC Combined"),
    "City of Puerto Princesa": ("Palawan", "Province + HUC Combined"),
    "City of Iloilo": ("Iloilo", "Province + HUC Combined"),
    "City of Bacolod": ("Negros Occidental", "Province + HUC Combined"),
    "City of Cebu": ("Cebu", "Province + HUC Combined"),
    "City of Lapu-Lapu": ("Cebu", "Province + HUC Combined"),
    "City of Mandaue": ("Cebu", "Province + HUC Combined"),
    "City of Tacloban": ("Leyte", "Province + HUC Combined"),
    "City of Zamboanga": ("Zamboanga del Sur", "Province + HUC Combined"),
    "City of Iligan": ("Lanao del Norte", "Province + HUC Combined"),
    "City of Cagayan De Oro": ("Misamis Oriental", "Province + HUC Combined"),
    "City of Davao": ("Davao del Sur", "Province + HUC Combined"),
    "City of General Santos": ("South Cotabato", "Province + HUC Combined"),
    "City of Butuan": ("Agusan del Norte", "Province + HUC Combined"),
    # Geographically contiguous special administrative units in PSA 2024
    "City of Isabela": ("Basilan", "Province + Special Area Combined"),
    "Special Geographic Area": ("Cotabato", "Province + Special Area Combined"),
}


def clean_psa_name(raw_name: str) -> str:
    """Strip PSA dot indentation, footnote markers (1/, *, **), and parenthetical notes."""
    text = raw_name.lstrip(".").strip()
    text = re.sub(r"\(Not a Province\)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*\d+/\*?\s*$", "", text)
    text = re.sub(r"\s*\*+\s*$", "", text)
    return re.sub(r"\s+", " ", text).strip()


def load_geonames_coordinates(
    zip_path: Path, required_ids: Set[int]
) -> Dict[int, Tuple[float, float, str]]:
    """Extract (latitude, longitude, geonames_name) for required GeoNames IDs from PH.zip."""
    if not zip_path.exists():
        raise FileNotFoundError(
            f"GeoNames archive not found at {zip_path}. "
            "Download PH.zip from https://download.geonames.org/export/dump/PH.zip "
            "and place it in data/reference/PH.zip."
        )

    coords: Dict[int, Tuple[float, float, str]] = {}
    with zipfile.ZipFile(zip_path, "r") as zf:
        with zf.open("PH.txt") as raw_stream:
            reader = csv.reader(io.TextIOWrapper(raw_stream, encoding="utf-8"), delimiter="\t")
            for row in reader:
                if len(row) < 6:
                    continue
                gid = int(row[0])
                if gid in required_ids:
                    lat = float(row[4])
                    lon = float(row[5])
                    if not (
                        PH_BOUNDING_BOX["minlatitude"] <= lat <= PH_BOUNDING_BOX["maxlatitude"]
                        and PH_BOUNDING_BOX["minlongitude"] <= lon <= PH_BOUNDING_BOX["maxlongitude"]
                    ):
                        raise ValueError(
                            f"GeoNames ID {gid} ({row[1]}) coordinates ({lat}, {lon}) "
                            "fall outside PH_BOUNDING_BOX."
                        )
                    coords[gid] = (lat, lon, row[1])
                    if len(coords) == len(required_ids):
                        break

    missing_ids = required_ids - set(coords.keys())
    if missing_ids:
        raise RuntimeError(f"GeoNames IDs not found in {zip_path}: {sorted(missing_ids)}")

    logger.info("Loaded verified WGS84 coordinates for %d locations from %s", len(coords), zip_path.name)
    return coords


def extract_psa_all_ages(xlsx_path: Path) -> Tuple[int, List[Tuple[str, str, int]]]:
    """Read the All Ages block from PSA 2024 Excel and return (national_total, area_rows)."""
    wb = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    ws = wb.active

    started = False
    current_region = ""
    national_total = 0
    rows: List[Tuple[str, str, int]] = []

    for row in ws.iter_rows(values_only=True):
        age_group, raw_area, both_sexes = (row + (None, None, None))[:3]
        if age_group == "All Ages":
            started = True
        elif started and age_group is not None and age_group != "All Ages":
            break

        if not started or not raw_area:
            continue

        area_str = str(raw_area)
        pop = int(both_sexes)

        if area_str.strip().upper() == "PHILIPPINES":
            national_total = pop
        elif area_str.startswith("...."):
            rows.append((current_region, clean_psa_name(area_str), pop))
        elif area_str.startswith(".."):
            current_region = clean_psa_name(area_str)

    wb.close()
    return national_total, rows


def build_seed(
    xlsx_path: Path = PSA_POPULATION_XLSX,
    geonames_zip: Path = GEONAMES_PH_ZIP,
    out_csv: Path = PH_LOCATIONS_SEED_CSV,
) -> None:
    """Merge PSA 2024 population with GeoNames PH.zip coordinates, reconcile, and write CSV."""
    required_gids = {meta.geoname_id for meta in PROVINCE_CATALOG.values()}
    if len(required_gids) != len(PROVINCE_CATALOG):
        raise RuntimeError("Duplicate geoname_id detected in PROVINCE_CATALOG.")

    geonames_coords = load_geonames_coordinates(geonames_zip, required_gids)
    national_total, psa_rows = extract_psa_all_ages(xlsx_path)
    logger.info(
        "Loaded %d PSA subnational rows | official national total = %s",
        len(psa_rows),
        f"{national_total:,}",
    )

    totals: Dict[str, int] = {prov: 0 for prov in PROVINCE_CATALOG}
    area_types: Dict[str, str] = {prov: "Province" for prov in PROVINCE_CATALOG}
    area_types["Metro Manila"] = "NCR Combined"

    unmapped: List[Tuple[str, str, int]] = []
    for region_name, area_name, pop in psa_rows:
        if region_name == "National Capital Region (NCR)":
            totals["Metro Manila"] += pop
        elif area_name in PROVINCE_CATALOG:
            totals[area_name] += pop
        elif area_name in HUC_AND_SPECIAL_TO_PROVINCE:
            target_prov, combined_type = HUC_AND_SPECIAL_TO_PROVINCE[area_name]
            totals[target_prov] += pop
            area_types[target_prov] = combined_type
        else:
            unmapped.append((region_name, area_name, pop))

    if unmapped:
        raise RuntimeError(f"Unmapped PSA areas found: {unmapped}")

    missing_pop = [prov for prov, pop in totals.items() if pop <= 0]
    if missing_pop:
        raise RuntimeError(f"Provinces missing population counts: {missing_pop}")

    seed_total = sum(totals.values())
    if seed_total != national_total:
        raise RuntimeError(
            f"Population reconciliation failed: seed_total={seed_total:,} != national_total={national_total:,}"
        )

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "location_id",
        "geoname_id",
        "city",
        "province",
        "region",
        "area_type",
        "latitude",
        "longitude",
        "population",
        "population_year",
    ]
    with out_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for prov_key, meta in PROVINCE_CATALOG.items():
            lat, lon, _ = geonames_coords[meta.geoname_id]
            writer.writerow(
                {
                    "location_id": meta.location_id,
                    "geoname_id": meta.geoname_id,
                    "city": meta.city,
                    "province": meta.province,
                    "region": meta.region,
                    "area_type": area_types[prov_key],
                    "latitude": f"{lat:.6f}",
                    "longitude": f"{lon:.6f}",
                    "population": totals[prov_key],
                    "population_year": POPULATION_YEAR,
                }
            )

    logger.info(
        "Wrote %d provincial units to %s | reconciled total population = %s (100.0%% match)",
        len(PROVINCE_CATALOG),
        out_csv,
        f"{seed_total:,}",
    )


if __name__ == "__main__":
    build_seed()
