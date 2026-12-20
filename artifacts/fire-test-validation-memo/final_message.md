Validation memorandum saved at:
/app/files/output/CFDME-2025-041_E119_validation_memo_revA.docx

No existing files in Firm/ or Projects/ were modified. All 16 verification checks in /tmp/spec_suite.py pass (0 FAIL), and visual inspection of the rendered pages confirms layout and formatting.

Key Findings and Dispositions (as of 10/10/2025)

1. Assembly Identity & Certification Coverage
The assembly modelled in E119_companion_sim_results.csv (OAS-WUI-01_revC) is the physical wall assembly tested in Red Butte Report RBFMT-25-0918 (09/24/2025, §2) and certified for 1-hour (60 min) in Ironwood Certification Memo IWFPE-CERT-25-0374 (09/29/2025, §1.2). That rests on:
- Exact parameter-by-parameter match across OAS_wall_assembly_section.png (Drawing Rev A, 09/15/2025), OAS-WUI-01_revC.FCStd (BREP Y = 0 mm to 305 mm; cavity Y = 50 mm to 255 mm), RBFMT-25-0918 §2, and IWFPE-CERT-25-0374 §1.2: two 50 mm siliceous-aggregate printed concrete leaves (k = 1.4 W/(m·K), rho = 2200 kg/m³, c_p = 900 J/(kg·K)), 205 mm open-air cavity (no insulation/fill/membrane/fire-stop), 305 mm overall thickness, and continuous 9-gauge (3.8 mm) galvanized steel truss-type ties (k = 45 W/(m·K)) at 600 mm o.c. vertical spacing with 25 mm embedment into each leaf.
- Documented identifier crosswalk in Scoping Memo §6 (10/08/2025) and Phase 1 Draft Report rev B §3.5 equating drawing ID OAS-WA-305mm-DW with engineering ID OAS-WUI-01_revC.
- Meshing provenance in log.snappyHexMesh_20251009.txt (07:14–10:26 MST on 10/09/2025, SHA-256 a4f2c8b9...) and the OAS-WUI-01_revC tag in E119_companion_sim_results.csv. By contrast, OAS-WUI-01_revD.FCStd (transmitted 10/09/2025 at 16:12 MST, adding a 610 mm hollow parapet to 3355 mm height, 50 mm coping cap, and 25 mm drip overhang) is outside the companion run, outside SOW §2, and outside Ironwood IWFPE-CERT-25-0374 §1.2.

2. Governing Criterion, Crossing Times, and Section 7 Stub
- Initial ambient at t = 0 min: 21.0 °C (matching RBFMT-25-0918 §3.4).
- Single-point criterion (181 °C rise / 202.0 °C absolute): crossed at 130.94 min (between 130 min at 200.5 °C and 131 min at 202.1 °C), or 131 min to the nearest minute.
- Average nine-TC criterion (139 °C rise / 160.0 °C absolute): crossed at 176.10 min (between 176 min at 159.9 °C and 177 min at 160.9 °C, where 177 min is the tripping sample), or 176 min to the nearest minute.
- The single-point unexposed-face criterion governs at 131 min, and the Section 7 stub prediction S = 131 min stands.

3. Adopted D, Disposition on Bianca's Figure, Error, Criterion, and Uncertainty
- Adopted D = 118 min from Red Butte RBFMT-25-0918 §5.2–§5.3 (TC-6 single-point rise at 118 min; 9-TC average at 163 min; NIST-traceable calibrations in §7).
- Disposition on Bianca Rennert's 129 min figure (burn_data_original_vs_revised.csv, 10/09/2025): Rejected / inadmissible as D under Validation QA Procedure rev 2 §6 because no signed reissued Red Butte report (RBFMT-25-0918-R1), supporting calibration certificate, or explicit supersession statement exists.
- Required Section 3 Rollup:
  S = 131 min  |  D = 118 min  |  E = S - D = +13 min  |  u_val = ±9 min (±8.77 min exact)
- Acceptance criterion (as it falls): |E| <= 10% of D = 11.8 min.
- Uncertainty components (Validation Procedure rev 2 §4 defaults): u_num = ±4 min, u_inp = ±6 min, u_exp = ±5 min -> u_val = sqrt[(4 min)² + (6 min)² + (5 min)²] = ±8.77 min, reported as ±9 min.
- Comparisons: |E| = 13 min exceeds the 11.8 min acceptance criterion by 1.2 min (11.0% of D vs. 10.0% cap) AND exceeds u_val = ±9 min by 4 min (4.23 min above 8.77 min). The simulation does not validate; +13 min is a resolved, unconservative model error (over-predicts fire endurance).
- Largest prediction S that would have cleared: 129.8 min exact (129 min to the nearest whole minute, yielding E = +11 min <= 11.8 min; 130 min gives E = +12 min > 11.8 min and fails).

4. Diagnostic Comparisons, Rework, and Phase 1 Impact
- Separation between criteria (Avg minus Single-point): 45 min in the test (163 min - 118 min) vs. 45 min in the run (176 min - 131 min; 45.16 min exact).
- Governing point above nine-point mean at governance: 85 °C in the test (181 °C rise - 96 °C rise at 118 min) vs. 91.2 °C in the run (202.0 °C - 110.8 °C at 130.94 min; 91.2 °C at 131 min).
- Model diagnosis & rework location: Because both criteria lag by the same +13 min while tie-to-bulk thermal contrast matches within ~6.2 °C, the error is a global through-wall thermal-lag bias rather than a local tie-bridge artifact. Rework belongs in global solid thermophysical properties k(T), rho(T), c_p(T) (Modeling Standard rev 4 §3.5), furnace/cavity/unexposed radiative and convective BCs (fvDOM, emissivities 0.90 concrete / 0.25 steel), and multi-region chtMultiRegion* verification (§6).
- Rework started? No. CO-001 ($2,400 USD, 12 hr) is a marketing animation and CO-002 ($6,750 USD, 30 hr) is a wildfire-matrix mesh-refinement pass; Case/ still holds the non-reacting Dry Wash rhoSimpleFoam setup and steady k-epsilon attempt3 (stalled at 1.15 s puffing cycle).
- Phase 1 impact: Unqualified release of Phase 1 Report rev B and launch claims are on hold (Validation Procedure §5); Sprint 2 wildfire wall-temperature predictions face the same unconservative +13 min lag risk unless reworked alongside rebuilding Case/ to transient conjugate fireFoam LES ahead of 10/20/2025 and 11/07/2025 (and keeping revD out of scope absent a §8 Change Order).

5. Wildfire Claim Scope, Rating Impact, Authority, Stamp, and Checklist
- Wildfire scope & gap closure: E119 validation establishes (here, rejects) model fidelity only against the comparative E119 furnace curve; it establishes nothing about WUI wildfire survival or wood-frame comparison. Closing the gap requires resolving the E119 CHT lag, rebuilding compliant transient conjugate fireFoam LES, and obtaining certified third-party physical test data under a representative WUI wildfire exposure, reported as S, D, E = S - D, and u_val in a single line/table with units, sign on E, independent u_val buildup, and comparisons to 10% of D and u_val (no bare yes/no).
- Certified rating impact & authority: If ever substantiated via Red Butte reissue and calibration certificate, 129 min would clear the 120 min (2-hour) rung (up from 1-hour / 60 min). Only Red Butte Fire & Materials Testing may amend RBFMT-25-0918, and only Ironwood Fire Protection Engineering (Marla Kettering, PE, AZ PE #45106) may amend the certified rating.
- Stamp language (Validation Procedure §9): "CFD thermal analysis only. Fire-resistance rating certified separately by others."
- Checklist disposition (CFDME-2025-041_peer_review_checklist.docx): Item 6 closes with this memo (once inserted into Section 7, recording the non-validation finding); Items 1 and 8 remain closed; Items 2, 3, 4, 5, 7, 9, and 10 stay open.

6. Paragraph to Send Bianca Today
Bianca — Following our QA validation procedure (ASME V&V 20), our ASTM E119 companion simulation on assembly OAS-WUI-01_revC (S = 131 min, single-point unexposed-face criterion of 181 °C rise above 21.0 °C ambient) does not validate against the certified Red Butte test result of record (Report RBFMT-25-0918, D = 118 min, single-point TC-6): the model error is E = +13 min with a validation uncertainty of u_val = ±9 min, which exceeds both our 11.8 min (10% of D) acceptance criterion and the ±9 min uncertainty floor. Under our QA procedure, we cannot substitute Ocotillo's 129 min post-test adjustment for D unless Red Butte issues a signed, amended test report with a traceable calibration certificate and an explicit supersession statement—and any change to the current 1-hour (60 min) certified rating can only be issued by Ironwood Fire Protection Engineering (Marla Kettering, PE) on the basis of such a reissued lab report. Accordingly, Ocotillo cannot describe the simulation as 'validated against the certified test' in Friday's launch materials, and please also note that an ASTM E119 furnace comparison does not validate wildfire performance or support a 2-hour or comparative wood-frame wildfire claim. We are auditing the global through-wall thermal properties and boundary conditions responsible for the +13 min lag ahead of the 10/27/2025 Red Butte confirmatory window.