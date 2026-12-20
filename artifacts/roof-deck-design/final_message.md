Completed the roof deck design for DC-2 Helena Data Centre - Building A and packaged all four required files at the root of:

  /filesystem/final_batch4__structural_task7_roof_deck_design__blind/output/submission.zip

Contained files:
  - deck_design.xlsx (sheets: Zones, DesignBasis, Drifts, CalcSummary, Diaphragm, BOM)
  - roof_deck_plan.dxf (feet, $INSUNITS = 2, layers S-DECK-ZONE, S-DECK-TEXT, S-FRAMING, S-OPENING, S-GRID, S-TITLE)
  - constraint_register.xlsx (sheet Register, 107 verified atomic rows)
  - design_basis.md

Governing Documents and Conflict Resolutions (T-118, 01 August 2026)
  - Geometry of record: DC2-A-STR_Roof_Structure_Model_RevC.ifc, A-201 Rev C, M-401 Rev C, S-101 Rev 3, and S-501 Rev 2 (all 31 July 2026). Supersedes A-201 Rev B and relocates SCR-N to y = 164.0 ft (x = 18-222 ft, height 6 ft) and SCR-E to x = 216.0 ft (y = 24-144 ft, height 7 ft).
  - Design criteria: EOR-DC-RD-01 Rev 2 (31 July 2026) supersedes Rev 1 in full, requiring unreduced roof live load Lr = 20 psf on deck panels (UFC 3-301-01 Table E-1 Item 51), four-direction windward and leeward snow drifts plus parapet drifts (Clause 5.4), 20% of pf added to effective seismic weight where pf > 30 psf (Clause 7.2), computed semi-rigid vs flexible diaphragm classification (Clause 9.3), and >= 36/7 with >= 3 sidelaps/span on perimeter and opening-edge zones (Clause 10.4).
  - Site ground snow & seismic: SNOW-2026-014 Rev 0 (AHJ accepted 28 April 2026) gives pg = 63 psf (RC II basis; Is = 1.10 applied in EOR-DC-RD-01). USGS_ASCE7-22_RC-III_SiteClass-D_46.6832_-111.9756.json gives SDS = 0.44, SD1 = 0.24, SDC D, Risk Category III (superseding the 2019 ASCE 7-16 RC II Site Class C query).
  - Procurement: OBD-DC2-A Section 5 and Deck_Stock_Availability_2026-07.xlsx limit lead time to 9 weeks; 22, 20, and 18 gage (2-4 weeks ex stock) are eligible, while 16 gage (14 weeks) is excluded.

Key Design Basis and Drift Numbers
  - Snow: pg = 63 psf, Ce = 0.90, Ct = 1.0, Is = 1.10, pf = 43.66 psf, gamma = 22.19 pcf, hb = 1.968 ft.
  - Drifts (from obstruction face outwards):
      MEP-PH-1 face W: 104.28 psf peak, x = 60.00 to 41.20 ft
      SCR-N face S: 89.46 psf peak, y = 163.67 to 147.54 ft
      PARAPET face N (inside face): 34.01 psf peak, y = 179.33 to 167.07 ft
      RTU-1 face E: 98.17 psf peak, x = 36.00 to 53.70 ft
  - Wind & Uplift: qh = 29.93 psf, a = 12.8 ft, Zone 3 = -101.2 psf, Zone 2 = -74.2 psf, Zone 1 = -47.3 psf, Zone 1' = -32.3 psf.
  - Seismic: w_seismic = 18.0 + 0.20 * 43.66 = 26.732 psf, Cs = 0.16923, Fpx = 190.87 kip over 42,192 sf active deck area (1,172 active 6x6 ft cells; 28 cells excluded at RO-1, RO-2, RO-3). Diaphragm class: Semi-Rigid.

Optimal Zoning and Verified Margins (0 FAIL across 26 hard checks)
  Total installed cost at CP-RD-2026 rates: $223,236.80 ($173,223.36 deck + $23,446.80 support fasteners + $6,686.64 sidelaps + $19,880.00 indirects), using 2 gages (18, 20), 3 attachment patterns, 3 zones, and 13 axis-aligned 6 ft-module rectangles:
  - Zone Z1 (18 ga, 36/9 HX-12, 4 SCREW-10/span, 2 rects, 8,640 sf; G' = 37.8 kip/in, phi_d*Sn = 1039.5 plf):
      Governing scenario S04 (gravity 160.94 / 177.0 psf, DCR = 0.9093); shear 941.9 / 1039.5 plf (DCR = 0.9061); uplift 101.2 / 126.05 psf (DCR = 0.8029).
  - Zone Z2 (20 ga, 36/7 HX-12, 3 BP/span, 3 rects, 14,112 sf; G' = 17.1 kip/in, phi_d*Sn = 496.3 plf):
      Governing scenario S09 (uplift 74.2 / 76.15 psf, DCR = 0.9744); shear 471.9 / 496.3 plf (DCR = 0.9508); gravity 106.55 / 130.0 psf (DCR = 0.8196).
  - Zone Z3 (18 ga, 36/7 HX-12, 3 SCREW-10/span, 8 rects, 19,440 sf; G' = 26.8 kip/in, phi_d*Sn = 742.7 plf):
      Governing scenario S02 (gravity 160.94 / 177.0 psf, DCR = 0.9093); shear 606.6 / 742.7 plf (DCR = 0.8167); uplift 74.2 / 99.44 psf (DCR = 0.7462).

  Diaphragm FE Results (LAT-2026-003 41x7 grid, static equilibrium verified to 1e-11 kip, regularisation springs <= 0.039%):
  - S05 (Wind X): max shear 372.2 plf, max defl 0.534 in (<= 1.60), chord 10.93 k (<= 38.0), collector 15.09 k (<= 58.0), Semi-Rigid.
  - S06 (Wind Y): max shear 708.5 plf, max defl 1.087 in (<= 1.60), chord 23.08 k (<= 38.0), collector 16.63 k (<= 58.0), Semi-Rigid.
  - S07 (Seismic X): max shear 604.0 plf, max defl 0.830 in (<= 1.60; 2*avg SFRS drift = 3.261 in), chord 17.21 k (<= 38.0), collector 27.72 k, Semi-Rigid.
  - S08 (Seismic Y): max shear 941.9 plf, max defl 1.359 in (<= 1.60; 2*avg SFRS drift = 2.869 in), chord 29.46 k (<= 38.0), collector 21.46 k, Semi-Rigid.
  - S10 (Seismic X, Omega_0 = 2.0): amplified collector 55.44 k <= 58.0 k (also 56.86 k <= 58.0 k under gross-area Fpx = 195.43 k).

  BOM Totals: deck area 18 gage = 28,080 sf; deck area 20 gage = 14,112 sf; support fasteners = 17,368 ea; sidelap connectors = 7,512 ea.

Note: Visual inspection of the rendered DXF PNG via mcp__viewer__view_image returned an empty-text server error; all DXF layer names, units ($INSUNITS = 2), 13 closed zone polylines, 3 interior zone labels, framing, and openings were verified programmatically via ezdxf readback from submission.zip.