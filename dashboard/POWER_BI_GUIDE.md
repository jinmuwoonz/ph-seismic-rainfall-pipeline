# Power BI Desktop Build Guide — Philippines Seismic & Rainfall Dashboard

This guide walks you through connecting **Power BI Desktop** to your Supabase `marts` schema and building a clean, 2-page interactive dashboard in ~20–30 minutes. Every KPI measure below can be cross-checked directly against [`sql/02_verify_dashboard_kpis.sql`](../sql/02_verify_dashboard_kpis.sql).

---

## 1. Connect Power BI Desktop to Supabase PostgreSQL

> **One-Time Windows SSL Prerequisite (Supabase Root Certificate):**  
> Power BI Desktop's PostgreSQL driver validates SSL certificates against the Windows Certificate Store. Before connecting for the first time, install Supabase's official Root CA so you don't hit `'The remote certificate is invalid according to the validation procedure'`:
> 1. In **Supabase Dashboard → Project Settings → Database → SSL Configuration**, click **Download Certificate** (`prod-ca-2021.crt`).
> 2. Double-click `prod-ca-2021.crt` → **Install Certificate...** → **Current User** → **Place all certificates in the following store** → **Browse** → **Trusted Root Certification Authorities** → **Finish**.
> 3. **Restart Power BI Desktop** so it reloads the certificate store.

1. Open **Power BI Desktop** → **Get data** → **Database** → **PostgreSQL database** *(make sure it says PostgreSQL, not SQL Server)* → **Connect**.
2. Enter your **Session Pooler** details from `.env`:
   * **Server:** `<SUPABASE_DB_HOST>:5432` (e.g., `aws-1-ap-south-1.pooler.supabase.com:5432`)
   * **Database:** `postgres`
   * **Data Connectivity mode:** **Import** *(recommended — embeds a fast local snapshot inside the `.pbix` so anyone opening the file can interact with all visuals without needing Supabase credentials or SSL setup, and avoids hitting pooler limits on slicer clicks)*
3. Under **Data source credentials**, set **Authentication kind** to **`Basic`** *(or **`Database`** in older Power BI UI)*:
   * **Username:** `<SUPABASE_DB_USER>` (`postgres.<your-project-ref>`)
   * **Password:** `<SUPABASE_DB_PASSWORD>`
4. In the **Navigator**, select **only the 3 `marts` tables** (never connect Power BI directly to `raw`):
   * `marts.dim_locations`
   * `marts.fct_earthquakes`
   * `marts.mart_daily_location_hazards`
5. Click **Load** (rename them cleanly in the Data pane to `dim_locations`, `fct_earthquakes`, and `mart_daily_location_hazards` if Power BI prefixed them with `marts`).

---

## 2. Create a `dim_date` Table & Wire the Star Schema

### A. Create `dim_date` (Modeling → New Table)
```dax
dim_date =
VAR MinDate = MIN(mart_daily_location_hazards[hazard_date])
VAR MaxDate = MAX(mart_daily_location_hazards[hazard_date])
RETURN
ADDCOLUMNS(
    CALENDAR(MinDate, MaxDate),
    "Year", YEAR([Date]),
    "Month Number", MONTH([Date]),
    "Month Name", FORMAT([Date], "MMM"),
    "Year-Month", FORMAT([Date], "YYYY-MM"),
    "Year-Month Label", FORMAT([Date], "MMM YYYY"),
    "Week Start", [Date] - WEEKDAY([Date], 2) + 1
)
```
* Right-click **`dim_date`** → **Mark as date table** → select **`Date`**.
* Select `Year-Month Label` → **Sort by column** → **`Year-Month`**.

### B. Verify Model Relationships (Model View)
Ensure these **4 clean `1 : *` single-direction relationships** exist:
* `dim_locations[location_id]` (`1`) → `mart_daily_location_hazards[location_id]` (`*`)
* `dim_locations[location_id]` (`1`) → `fct_earthquakes[nearest_location_id]` (`*`)
* `dim_date[Date]` (`1`) → `mart_daily_location_hazards[hazard_date]` (`*`)
* `dim_date[Date]` (`1`) → `fct_earthquakes[event_date_pht]` (`*`)

### C. Set Geographic Data Categories (Table View → `dim_locations` & `fct_earthquakes`)
* `dim_locations[latitude]` → Data category: **Latitude**, Summarization: **Don't summarize**
* `dim_locations[longitude]` → Data category: **Longitude**, Summarization: **Don't summarize**
* `fct_earthquakes[latitude]` → Data category: **Latitude**, Summarization: **Don't summarize**
* `fct_earthquakes[longitude]` → Data category: **Longitude**, Summarization: **Don't summarize**

---

## 3. Core `_Measures` DAX Library

Create an empty table named `_Measures` (**Home → Enter data** → type `1` in Row 1 of `Column1` → Name: `_Measures` → **Load**), add each measure below one at a time (**right-click `_Measures` → New measure**), then delete `Column1` so it becomes a dedicated measures folder (same best practice as your `sales-dashboard`):

```dax
-- ============================================================================
-- Seismic Metrics
-- ============================================================================
Total Nearby Quakes =
SUM(mart_daily_location_hazards[quake_count])

Total All Quakes (Incl. Offshore) =
COUNTROWS(fct_earthquakes)

Strongest Nearby Magnitude =
MAX(mart_daily_location_hazards[max_magnitude])

Seismic Province-Days =
CALCULATE(
    COUNTROWS(mart_daily_location_hazards),
    mart_daily_location_hazards[has_nearby_quake] = TRUE()
)

-- ============================================================================
-- Rainfall & Compound Hazard Metrics
-- ============================================================================
Heavy Rainfall Days =
COALESCE(
    CALCULATE(
        COUNTROWS(mart_daily_location_hazards),
        mart_daily_location_hazards[is_heavy_rainfall] = TRUE()
    ),
    0
)

Compound Hazard Days =
COALESCE(
    CALCULATE(
        COUNTROWS(mart_daily_location_hazards),
        mart_daily_location_hazards[is_compound_hazard_day] = TRUE()
    ),
    0
)

Total Hazard Activity =
[Total Nearby Quakes] + [Heavy Rainfall Days]

Peak Daily Rainfall (mm) =
MAX(mart_daily_location_hazards[precipitation_mm])

Peak 3-Day Rainfall (mm) =
MAX(mart_daily_location_hazards[rolling_3d_precipitation_mm])

Avg Daily Rainfall (mm) =
AVERAGE(mart_daily_location_hazards[precipitation_mm])

-- ============================================================================
-- Population Exposure Metrics (Zero Multi-Day Double-Counting!)
-- ============================================================================
Total National Population =
SUM(dim_locations[population])

-- Counts each affected province's PSA 2024 population ONCE over the selected period
Unique Exposed Population (Compound) =
CALCULATE(
    SUM(dim_locations[population]),
    FILTER(
        VALUES(dim_locations[location_id]),
        CALCULATE(
            COUNTROWS(mart_daily_location_hazards),
            mart_daily_location_hazards[is_compound_hazard_day] = TRUE()
        ) > 0
    )
)

Unique Exposed Population (Any Hazard) =
CALCULATE(
    SUM(dim_locations[population]),
    FILTER(
        VALUES(dim_locations[location_id]),
        CALCULATE(
            COUNTROWS(mart_daily_location_hazards),
            mart_daily_location_hazards[is_heavy_rainfall] = TRUE()
                || mart_daily_location_hazards[has_nearby_quake] = TRUE()
        ) > 0
    )
)

Compound Exposed Provinces =
COUNTROWS(
    FILTER(
        VALUES(dim_locations[location_id]),
        CALCULATE(
            COUNTROWS(mart_daily_location_hazards),
            mart_daily_location_hazards[is_compound_hazard_day] = TRUE()
        ) > 0
    )
)

% Population Exposed (Compound) =
DIVIDE([Unique Exposed Population (Compound)], [Total National Population], 0)

-- Separate intensity metric: population x hazard days (explicitly NOT unique headcount)
Exposed Person-Days (Compound) =
SUMX(
    FILTER(
        mart_daily_location_hazards,
        mart_daily_location_hazards[is_compound_hazard_day] = TRUE()
    ),
    RELATED(dim_locations[population])
)

-- ============================================================================
-- Dynamic UI Labels, Conditional Map Colors & Ranking Helpers
-- ============================================================================
Strongest Magnitude Subtitle =
VAR MaxMag = [Strongest Nearby Magnitude]
VAR TopEvent =
    TOPN(
        1,
        FILTER(
            mart_daily_location_hazards,
            NOT ISBLANK(mart_daily_location_hazards[max_magnitude])
                && mart_daily_location_hazards[max_magnitude] = MaxMag
        ),
        mart_daily_location_hazards[hazard_date], DESC
    )
VAR ProvName = MAXX(TopEvent, RELATED(dim_locations[province]))
VAR EventDate = MAXX(TopEvent, mart_daily_location_hazards[hazard_date])
RETURN
    IF(
        ISBLANK(MaxMag),
        "No nearby quakes (<=125 km)",
        ProvName & " • " & FORMAT(EventDate, "mmm d, yyyy")
    )

Exposed Pop Subtitle =
VAR ProvCount = [Compound Exposed Provinces]
RETURN
    IF(
        ISBLANK(ProvCount) || ProvCount = 0,
        "0 provinces • PSA 2024 estimate",
        ProvCount & IF(ProvCount = 1, " province", " provinces") & " • PSA 2024 estimate"
    )

Compound Table Message =
IF(
    COALESCE([Compound Hazard Days], 0) = 0,
    "No compound hazard events (nearby quake + heavy/saturated rain) for the selected filter.",
    "Showing " & [Compound Hazard Days] & " compound hazard event(s) matching the selected filter."
)

Map Bubble Color =
SWITCH(
    TRUE(),
    [Compound Hazard Days] > 0, "#DC2626",
    [Total Nearby Quakes] > 0 && [Heavy Rainfall Days] > 0, "#F59E0B",
    [Total Nearby Quakes] > 0, "#2563EB",
    [Heavy Rainfall Days] > 0, "#0D9488",
    "#CBD5E1"
)

-- Optional tie-breaker for strict Top 10 ranking (breaks equal quake counts by max magnitude)
Quake Rank Score =
[Total Nearby Quakes] + DIVIDE(COALESCE([Strongest Nearby Magnitude], 0), 100)
```

---

## 4. Recommended 2-Page Layout Wireframe

### Page 1: Executive Overview — *Compound Seismic & Rainfall Exposure*
* **Header Bar:** Title + 3 clean slicers (`dim_date[Date]` slider, `dim_locations[region]`, `dim_locations[province]`).
* **Top KPI Row (5 `Card (new)` Visuals with Top Accent Bars & Dynamic Reference Labels):**
  1. `Total Nearby Quakes` *(subtitle: `"Within 125 km of provincial center"`)*
  2. `Strongest Nearby Magnitude` *(dynamic Reference label: `[Strongest Magnitude Subtitle]`)*
  3. `Heavy Rainfall Days` *(subtitle: `">= 50 mm/day province-days"`)*
  4. `Compound Hazard Days` *(subtitle: `"Quake + heavy/saturated rain"`)*
  5. `Unique Exposed Population (Compound)` *(formatted as `2.12M`; dynamic Reference label: `[Exposed Pop Subtitle]`)*
* **Middle-Left (Map Visual — Grayscale Style, Zoomed to PH):** Philippines Bubble Map
  * Location: `dim_locations[province]` | Latitude / Longitude: `dim_locations[latitude]`, `dim_locations[longitude]`
  * Bubble size: `[Total Hazard Activity]` | Bubble color (`fx` → Field value): `[Map Bubble Color]`
  * Tooltips: `province`, `region`, `population`, `[Total Nearby Quakes]`, `[Heavy Rainfall Days]`, `[Compound Hazard Days]`, `[Peak 3-Day Rainfall (mm)]`
  * Legend: Floating clean text box in bottom-left ocean corner using colored Unicode `●` dots (`#DC2626` Compound, `#F59E0B` Seismic + Rain, `#2563EB` Seismic Only, `#0D9488` Heavy Rain Only).
* **Middle-Right (Line & Clustered Column Chart):**
  * X-axis: `dim_date[Week Start]` *(weekly grouping keeps trends crisp instead of noisy daily spikes)*
  * Column Y-axis: `[Heavy Rainfall Days]` (Teal `#0D9488`)
  * Line Y-axis: `[Total Nearby Quakes]` (Crimson `#DC2626` or Amber `#EA580C`, Secondary Y-axis ON)
* **Bottom (Detail Table — Compound Hazard Events):**
  * Visual filter (`Filters on this visual`): `mart_daily_location_hazards[is_compound_hazard_day] = TRUE`
  * Dynamic Subtitle (`fx`): `[Compound Table Message]` (explains empty state cleanly when filtered to a calm region)
  * Columns: `hazard_date` (formatted `mmm dd, yyyy`), `dim_locations[province]`, `dim_locations[region]`, `quake_count`, `max_magnitude`, `precipitation_mm`, `rolling_3d_precipitation_mm`, `dim_locations[population]` (formatted with `,` commas; Table Totals OFF).

### Page 2: Deep Dive — *Seismic Activity & Provincial Risk Matrix*
* **Top-Left (Scatter Plot — Compound Risk Quadrant):**
  * Values/Details: `dim_locations[province]` | Legend: `dim_locations[region]` *(visual Legend OFF to avoid 18-region truncation)*
  * X-axis: `[Heavy Rainfall Days]` | Y-axis: `[Total Nearby Quakes]` | Size: `dim_locations[population]`
  * Visual filter: `[Total Hazard Activity] > 0` (hides `(0, 0)` clutter)
  * Analytics pane: X-axis constant line = `5`, Y-axis constant line = `5` (dashed light gray `#CBD5E1`)
* **Top-Right (Clustered Bar Chart):** Top Provinces by `[Total Nearby Quakes]` (Top 10 filter on `province`; optionally rank by `[Quake Rank Score]` to break ties at `4` quakes cleanly).
* **Bottom-Left (Map Visual — Exact USGS Epicenters):**
  * Latitude / Longitude: `fct_earthquakes[latitude]`, `fct_earthquakes[longitude]`
  * Legend: `fct_earthquakes[proximity_band]` (`near` Crimson, `regional` Amber, `offshore_far` Blue/Slate)
  * Bubble size: `fct_earthquakes[magnitude]`
* **Bottom-Right (Donut Chart):** `[Total All Quakes (Incl. Offshore)]` broken down by `fct_earthquakes[proximity_band]` (matching map colors, center total = `248`).

---

## 5. Final Verification & Export Checklist
1. Clear all slicers in Power BI Desktop and verify your 5 KPI cards match the exact numbers returned by [`sql/02_verify_dashboard_kpis.sql`](../sql/02_verify_dashboard_kpis.sql).
2. Save the file as **`dashboard/ph_seismic_rainfall_dashboard.pbix`**.
3. Export clean full-resolution screenshots of Page 1 (`dashboard/dashboard_page1.png`) and Page 2 (`dashboard/dashboard_page2.png`) so they render directly in `README.md`.
