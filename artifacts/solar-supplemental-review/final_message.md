Issued the superseding supplemental review memo of record for Bramwick Commons Solar (1.8 MW AC, Feeder ALN-214) as of 07/14/2025 at:
/filesystem/Bramwick_Commons_Screen_Memo.docx

Verification summary:
- /tmp/spec_suite.py: 12 PASS, 0 FAIL
- Accessibility check (word_v2_check_accessibility): PASSED (0 errors, 0 warnings)
- Rendered page layout visually verified via LibreOffice PDF export and view_image

Key Determinations and Governing Bases

1. Prior Memo Status: SUPERSEDED
   - IS-BRAM-2025-06-25 Rev v1 (06/25/2025, /filesystem/Studies/Bramwick_Commons_Screening_Memo_v1.docx), signed by Priya Ranganathan and countersigned by Meera Vellanki, is superseded under SRP-3 Rev 3 §4 and §6 and Regulatory Affairs Tasking Memo RA-2025-07-01 §3.9.
   - Defects in Rev v1: (a) applied the prohibited overnight minimum of 1.1 MW (1,100 kW at 03/23/2025 03:45, a single-interval -2,782 kW dip) in violation of SRP-3 Rev 3 §4; (b) stated an erroneous 60-minute interval cadence instead of the required and actual 15-minute cadence; (c) cited an erroneous data window (06/24/2024 - 06/24/2025) instead of the most recent complete 12 calendar months (07/01/2024 - 06/30/2025); (d) omitted ordered Screens A, B, C, and E required by SRP-3 Rev 3 §3; and (e) omitted a PXA application identifier (SRP-3 Rev 3 §6(a)) while referencing a "PXA record" absent from the 07/14/2025 queue exports.
   - Required file action: Flag /filesystem/Studies/Bramwick_Commons_Screening_Memo_v1.docx in the record as superseded and add a cover cross-reference to IS-BRAM-2025-06-25 Rev v2 (07/14/2025).

2. Screen D (100%-of-Minimum-Load Screen for Solar): PASS (Reverses Rev v1 FAILED)
   - Source: /filesystem/Studies/ALN-214_AMI_Interval_Load_Export.xlsx (Feeder ALN-214, AMI standing export, 15-minute cadence, kW).
   - Data window: 07/01/2024 00:00 through 06/30/2025 23:45 (35,040 continuous 15-minute intervals across 12 complete calendar months; 0 missing timestamps, 0 nulls).
   - Daytime window (10:00 - 16:00 local clock time per SRP-3 Rev 3 §4): 8,760 intervals (start times 10:00 - 15:45 inclusive; 9,125 intervals if 16:00 is included, yielding the identical minimum).
   - Exclusions: 0 intervals excluded (no documented feeder outage, load transfer, or planned switching on file for ALN-214).
   - Daytime-window minimum load: 2,400 kW (2.40 MW) on 02/12/2025 at 11:30 (sensitivity: even if that single-interval dip between 3,575 kW and 3,689 kW were excluded upon field log review, the next-lowest daytime interval is 2,418 kW / 2.418 MW on 01/25/2025 at 10:00).
   - Comparison: 1.80 MW (1,800 kW) requested <= 2.40 MW (2,400 kW) daytime minimum load; margin = +0.60 MW (+600 kW); DCR = 0.750 (75.0%).

3. Ordered Screens A, B, C, and E (SRP-3 Rev 3 §3, §5): INCONCLUSIVE ON 07/14/2025 RECORD
   - Screen A (Aggregate DER Penetration): INCONCLUSIVE. Queue/2025-07-14_Active_Queue_Report.xlsx shows 0 MW queued on ALN-214 (380 active rows checked; Bramwick Commons is absent), and Planning/Hosting_Capacity_Map_Export_2024-05-15.xlsx (HCM-2024-Q2 Rev 1, Last Study Date 12/2023) reports 4.9 MW published available capacity on ALN-214 (1.8 MW <= 4.9 MW; 3.1 MW indicative headroom). However, DIS-01 Rev 4 defines no numeric feeder penetration threshold, and neither Screening/Existing_DER_Register_Extract.xlsx nor Queue/2025-07-14_On_Hold_Queue_Report.xlsx contains a Feeder column to verify existing plus on-hold DER on ALN-214.
   - Screen B (Voltage Regulation and Flicker): INCONCLUSIVE. HCM-2024-Q2 lists Last Study Date 12/2023 (within 24 months of 07/14/2025), but the 12/2023 ALN-214 planning study report, conductor/transformer impedance data (SRP-3 §5(b)), and applicant SLD/inverter specs (§5(e)) are absent from DER Program records.
   - Screen C (Short-Circuit Contribution): INCONCLUSIVE. Feeder protective-device interrupting ratings (87.5% check), DPS-07 Rev 2 coordination margins, and applicant SLD/fault-current data are absent from 07/14/2025 records.
   - Screen E (Reverse Power Flow at Substation): INCONCLUSIVE — ROUTE TO STUDY. No Larkspur Ridge substation transformer certified reverse-power capability rating or confirmation of substation reverse-power protective settings exists in 07/14/2025 records; per SRP-3 Rev 3 §3, absence of confirmed reverse-power protective settings routes the application to study.

4. Overall Disposition and Administrative Hold
   - Technical / Procedural Disposition (SRP-3 Rev 3 §2, §3, §6(d)): ADVANCE TO STUDY AGREEMENT (NOT advance without study agreement). Under SRP-3 Rev 3 §2, inconclusive supplemental screens require advancing to a study agreement rather than passing or failing; Screen E independently routes to study; and DIS-01 Rev 4 §3 Table 3-1 places 1.8 MW Medium-scale (1 MW - 5 MW, Category 3) applications on the Initial screening + system impact study path (subject to DPS-07 Rev 2 §4.2 utility-owned POI recloser, TCS-02 §5 utility-owned RTU and live SCADA telemetry prior to PTO, and CEL-2025-Q2 equipment verification).
   - External Transmittal HOLD (RA-2025-07-01 §5; Tariff §12.3; SRP-3 Rev 3 §5(d)-(e), §6(a)): HOLD external release of any Study Agreement package to Bramwick Commons Solar LLC until Interconnection Studies: (a) confirms or assigns a formal PXA-YYYY-NNNN application ID and queue date in ICQ (neither Bramwick Commons Solar nor ALN-214 appears in the 07/14/2025 Active Queue, On-Hold Queue, SIS Backlog, Abnormality Hold, or Standards Conflict Hold files; HCM-2024-Q2 references only a pre-application dialogue), and (b) obtains and logs the §5(d)-(e) application submittals (SLD, inverter/PCS models checked against CEL-2025-Q2, and fault-current data). Approval/countersignature authority rests solely with Manager, Interconnection Studies (Meera Vellanki).

Governing Sources Cited
- /filesystem/Studies/Bramwick_Commons_Screening_Memo_v1.docx (IS-BRAM-2025-06-25 Rev v1, 06/25/2025)
- /filesystem/Studies/ALN-214_AMI_Interval_Load_Export.xlsx (AMI Interval Load, 07/01/2024 - 06/30/2025)
- /filesystem/Standards/SRP-3_Rev3_Supplemental_Review_Procedure.pdf (effective 02/10/2025)
- /filesystem/Standards/DIS-01_Rev4_DER_Interconnection_Standard.pdf (effective 03/01/2024)
- /filesystem/Standards/DPS-07_Rev2_Distribution_Protection_Standard.pdf (effective 09/15/2023)
- /filesystem/Standards/TCS-02_Telemetry_Comms_Standard.pdf (Rev 1, effective 06/01/2021)
- /filesystem/Standards/CEL-2025-Q2_Certified_Equipment_List.xlsx (published 04/30/2025)
- /filesystem/Standards/Tariff_Excerpt_S12_Interconnection.pdf (APUC Vol. III §12, effective 03/01/2024)
- /filesystem/Correspondence/2025-07-01_RegAffairs_Tasking_Memo.docx (RA-2025-07-01, 07/01/2025)
- /filesystem/Planning/Hosting_Capacity_Map_Export_2024-05-15.xlsx (HCM-2024-Q2 Rev 1, 05/15/2024)
- /filesystem/Queue/2025-07-14_Active_Queue_Report.xlsx and /filesystem/Queue/2025-07-14_On_Hold_Queue_Report.xlsx (07/14/2025)
- /filesystem/Screening/Existing_DER_Register_Extract.xlsx, /filesystem/Screening/Abnormality_Hold_List.xlsx, /filesystem/Screening/Standards_Conflict_Hold_List.xlsx, and /filesystem/Studies/SIS_Backlog_Status_2025-07.xlsx (07/14/2025)