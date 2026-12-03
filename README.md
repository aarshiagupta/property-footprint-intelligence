# Property Footprint Intelligence

**DSC 180A Capstone | Cotality**
Team: Aarshia Gupta, Clayton Tan, Dhruv Sehgal, Dylan Louie

Mentor: Lawrence Vulis (Cotality)

## Overview
The property industry needs an accurate record of where every building in
the US is, what it's made of, and whether it has been demolished, merged,
or destroyed. Building footprints are increasingly extracted from satellite
imagery, but extraction tools have changed significantly between 2021 and
2025, which makes footprints inconsistent across time and sources. It is
often unclear whether a change in the data reflects a real change on the
ground or an artifact of how the footprint was extracted.

*AI Usage: We used Claude and Copilot to help explain documentation, with additional context on the readings, to help edit parts of this report, and to help plan our repository structure. AI assistance was used for DuckDB code, but all code validation was done manually. All prompts and further details are covered in* `AI_USE.md` *in the repository.*

## Project Phases
**Quarter 1 (Fall): building footprint extraction and analysis**
We are building a foundation in GIS and building data (spatial SQL with
DuckDB, OpenStreetMap, and Overture Maps) and focusing on how building
footprints are extracted and built. Using footprints from OpenStreetMap
(and possibly Microsoft Building Footprints), we develop and test methods
to manipulate footprints and detect geometric anomalies, such as concave
corners and other irregular shapes.

**Quarter 2 (Winter): automated error detection**
Our end goal is a system that automatically extracts building footprints
from satellite imagery and detects errors in them for the property
industry, such as buildings incorrectly marked as demolished or merged.
We will use National Structure Inventory (NSI) records with Overture
footprints, plant errors of known type and size, and measure how many a
footprint-based check can find.

## Footprint Analysis
Before applying anomaly detection at scale, we practice our methods on
OpenStreetMap building footprints from four San Diego zip codes (92103,
92104, 92037, and 92105). In each area, we profile the footprints
(building counts, vertex counts, and areas) and test the techniques our
anomaly detection will rely on: shifting footprints to simulate location
errors, buffering to find overlapping or touching buildings, shrinking
footprints to flag slivers and very small shapes, and checking where
centroids fall outside irregular footprints. These zip codes serve as
test areas for developing and validating the methods we will use in Q2.

## Data Sources
| Source | What it provides | How we get it |
|---|---|---|
| OpenStreetMap | Building footprints | `src/data/fetch_osm.py` (Overpass API via osmnx) |
| Census ZCTA boundaries | ZIP code boundary polygons | `src/data/fetch_osm.py` (Census TIGERweb) |
| Overture Maps (release 2026-11-18.0) | OSM + Microsoft ML footprints, used to check OSM coverage | `src/data/fetch_overture.py` (public S3, read by DuckDB) |
| National Structure Inventory | Structure records (use, size, value) for the Q2 proposal | `notebooks/proposal/prelim_nsi_overture.py` (USACE API) |

No account or API key is needed for any of them. Data files are not stored in
this repo: the scripts download them into `data/raw/` (git-ignored). All
footprints are reprojected to EPSG:32611 (UTM zone 11N, in meters) so that
distances, buffers, and areas are measured in meters.

## Repository Structure
    property-footprint-intelligence/
    ├── README.md
    ├── requirements.txt
    ├── run_report.py                  # rebuilds every number/figure in the Q1 report
    ├── data/                          # not tracked in git
    │   ├── raw/
    │   └── processed/
    ├── reports/
    │   ├── results/                   # one JSON per ZIP + displacement_sweep.csv
    │   └── figures/                   # figures used in the report
    ├── src/
    │   ├── data/
    │   │   ├── fetch_osm.py           # ZIP code -> OSM footprints + ZIP boundary
    │   │   └── fetch_overture.py      # ZIP code -> Overture footprints
    │   └── footprints/
    │       ├── metrics.py             # load into DuckDB; counts, vertices, areas
    │       ├── manipulate.py          # shifting footprints + overlap detector
    │       └── checks.py              # neighbours, negative buffers, centroids
    ├── notebooks/
    │   ├── exploration/               # GIS and spatial SQL fundamentals
    │   ├── footprint_analysis/        # one notebook per ZIP + reentrant corners (92104)
    │   └── proposal/                  # NSI vs Overture check for the Q2 proposal
    └── docs/
        ├── literature/                # notes on papers
        └── osm_contributions.md       # our OpenStreetMap edits

## Setup
Python 3.12.

    python -m venv .venv
    source .venv/bin/activate
    pip install -r requirements.txt

## Reproducing the Q1 report
1. Download the data for each ZIP (about 1-3 minutes per ZIP):

        for z in 92103 92104 92105 92037; do
          python src/data/fetch_osm.py --zip $z
          python src/data/fetch_overture.py --zip $z
        done

2. Rebuild all results and figures (a few minutes):

        python run_report.py

   This runs, for every ZIP: shape statistics, the original 5 m east shift,
   a sweep of shifts (1, 2, 5, 10 m in random directions, 5 seeds each, 25% of
   buildings), neighbour counts, negative buffers, centroid checks, and the
   OSM vs Overture coverage comparison. Outputs go to `reports/results/` and
   `reports/figures/`. All random choices use fixed seeds, so numbers repeat exactly.

3. The per-ZIP notebooks in `notebooks/footprint_analysis/` are the original
   homework walkthroughs (open after step 1).

## Q2 proposal data check
After step 1 above:

    python notebooks/proposal/prelim_nsi_overture.py --zips 92103 92104 92105 92037

This downloads NSI records for each ZIP and compares them with the Overture
footprints (results in `notebooks/proposal/prelim_results.json`).

## Status
- [x] GIS and spatial SQL fundamentals (DuckDB, Overture, OSM)
- [x] Manual OSM mapping
- [x] OSM footprint fetching by zip code
- [x] Footprint profiling and manipulation in four test areas
- [x] Reentrant (concave) corner detection in SQL (92104)
- [x] Displacement sweep and OSM vs Overture coverage check (Q1 report)
- [x] NSI vs Overture feasibility check (Q2 proposal)
- [ ] Automated extraction and error detection (Q2)
