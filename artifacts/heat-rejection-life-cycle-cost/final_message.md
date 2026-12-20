Deliverable generated and verified at:
/filesystem/final_batch4__mechanical_task3_ct_heat_lcc__blind/output/submission.zip

Package contents (8 files):
  - CT_SCHEDULE_CUP.dxf, CT_SCHEDULE_ANNEX.dxf, CT_SCHEDULE_LAB.dxf
  - CT_CALC_CUP.xlsx, CT_CALC_ANNEX.xlsx, CT_CALC_LAB.xlsx
  - constraint_register.csv (117 atomic rows; 0 superseded/cancelled authority citations)
  - design_basis.md

Governing Climatic, Property, Water, and Economic Basis:
  - Station POR (DC-02 para 5.1): Phoenix Airport NCEI LCD 2022-2024 FM-15 and FM-16 observations (mean station pressure 28.722063 inHg = 97,264.07 Pa).
  - Design outdoor WB (DC-02 para 5.2, UFC 3-410-01 2-4.2.4, RFI-031): 1.0% annual WB (75.0 F) + 5.0 F = 80.0 F.
  - Redundancy outdoor WB (GSA PBS-P100 5.1.3 Tier 1, DC-02 para 5.2/6.3, RFI-031): 0.4% annual WB (76.0 F) + 5.0 F = 81.0 F.
  - Freeze protection (DC-02 para 5.4, UFC 3-410-01 2-4.3.5): 99.6% annual DB = 41.0 F (> 32 F), so BASINHEATER = NO.
  - Scenario bins (DC-02 para 5.3): 180 bins (2 F WB x 5 F DB mid-points, scaled to 8,760 hr/yr).
  - Evaporation formulation (DC-02 para 7): SATURATED-EXIT throughout all water balance, allocation, discharge, and EC-01 LCC calculations.
  - Water chemistry (WT-01, UFM 3-230-13, 2022-07-26 WQP complete analysis): Ca = 109 mg/L (272.173 ppm as CaCO3), TDS = 1,720 ppm ROE, SiO2 = 16.0 mg/L (silica limit 9.375 COC), circulating M-alkalinity held at 120 ppm as CaCO3; PSI >= 5.60 at DesignPoint achieved CWR governs MaxAllowableCOC.
  - Economics (EC-01, 10 CFR 436, NISTIR 85-3273-40): Base date 1 Oct 2025, 1 yr construction (beneficial occupancy 1 Oct 2026), 25 yr service period (26 yr study period), DOE real discount rate 0.03, implied inflation 0.015, UPVStarElectricity = 15.335223, UPVStarWater = 21.777005, UPVNonFuel = 16.905969, UT-01 Rate Schedule GS-L ($0.0712/kWh, $17.80/kW-mo 12-month ratchet), PW-LTR-014 ($1.94/kgal makeup, $3.20/kgal blowdown, 3.5%/yr nominal escalation), WT-01 ($0.42/kgal).

Selected Plant Designs and Verified Performance:

1. CUP (Courthouse Central Utility Plant)
  - Selection: 4 x CTX-0600-S, 1,802 gpm (450.5 gpm/cell, WFR = 0.75083), SS-304, DE-2 (0.002% drift), 20 hp 6-pole TEFC Premium motor (91.7% eff, 10 CFR 431.25(h) Table 5 compliant), BASINCLR = 4.0 ft.
  - Setpoints & COC: CWSDESIGN = 86.0 F (achieved CWS = 85.36 F, CWR = 98.01 F), CWSMIN = 65.5 F, CWSOFFSET = 11.5 F, COC = 4.14 (MaxAllowableCOC = 4.1432, PSI = 5.601).
  - Redundancy (3 cells at 81.0 F WB): CWS = 88.01 F, RedundancyCapacity = 917.8 tons (>= 820.0 tons).
  - Electrical & Water: PeakCoincidentDemand = 515.12 kW (MCC-R1 spare 528.00 kW); AnnualMakeup = 9,565.7 kgal/yr (alloc 10,300 kgal/yr); PeakDayMakeup = 49,041 gal (alloc 58,000 gal); PeakDayBlowdown = 11,817 gal (limit 14,500 gal).
  - Roof Layout (M-401 Rev C / S-401 Rev C): 2 cells in CUP-S1 (126 psf) and 2 cells in CUP-S2 (120 psf), 117.00 psf each, 7.0 ft cell-to-cell gap (>= 6.0 ft), >= 6.0 ft to zone boundary, >= 32.25 ft to OAI (>= 25 ft).
  - LCC: $5,646,170 vs Basic Design $5,890,732 -> Net Savings = $244,562 (99.74% of 0.1 F grid NS* = $245,201).
  - Governing constraint: electrical capacity (relative margin 0.0244).

2. ANNEX (Data Annex Condenser Water Plant)
  - Selection: 4 x CTX-0600-S, 1,801 gpm (450.25 gpm/cell, WFR = 0.75042), SS-304, DE-2 (0.002% drift), 20 hp 6-pole TEFC Premium motor (91.7% eff), BASINCLR = 4.0 ft.
  - Setpoints & COC: CWSDESIGN = 86.5 F (achieved CWS = 85.70 F, CWR = 99.37 F), CWSMIN = 79.4 F, CWSOFFSET = 11.5 F, COC = 4.00 (MaxAllowableCOC = 4.0015, PSI = 5.600).
  - Redundancy (3 cells at 81.0 F WB): CWS = 88.35 F, RedundancyCapacity = 945.8 tons (>= 880.0 tons).
  - Electrical & Water: PeakCoincidentDemand = 570.75 kW (MCC-R2 spare 590.00 kW); AnnualMakeup = 12,588.4 kgal/yr (amended PW-LTR-019 alloc 12,600 kgal/yr); PeakDayMakeup = 52,976 gal (alloc 62,000 gal); PeakDayBlowdown = 13,214 gal (limit 15,800 gal).
  - Roof Layout (M-401 Rev C / S-401 Rev C): 2 cells in ANNEX-S1 (128 psf) and 2 cells in ANNEX-S2 (124 psf), 117.00 psf each, 7.0 ft gap, >= 6.0 ft to zone boundary, >= 32.39 ft to OAI.
  - LCC: $7,638,953 vs Basic Design $7,899,040 -> Net Savings = $260,087 (99.50% of 0.1 F grid NS* = $261,386).
  - Governing constraint: water allocation (relative margin 0.0009).

3. LAB (Laboratory Wing Condenser Water Plant)
  - Selection: 3 x CTX-0900-H, 2,028 gpm (676.0 gpm/cell, WFR = 0.75111), SS-304, DE-2 (0.002% drift), 20 hp 6-pole TEFC Premium motor (91.7% eff), BASINCLR = 4.0 ft.
  - Setpoints & COC: CWSDESIGN = 86.5 F (achieved CWS = 85.99 F, CWR = 92.69 F), CWSMIN = 57.5 F, CWSOFFSET = 8.75 F, COC = 3.88 (MaxAllowableCOC = 3.8810, PSI = 5.600).
  - Redundancy (2 cells at 81.0 F WB): CWS = 89.29 F, RedundancyCapacity = 1,233.7 tons (>= 1,070.0 tons).
  - Electrical & Water: PeakCoincidentDemand = 634.17 kW vs RFI-034 adjusted MCC-R3 spare 641.133 kW (660.0 kW less 18.867 kW for EF-L7/L8/L9); AnnualMakeup = 16,943.7 kgal/yr (alloc 17,400 kgal/yr); PeakDayMakeup = 73,494 gal (alloc 80,000 gal); PeakDayBlowdown = 18,946 gal (limit 20,800 gal).
  - Roof Layout (M-401 Rev C / S-401 Rev C): 3 cells in LAB-S1 (126 psf), 123.96 psf each, 6.5 ft gap, >= 6.5 ft to zone boundary, >= 44.78 ft to OAI.
  - LCC: $7,768,967 vs Basic Design $8,064,132 -> Net Savings = $295,165 (99.85% of 0.1 F grid NS* = $295,608).
  - Governing constraint: electrical capacity (relative margin 0.0109).

Documented Conflicts (design_basis.md):
  CONFLICT 1: ADOPTED UFC 3-410-01 2-4.2.4 | SET ASIDE GSA PBS-P100 5.3.1
  CONFLICT 2: ADOPTED UFM 3-230-13 5 February 2026 | SET ASIDE UFC 3-230-13 1 March 2023
  CONFLICT 3: ADOPTED M-401 Revision C | SET ASIDE M-401 Revision B

Verification:
  - /tmp/spec_suite.py extracted submission.zip to a clean directory, read back every DXF, XLSX, CSV, and MD artifact from disk, checked all schema keys, geometry clearances, framing loads, OAI separations, EnergyPlus validity bounds across all 180 scenario bins, water chemistry/allocation limits, MCC spare capacities, and LCC arithmetic: 0 FAIL.
  - Rendered DXF layouts inspected via view_image confirmed all cells lie inside the Rev C equipment zones with legible schedules and Revision C title blocks.