Deliverable written and verified at:
/filesystem/final_batch4__structural_task6_seismic_diaphragm_shear__blind/output/submission.zip (38,634 bytes, containing design_record.json, diaphragm_plan.dxf, seismic_calculations.xlsx, constraint_register.xlsx, and design_basis.md at the archive root).

1. Design Format, SFRS, and Seismic Basis
- Design format: LRFD (Strength Design throughout; SDC-02 Rev 2 Sec 9).
- Risk Category & Site: Risk Category III (Ie = 1.25; OBD-CDDC-B Rev 4 Sec 1.4, SDC-02 Rev 2 Sec 2), Site Class D (Vs,100 = 905 ft/s; GEO-2026-071 Sec 4), SDS = 0.44, SD1 = 0.24, SDC D (USGS ASCE 7-22 RC III Site Class D JSON).
- SFRS: intermediate_precast (Bearing Wall System A.6, UFC 3-301-01 Table 3-1 / ASCE 7-22 Table 12.2-1): R = 4.0, Cd = 4.0, tabulated Omega0 = 2.5 reduced to Omega0 = 2.0 for collectors/connections per Footnote b (flexible bare steel deck diaphragm per ASCE 7-22 Sec 12.3.1.1). Structural height hn = 28 ft <= 40 ft limit in SDC D. ordinary_precast is NP in SDC D; special_precast ($333,720 detailing premium alone + JC3) violates the $395,000 cap.
- Weights & Base Shear: W_base = 2,270.50 kips (784.0 kips net roof 39,200 sq ft @ 20 psf + 45.0 kips Phase 1 RTUs + 1,441.50 kips tributary walls using wall_trib_height_ft = 31^2/(2*28) = 17.1607 ft per SDC-02 Sec 6 and FEMA P-2192-V1 Sec 7.6.1 Step 1); W_future = 2,286.50 kips (+16.0 kips RTU-7F/8F). Ta = 0.2435 s, Cs = 0.1375 governs, V_base = 312.19 kips, V_future = 314.39 kips, rho = 1.0 (ASCE 7-22 Sec 12.3.4.2(b)).

2. As-Built Geometry & Conflicts Resolved
- Erected geometry governs per RFI-041 (CLOSED 2026-08-10), ERL-2026-08, PCS-014 Rev B, CDDC-SV-2026-041, and ScanB_2026-08-07_interior.ply (registered to building grid, max control-point error 0.0044 ft):
  - South wall: D-3 widened to 15.5 ft (78.0..93.5), pier S-P4 shifted to 93.5..109.5 (16.0 ft), D-4 at 109.5..123.5 (14.0 ft), pier S-P5 closed to 14.5 ft (123.5..138.0).
  - North wall: L-2 spandrel widened/shifted to 16.0 ft (154.0..170.0, Z = 14..24 ft, solid fraction 18/28).
  - West wall: EY-1 widened to 44.0 ft (66.0..110.0), leaving W-P3 = 70.0 ft (110.0..180.0).
- Superseded records excluded as governing basis: GEO-2019-118 (Parcel 4B, Site Class C), SM-2019-04 (Building A), A-101 Rev 1, USGS ASCE 7-16 / RC II JSONs, and schematic RC II cover block. Wind (WM-2026-09: 184 kips N-S, 138 kips E-W) does not govern over seismic. Traditional ASCE 7-22 Sec 12.10.1/12.10.2 govern per SDC-02 Sec 5 (Sec 12.10.3/12.10.4 excluded).

3. Selected Lateral System Design & Verified Margins
- Diaphragm Method & Envelope: ASCE/SEI 7-22 Sec 12.10.1 & 12.10.2, evaluated as the envelope of flexible, rigid (10^7), and semi-rigid models per DAP-2 and PR-07 (S01-S12 plus 8 held-out sign/orthogonal checks).
  - Base w_px: X = 1,446.79 kips (F_px = 198.93 kips, w_px = 1,105.18 plf over 180 ft span); Y = 1,652.71 kips (F_px = 227.25 kips, w_px = 946.87 plf over 240 ft span).
  - Deck Zones: Z1 = P5 (phi*Sn = 1,101 plf, max demand 968.3 plf, 12.1% margin); Z2, Z4, Z5, Z7, Z8, Z9, Z10, Z12 = P4 (phi*Sn = 852 plf, max 791.1 plf in Z9, 7.1% margin); Z3, Z6, Z11 = P3 (phi*Sn = 663 plf, max 599.0 plf in Z11, 9.7% margin).
  - Semi-rigid top-of-panel deflection (Cd*d/Ie): max 3.636 in <= 4.000 in (erection case S12 with X > 180 ft unfastened per ERC-07 Sec 4, 9.1% margin); permanent max 3.144 in <= 4.000 in (S10, 21.4% margin). Max storey drift = 0.209 in <= 5.04 in.
- Chords, Collectors & Opening Framing: CH-S, CH-N = C2 (L6x4x1/2, phi_c*Pn = 106.8 kips at Lb = 6 ft, demand 56.1 kips); all other 18 lines (CH-W, CH-E, DR-S1..DR-E2, OP-1*..OP-2*) = C1 (L4x4x3/8, phi_c*Pn = 59.1 kips, max demand 38.7 kips on DR-S2 with Omega0 = 2.0).
- Panel Joint Connectors & Base Tie-Downs (Stage A verified to DAP-2 VP-1: k_seg = 1,279.4 kip/in coupled, 769.2 kip/in isolated):
  - All 4 walls use JC0 (isolated cantilevered panel piers, 0 connectors/joint).
  - Base tie-downs: Wall N = BA1 (31.96 <= 33.00 kips, 3.2% margin); Walls S, W, E = BA2 (max 54.07 <= 66.00 kips on S, 18.1% margin).
- Wall Anchorage & Parapet Transfer:
  - Parapet transfer = 316.07 plf; ka = 2.0 (Lf = 240 ft / 180 ft); ASCE 7-22 Sec 12.11.2.1 minimum Fp = 0.2*ka*Ie*Wp = 858.04 plf governs over 0.4*SDS*ka*Ie*Wp = 755.07 plf.
  - Walls S, N: WA1 @ 8 ft (6.864 <= 7.050 kips, 2.6% margin); Walls W, E: WA1 @ 6 ft at joist seats (5.148 <= 7.050 kips, 27.0% margin). Subdiaphragms 30 ft x 30 ft (ratio 1.00 <= 2.5; v_sub = 429.0 plf <= 663 plf).
  - Governing family per wall line (argmax DCR): S = wall_anchorage (0.974), N = wall_anchorage (0.974; BA1 = 0.968), W = base_tie_down (0.758), E = wall_anchorage (0.730).
- Erection Bracing (ERC-07 Sec 2): 12.0 kip capacity @ 20.0 ft max spacing.
- Installed Cost: $324,916.16 <= $395,000.00 capital cap (PROC-114 Rev 2; 17.74% / $70,083.84 below cap).

4. Verification Summary
- /tmp/spec_suite.py executed on extracted submission.zip design_record.json: 0 FAIL across all hard constraints and all 12 load cases S01-S12 (plus 8 held-out combinations).
- constraint_register.xlsx contains 34 active requirement rows (35 rows incl. header) from governing codes and non-superseded project documents.
- diaphragm_plan.dxf rendered and visually inspected via mcp__viewer__view_image; all 7 required layers populated, both E-W and N-S plans legible with zero overlapping text.