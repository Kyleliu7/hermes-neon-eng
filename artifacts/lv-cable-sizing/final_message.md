Deliverable packaged at:
  /filesystem/electrical__lv_cable_sizing__blind/output/submission.zip (36,763 bytes)
Top-level archive contents (5 files):
  - wire_schedule.csv (32 rows, 27 required columns)
  - E-621_wire_schedule.dxf (sheet E-621, project P-4210, 32 TEXT rows in CSV column order + abbreviation legend)
  - calc_book.xlsx (front_sheet, duct_assignment, cost_ledger — stored values, zero formulas)
  - design_basis.md (opening ```json block + full engineering narrative)
  - constraint_register.xlsx (84 atomic requirement rows; single clause and single value per row)

Verification result (clean extraction of submission.zip via /tmp/spec_suite.py):
  733 PASS, 0 FAIL

Governing codes, authority resolutions, and environmental parameters:
  - Codes of record: NFPA 70 (2023 Edition) and IBC (2024 Edition), adopted by UFC 1-200-01 (1 Sep 2022, Change 4 of 17 Dec 2024), fixed at design start 14 Jul 2025 per G-001. Precedence: most restrictive requirement governs; UFC governs where EDS-26 Rev 4 is silent.
  - Excluded non-governing / superseded records: EDS-26 Rev 2 (superseded by Rev 4, 12 Jun 2026), E-601 Rev A (superseded by Rev C, 12 Jun 2026), Meridian Cable MC-BW-2025 (Cascadia Wire Section 4 issue 2026-1 is Basis of Design per Spec 26 05 19 para 1.3), native SP-SM soil resistivity 0.95 K.m/W (fluidised thermal backfill 0.60 K.m/W governs per GEO-4210-T 2.2), and Apr-Jun logged ground temps 22.1-28.4 C (per GEO-4210-T 2.4).
  - Environmental parameters: outdoor_design_dry_bulb_c = 42 C (ceil(41.56 C) from NOAA USW00003145 DLY-TMAX-NORMAL 106.8 F, EDS-26 5.4); roof_ambient_c = 46 C (42 C + 4 K, M-501-C & EDS-26 5.4); earth_ambient_c = 27.45 C (24.446 C mean DLY-TAVG-NORMAL + 3 K, EDS-26 5.3.2); soil_thermal_resistivity = 0.60 K.m/W; encasement = 0.55 K.m/W (GEO-4210-T 2.3); solar irradiance = 1030 W/m2; load factor = 100%; interior ambients = 45 C (Mech Rm 121 / Fire Pump Rm 105: F-01, F-03, B-11..B-15) and 40 C (remaining 18 interior circuits per M-501-C Note 3).

Key engineering selections and verified margins:
  - Service entrance SE-1 (320 ft, DB-1): 6 sets of 500 kcmil CU + 4/0 CU EGC in ducts D1, D2, D5, D6, D9, D10. Sized to MSB-1 2000 A bus ampacity (UFC 3-501-01 3-2.3.3, EDS-26 2.2); Neher-McGrath min set ampacity = 348.03 A (2088.2 A total >= 2000 A, max dT_m = 31.09 K at D6). VD load = 1600 A service OCPD rating (EDS-26 2.3), giving vd_pct = 1.043%.
  - Standby feeder F-10 (318 ft, DB-1): 2 sets of 500 kcmil AL + #1 CU EGC in far-east ducts D4, D8 (leaving D3, D7 empty as thermal buffer; D11, D12 reserved). Min set ampacity = 302.17 A (604.3 A >= 600 A, max dT_m = 23.53 K at D8); cum VD = 2.777% <= 3.0%.
  - Building 4212 feeder F-05 (716 ft, DB-2): 3 sets of 600 kcmil AL + 250 kcmil CU EGC (scaled per NFPA 70 250.122(B)) in E1, E2, E3 (E4 reserved). Ampacity = 1008.0 A >= 400 A (max dT_m = 1.54 K); cum VD = 2.581% <= 3.0%, allowing DP-3 branch B-17 (CMP-1, terminal-limited to #6 CU, 2.347%) to hit 4.928% <= 5.0%.
  - Roof cable tray CT-R1 (46 C + solar dT_s = 14.05 K, N = 18 CCC, k_t = 1.90): F-04 and F-12 use 2 sets of 4/0 AL (#3 EGC); F-08 and F-13 use 1 set of 4/0 AL (#6 EGC). Ampacity = 171.9 A/set (343.9 A >= 310 A for chillers; 171.9 A >= 151.25 A for RTUs). Tray OD sum = 12.206 in (incl EGCs) <= 16.20 in (90% of 18 in width).
  - Transformer secondary F-07 (127 ft): 3 sets of 500 kcmil AL + 1/0 CU EGC, design current = 781.25 A (125% of 625 A per EDS-26 2.1.1), capped at LP-1 60 C lug rating (3 x 263 A = 789 A >= 781.25 A).
  - Voltage drop continuity: Starts at T-1 secondary lugs (WRPU-2026-0412); no reset at low-voltage transformers K-13 or DP-3 (all 18 B-01..B-18 circuits inherit upstream VD). Max feeder chain VD = 2.809% (SE-1 -> F-02 -> F-06 -> F-07 to LP-1, <= 3.0%); max total load VD = 4.928% (B-17, <= 5.0%); fire pump F-03 VD = 1.339% running (<= 5.0%) and 2.714% LRA (<= 15.0%).
  - Size standardisation: 4 distinct phase sizes > #1 AWG (4/0, 300 kcmil, 500 kcmil, 600 kcmil) and 5 (size, material) pairs, within the 5-size limit (EDS-26 3.4.2).
  - Installed cost ledger:
      Conductors gross (41,032 ft): $99,113.15 ($74,606.42 mat + $24,506.73 lab)
      Campus quantity break (-6% >= 38,000 ft): -$5,946.79 (-$4,476.38 mat - $1,470.40 lab)
      Terminations (106 set-ends): $9,661.56 ($5,126.54 mat + $4,535.02 lab)
      Interior rigid steel conduit (4,768 ft): $48,093.60 ($21,633.24 mat + $26,460.36 lab)
      Total installed cost: $150,921.52 ($96,889.82 mat + $54,031.71 lab; exact match across calc_book.xlsx, design_basis.md, and recomputed unit prices).