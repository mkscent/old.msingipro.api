# Kenya regulatory, curriculum and assessment requirements for a school management system (state as of Nov 2026)

Research date: 2026-11-15. Sources are mostly Kenyan news outlets. Official PDFs from KNEC, KICD and ODPC were often unreachable: one was a binary PDF that could not be extracted, and some sites returned 403 errors. Each item says whether it is confirmed by a source or inferred.

## 1. CBC/CBE structure in 2026, Senior School pathways and the 8-4-4 phase-out

### Takeaway
CBE now runs PP1–PP2, Grades 1–6, Junior School (Grades 7–9) and Senior School (Grades 10–12). The first Grade 10 cohort, about 1.13M learners, started in January 2026. Senior school has 3 pathways (STEM, Social Sciences, Arts & Sports Science). Each learner takes 7 subjects: 4 compulsory and 3 electives. 8-4-4 is in its final years. The last KCSE is in 2027, taken by today's Form 3 class (Form 4 in 2027), with no resit after that. An SMS must run both CBE and 8-4-4 (Form 3/4 with KCSE A–E grading) side by side through end-2027.

### Cited Findings
- Senior School is Grades 10–12 with three pathways: STEM, Social Sciences, and Arts & Sports Science. Each school offers its own subject clusters — [People Daily](https://peopledaily.digital/news/explainer-what-awaits-kenyas-first-grade-10-learners-in-2026); [Nation](https://nation.africa/kenya/news/education/senior-school-guidelines-and-selection-pathways-released--5073994)
- Senior school principals log in with the institution's **UIC (Unique Identification Code)** credentials. They declare Grade 10 capacity and select subject combinations for **at least two pathways**. STEM is compulsory to offer, and **each subject combination needs at least 15 learners**. Schools register their offerings with the Sub-County Director of Education — [Eastleigh Voice](https://eastleighvoice.co.ke/grade%209/91610/education-ministry-sets-new-guidelines-for-grade-10-students-academic-pathways); [Educationnews](https://educationnews.co.ke/?p=525883)
- Compulsory Grade 10 subjects are English, Kiswahili *or* Kenyan Sign Language, Mathematics, and Community Service Learning. Mathematics comes as **Core Mathematics** (STEM) or **Essential Mathematics** (others). All learners also take PE, ICT skills, and the Pastoral Programme of Instruction. Total load is **7 subjects = 4 compulsory + 3 electives**. Senior school lasts 3 years, for ages 16–18. About 1.13M learners started Grade 10 (article dated 22 Jan 2026). Grade 12 curriculum designs were not yet released. Reports use an 8-point scale per learning area — [Nation explainer](https://beta.nation.co.ke/kenya/news/education/explainer-how-senior-school-works-5334276)
- New rules let non-STEM Grade 10 learners add a Mathematics option — [Nation](https://beta.nation.co.ke/kenya/news/education/new-rules-now-allow-grade-10-learners-not-pursuing-stem-pathway-to-add-maths-option-5148128)
- Grade 10 placement results came out in Dec 2025 for KJSEA candidates — [The Star](https://www.the-star.co.ke/news/2025-12-20-explainer-how-to-access-grade-10-placement-results)
- In 2026, Grade 9 learners selected pathways and schools between about Aug 24 and Sep 11, ahead of joining Grade 10 in Jan 2027 (one report; not checked against a KNEC circular) — [web search summary of Kenya Times/Educationnews coverage](https://thekenyatimes.com/education/knec-issues-grade-10-subject-selection-rules-all-schools-must-follow/)
- KNEC opened **Grade 10 learner registration on the CBA portal** with a 30 July (2026) deadline — [People Daily](https://peopledaily.digital/news/knec-kicks-off-grade-10-learner-registration-on-cba-portal-sets-july-30-deadline)
- **8-4-4 phase-out:** 1,049,276 candidates registered for the 2026 KCSE, against 995,860 sitting in 2025. Registration ran from 16 Feb to 31 Mar 2026 with no extensions. Candidates can register as full or partial repeaters, and full repeaters need at least 7 subjects. Today's Form Three cohort sits KCSE in **2027**, and there will be no KCSE under 8-4-4 after 2027. A **KCSE Qualifying Test** was set for Sept 2026, for 2027 candidates who lack KCPE certificates — [Standard](https://www.standardmedia.co.ke/education/article/2001551672/knec-call-for-kcse-candidates-as-curtain-falls-on-8-4-4-education-system); [Standard](https://www.standardmedia.co.ke/business/education/article/2001542707/knec-opens-kcse-registration-for-8-4-4-candidates)
- The final 8-4-4 cohort has no resit fallback — [Standard](https://www.standardmedia.co.ke/sports/amp/education/2001540978/no-exam-retake-its-do-or-die-for-form-three-class-as-8-4-4-ends); one report says KNEC allows resits until 2027 — [Eastleigh Voice](https://eastleighvoice.co.ke/kcse%20exams/201926/knec-gives-kenyans-until-2027-to-resit-kcse-exams-before-end-of-8-4-4-system)
- Public senior schools are now grouped into **clusters C1 (former national), C2 (extra-county), C3 (county), C4 (day)** — [Citizen](https://citizen.digital/article/govt-scraps-school-categories-as-senior-secondary-fees-set-at-ksh53000)

### Inferences
- Secondary schools in 2026–2027 hold Grade 10 (CBE) and, in 2026, Forms 3–4 (8-4-4) at the same time. In 2027 only Form 4 remains, alongside Grades 10–11. The SMS needs grading schemes per curriculum and per class level, not one per school.
- The data model needs: pathway, subject combination (school-defined, from the KICD list), Core vs Essential Mathematics, a 15-learner minimum per combination for validation and alerts, and school cluster (C1–C4).
- The school UIC is a key institutional identifier for KNEC/MoE portals and should be stored on the tenant/school.

### Gaps
- No official KICD list of Senior School subject codes or combination codes was retrieved, so the subject catalogue must be sourced from KICD directly.
- The Grade 12 national summative assessment (name, format, timing in 2028) is not yet defined in sources.
- The exact 2026 pathway-selection window (for the Jan 2027 intake) was not confirmed against an official circular (Kenya Times returned 403).

## 2. Assessment and grading (CBC levels, SBA, KPSEA, KJSEA, CBA portal, KCSE, report cards)

### Takeaway
CBE uses four performance bands: EE, ME, AE, BE. From Junior School (KJSEA) upward each band splits into two, giving 8 levels **EE1=8, EE2=7, ME1=6, ME2=5, AE1=4, AE2=3, BE1=2, BE2=1**. KJSEA covers 9 learning areas, for a maximum of 72 points, with no aggregate ranking or school mean score. KJSEA placement weights are KPSEA 20%, SBA (Grade 7–8) 20% and KJSEA 60%. Schools upload SBA scores and project scores to the **KNEC CBA portal (cba.knec.ac.ke)** against fixed deadlines.

### Cited Findings
- The 8-level KJSEA scale has 4 bands, each split in two: EE1 (8 points), EE2 (7), ME1 (6), ME2 (5), AE1 (4), AE2 (3), BE1 (2), BE2 (1). Point 8 is best and point 1 is lowest. There are 9 learning areas at up to 8 points each, for a **72-point total**. Inputs are the KPSEA report, Grade 7 SBA, three Grade 9 projects and the November summative assessment — [Citizen Digital](https://www.citizen.digital/article/2025-kjsea-knec-explains-how-learners-results-were-calculated-n374345)
- Band percentage ranges: **EE 75–100%, ME 41–74%, AE 21–40%, BE 0–20%**. Weights are **KPSEA 20% + SBA (Grades 7 & 8) 20% + KJSEA 60%**. Exact percentage marks are not released. Results are not ranked — [Kenyans.co.ke](https://www.kenyans.co.ke/news/118977-knec-releases-2025-kjsea-results-grades-candidates-new-point-system); same bands in [Uni2study](https://www.uni2study.com/articles/kjsea-results-kenya-senior-school-placement)
- KJSEA provides no aggregate score, overall total for ranking, or school mean score. KNEC warned schools against producing "fake KJSEA analysis" — [Citizen](https://citizen.digital/article/knec-warns-against-fake-kjsea-analysis-by-schools-n374472); [Capital FM](https://www.capitalfm.co.ke/news/2025/12/kjsea-2025-grading-explained-what-parents-must-know/)
- Reports conflict on the count of learning areas: one says 12 assessed but 9 ranked, Citizen cites 8 or 9 — [Eastleigh Voice](https://eastleighvoice.co.ke/grading%20system/254373/explainer-how-kjsea-2025-results-determine-senior-school-pathways)
- KJSEA results are available at kjsea.knec.ac.ke (assessment number plus a registered name) and by SMS — [Money254](https://www.money254.co.ke/post/how-to-check-kjsea-results-2025-info)
- **KPSEA (Grade 6):** 5 subjects, each graded **Performance Level 1–4** (4 = exceeding, 3 = meeting, 2 = approaching, 1 = below). The KPSEA performance report is a soft copy that schools download from the KNEC portal — [Kenyans.co.ke](https://www.kenyans.co.ke/news/96842-how-knec-grades-kpsea-exams-certificates-photo?page=32)
- **CBA portal and SBA deadlines (2026):** KNEC's April 2026 circular opened tools from 4 May 2026, with the **upload deadline for Grades 3, 7 and 8 set at 31 July 2026**. Headteachers log into **cba.knec.ac.ke**. The Grade 7 projects listed are Agriculture, Creative Arts & Sports, and Integrated Science — [Educationnews](https://educationnews.co.ke/?p=512893); [Arena](https://arena.co.ke/?p=22765)
- A later report gives a schedule dated 14 Aug 2026: tools from 28 Sept and an **upload deadline of 23 Oct 2026 for Grades 3, 4, 5, 7, 8 and SNE Foundation** (possibly a second-term/revised schedule; unverified) — [Educationnews](https://educationnews.co.ke/?p=526691)
- Grade 4 & 5 project guidelines set a **29 May 2026** deadline, and KNEC warned of penalties for schools that miss SBA uploads — [Educationnews](https://educationnews.co.ke/?p=506306); [Arena](https://arena.co.ke/?p=23083)
- Principals had to **verify SBA scores for the Grade 6 (KPSEA) and Grade 9 (KJSEA) candidates of 2026 by 30 July 2026** — [The Star](https://www.the-star.co.ke/news/2026-07-03-knec-verify-kpsea-kjsea-sba-scores-by-july-30); [Eastleigh Voice](https://eastleighvoice.co.ke/education/374921/knec-sets-july-30-deadline-for-school-based-assessment-verification-ahead-of-2026-kpsea-kjsea-exams)
- Senior school: summative assessments will be piloted after the first year of SBA. Reports use achievement levels plus numeric scores on an 8-point scale per learning area — [Nation](https://beta.nation.co.ke/kenya/news/education/explainer-how-senior-school-works-5334276)
- A commercial gradebook vendor describes the CBC Learner Progress Report as having six sections, with Grade 6 SBA weights of SA1 30%, SA2 30% and end-year 40%. **This is not corroborated by any official source** — [OpenEduCat](https://openeducat.org/gradebook/k12/kenya/cbc-assessment/)

### Inferences
- Configurable grading schemes are needed:
  - (a) 4-level rubric EE/ME/AE/BE (also shown as levels 4–1) for PP–Grade 6
  - (b) 8-level EE1–BE2 with points 8–1 for Junior and Senior School
  - (c) KCSE 12-point A–E for the legacy 8-4-4 classes
- Percentage cut-offs within each band (e.g. EE1 vs EE2) are **not confirmed** from any source. Commonly circulated values (EE1 90–100, EE2 75–89, ME1 58–74, ME2 41–57, AE1 31–40, AE2 21–30, BE1 11–20, BE2 1–10) come from training memory and must be checked against KNEC before hard-coding. Make the cut-offs data, not code.
- Since KNEC discourages ranking and mean scores for CBE, ranking and mean-score analytics should be optional, and possibly off by default, for CBE classes.
- The SMS should export SBA and project scores in a form that matches CBA portal entry (per learner by assessment number, per learning area or project), and track deadlines per grade and term. No public CBA portal API was found, so upload is manual or by spreadsheet.
- KJSEA placement composite = 0.2×KPSEA + 0.2×SBA (G7–8) + 0.6×KJSEA. Schools may want a "projected placement" calculation.

### Gaps
- KCSE grading specifics (12-point scale A=12, A-=11, B+=10 … E=1; mean grade from 7 best subjects, with English, Kiswahili and Mathematics compulsory) are well known but were **not re-verified** in this session.
- No official KICD Learner Progress Report / report card template was retrieved.
- The CBA portal file format and bulk-upload template are not documented publicly in the sources found.

## 3. Learner identifiers and government systems (NEMIS → KEMIS, UPI, capitation)

### Takeaway
NEMIS is being replaced by **KEMIS (Kenya Education Management Information System)**. KEMIS was due to go live on **9 Jan 2026** but was still not fully implemented as of Aug–Sep 2026. Capitation for the latest disbursements used "verified field data" rather than KEMIS or NEMIS. The UPI (learner Unique Personal Identifier) remains the key learner ID and is being linked to civil registration and Maisha Namba. No public API for third-party SMS integration with KEMIS or NEMIS was found.

### Cited Findings
- MoE confirmed KEMIS would go live **9 Jan 2026**, replacing NEMIS, which officials called rigid and hard to integrate — [Educationnews](https://educationnews.co.ke/?p=495115); [Citizen](https://citizen.digital/news/govt-rolls-out-kemis-to-replace-nemis-in-push-for-data-driven-education-reform-n363941)
- KEMIS covers primary through university, TVET and parastatals, and gives "every learner a unique, traceable record". Capitation moves from blanket allocations to a needs-based model driven by accurate data (PS Bitok, Aug 2025) — [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001526288/education-ps-bitok-explains-shift-from-nemis-to-kemis)
- Aug 2026: the PS told Parliament that the latest disbursement "didn't use KEMIS because KEMIS is still being finalised… we used the verified data from the field". MPs questioned the legal basis for this — [Citizen](https://citizen.digital/article/education-ps-grilled-over-replacement-of-nemis-in-school-capitation-n389119)
- Sep 2026: budget documents show KEMIS not fully implemented because of funding constraints, while enrolment rose sharply after verification — [Standard "The KEMIS mess", 5 Sep 2026](https://standardmedia.co.ke/business/amp/education/article/2001557009/the-kemis-mess); [Standard](https://www.standardmedia.co.ke/health/education/article/2001556363/mps-questions-accuracy-of-learner-data-used-for-education-capitation)
- **Capitation rates per year:** primary KSh 1,420, junior secondary KSh 15,042, senior secondary KSh 22,244 — [Standard](https://www.standardmedia.co.ke/education/article/2001538018/timely-capitation-boosts-public-schools-reopening)
- **UPI:** under NEMIS, schools entered a birth certificate, ID or Alien number and the system auto-generated a UPI, a unique **6-character** code used throughout the learner's education — [Kenyans.co.ke](https://www.kenyans.co.ke/news/41166-nemis-how-register-track-learners-performance-kenya)
- KEMIS is to be linked to civil registration and Maisha Namba so each child gets a UPI at birth. School heads flagged duplicate birth-certificate numbers, and the PS said a UPI-generating system was being finalised "to remove dependence on birth certificates" — [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001519218/kemis-second-shot-at-fixing-student-data); [Biometric Update](https://www.biometricupdate.com/202505/kenya-to-harmonize-education-sector-data-through-maisha-namba-id-integration)
- Birth-registered UPIs have been issued to newborns since Oct 2023. People without them stay on the old system until it is phased out — [Kenyans.co.ke](https://www.kenyans.co.ke/news/112105-newborns-get-unique-identification-numbers-future-use-death-certificates)
- KNEC uses an **assessment number** per candidate (e.g. for KJSEA results lookup) — [Money254](https://www.money254.co.ke/post/how-to-check-kjsea-results-2025-info)

### Inferences
- The learner record needs: UPI (6-char NEMIS legacy and/or new KEMIS/civil-registration UPI), birth certificate number (may be duplicated, so do not enforce uniqueness), KNEC assessment number per exam, KCSE index number (legacy), and optionally Maisha Namba/ID.
- Accurate enrolment and transfer records drive public-school capitation (KSh 22,244 per senior learner). Reports reconciling SMS enrolment with KEMIS counts, plus transfer in/out logs, are high-value.
- Because KEMIS is unfinished and has no public API, SMS integration should be designed as CSV/Excel exports aligned to KEMIS/NEMIS fields, with an adapter layer for a future API.

### Gaps
- No published KEMIS field specification, bulk-import template or third-party API was found.
- KEMIS status after Sep 2026 is unknown.

## 4. Teacher-related requirements (TSC number, TPAD, professional documents)

### Takeaway
TSC teachers are appraised through **TPAD** on the TSC portal (tpad2.tsc.go.ke) each term. The evidence required includes schemes of work, lesson plans, records of work, learner progress/assessment records and lesson observation records. A revised TPAD with four teaching standards (down from five) was reported for 2026, but the details come from unofficial sources.

### Cited Findings
- The TPAD 2 portal is tpad2.tsc.go.ke. The deputy head view covers pending appraisals, appraisal meetings and **weekly lesson observation**. Teachers capture learner progress records on TPAD 2 — [Educationnewshub](https://educationnewshub.co.ke/?p=13808); [Educationnewshub](https://educationnewshub.co.ke/tsc-how-to-capture-learner-progress-records-on-tpad-2/?amp=1)
- Revised TPAD: **four teaching standards** (from five), the first being "Effective Curriculum Delivery". Teachers must keep lesson plans, schemes of work, records of work, learner progress and assessment records, and lesson observation records through the term — [Educationnewshub](https://educationnewshub.co.ke/?p=802169)
- Term One 2026 TPAD changes push for greater accuracy (specifics not retrieved) — [Educationnews](https://educationnews.co.ke/tpad-term-one-2026-the-observable-changes-teachers-heads-must-notice/embed/)
- TSC upgraded the TPAD platform to strengthen accountability and CBE delivery — [Arena](https://arena.co.ke/?p=23048)
- A professional documents checklist for TPAD 2 lists about 50 evidence documents — [Educationnewshub](https://educationnewshub.co.ke/tsc-tpad-2-online-form-50-mandatory-documents-to-attach-as-evidence-for-teaching-standards/?amp=1)

### Inferences
- The SMS should store the TSC number for TSC-employed staff, and a separate BoM/private employee number for others.
- Producing CBC professional documents (schemes of work, lesson plans, records of work, learner progress records) from the SMS can serve as TPAD evidence. No integration with the TSC portal is possible on current evidence, so exports (PDF) are the realistic path.

### Gaps
- No official TSC circular was retrieved, so the TPAD standards count and 2026 changes are unconfirmed.

## 5. Data Protection Act 2019 and ODPC

### Takeaway
Educational institutions must **register with the ODPC regardless of size**. Processing children's data requires **parent/guardian consent (s.33)**. Breaches must be notified to the ODPC **within 72 hours**, and processors must notify controllers within 48 hours. Penalties reach KSh 5M or 1% of turnover, whichever is lower. The ODPC has an Education Sector Guidance Note (Dec 2023) and a Children's Data Guidance Note (Nov 2025). It has fined several schools for posting pupils' photos without consent.

### Cited Findings
- Registration exemption applies below KSh 5M turnover *and* under 10 employees, **but operating an educational institution requires registration regardless**. Certificates are valid for 24 months — [DLA Piper](https://www.dlapiperdataprotection.com/?c=KE&t=law)
- Breach notification (s.43): controllers notify the DPC **within 72 hours** of awareness. Data subjects must be told within a reasonably practical period. **Processors notify controllers within 48 hours.** All breaches must be recorded — [DLA Piper](https://www.dlapiperdataprotection.com/?c=KE&t=law)
- Cross-border transfers (Part VI) need proof of appropriate safeguards to the DPC and documentation. **Sensitive personal data requires consent to leave Kenya** — [DLA Piper](https://www.dlapiperdataprotection.com/?c=KE&t=law)
- Penalties: up to KSh 5M or 1% of the prior year's turnover, whichever is lower. Other offences carry up to KSh 3M and/or 10 years. Failure to comply with an enforcement notice draws KSh 10,000 per day per breach. DPO is optional, but contact details must be published if appointed — [DLA Piper](https://www.dlapiperdataprotection.com/?c=KE&t=law)
- The ODPC **Guidance Note for the Education Sector** (Dec 2023, published Jan 2024) covers kindergartens, primary, secondary, higher education and e-learning providers, and treats schools as data controllers processing data of vulnerable data subjects — [ODPC PDF](https://www.odpc.go.ke/wp-content/uploads/2024/02/ODPC-Guidance-Note-for-the-Education-Sector.pdf)
- The ODPC adopted a **Guidance Note on Processing Children's Data on 6 Nov 2025**, promoting a risk-based, proportionate approach to age verification — [ODPC PDF](https://www.odpc.go.ke/wp-content/uploads/2025/11/ODPC-%E2%80%93-Guidance-Note-for-Processing-Childrens-Data.pdf); [Digital Policy Alert](https://digitalpolicyalert.org/change/16727-guidance-note-on-the-processing-of-childrens-data)
- **Enforcement:**
  - Roma School (Uthiru) was fined **KSh 4.55M (Sept 2023)** for posting pupils' images on TikTok/social media for marketing without parental consent. A judicial review followed ([2024] KEHC 3927) — [The Star](https://www.the-star.co.ke/news/2023-09-26-school-fined-sh45m-for-using-minors-pictures-without-parental-consent)
  - **Sacred Heart Mukumu Girls** was ordered to pay **KSh 300,000** for breaching **s.33(1)(a)** by sharing a minor's data without parent/guardian consent. The ODPC also recommended prosecution of the BoM for obstruction — [Standard](https://www.standardmedia.co.ke/crime-and-justice/article/2001555903/mukumu-girls-fined-sh300000-for-sharing-minors-photo-without-consent); [Capital FM](https://capitalfm.africa/mukumu-girls-ordered-to-pay-sh300000-over-unlawful-sharing-of-minors-photo/)
  - A further KSh 700,000 school-related determination (4 Feb 2025) was reported, with the school unnamed in the snippet — [search result/ODPC tracker](https://app.notion.com/p/a12419ab41cc4eafb6941857de45b218)

### Inferences
- SMS features needed:
  - per-learner parental consent records (purpose-specific: photos/media, marketing, SMS, third-party sharing) with timestamps and withdrawal
  - consent checks before publishing images or results
  - access control and audit logs
  - breach-incident register with a 72h clock (48h for the vendor as processor)
  - a data processing agreement between vendor (processor) and school (controller)
  - retention/deletion policies
  - data subject access/export
- Vendor hosting outside Kenya needs documented safeguards. Health records (sensitive data) leaving Kenya need consent, so in-Kenya hosting reduces friction.
- The SaaS vendor itself is likely a registrable data processor.

### Gaps
- The Education Sector Guidance Note PDF could not be text-extracted, so its specific rules on CCTV, biometrics, publishing results, retention periods and DPIA triggers are not captured. Read it directly.
- s.33 wording (consent of a parent/guardian, processing in the child's best interests, age verification) was taken from the Mukumu reporting only. The Act text was not fetched from kenyalaw.org.
- Whether Data Protection (General) Regulations 2021 reg. 26 data-localisation, which applies to processing for the "strategic interest" including education, binds private SMS vendors was not verified.

## 6. Basic Education Act 2013 / MoE guidelines (registers, fees, discipline)

### Takeaway
For 2026 the MoE moved public senior schools to cluster-based fee caps. The C1 boarding cap is KSh 53,554 per year (Gazette Notice 1555 of 2015). C2/C3 figures conflict (KSh 40,035–45,054). Public day senior schools must not charge tuition. Fee structures need CS approval, and caps were gazetted in Feb 2026.

### Cited Findings
- A circular dated **2 Jan 2026** says public day senior schools may not charge tuition, and fee structures not approved by the CS are barred. Capitation is KSh 22,244 per learner per year — [Educationnews](https://educationnews.co.ke/?p=495216); [Standard](https://standardmedia.co.ke/business/amp/national/article/2001540628/government-gag-schools-on-extra-levies)
- **C1 cap: KSh 53,554/yr** under Gazette Notice No. 1555 of 10 Mar 2015 — [Citizen](https://citizen.digital/article/govt-scraps-school-categories-as-senior-secondary-fees-set-at-ksh53000); [HapaKenya](https://hapakenya.com/2025/11/05/senior-school-fees-standardized-at-ksh-53554-in-2026/)
- C2: KSh 45,054 (one report). C2 and C3 together: KSh 40,385 (another). C3: KSh 40,035. **The figures conflict** — [Nation](https://beta.nation.co.ke/kenya/news/education/inside-new-fees-structure-for-senior-school-5238426); [Eastleigh Voice](https://eastleighvoice.co.ke/grade%209%20learners/228937/revised-fees-framework-to-address-parent-concerns-ahead-of-2026-senior-school-transition)
- MoE **gazetted fee caps** for day, boarding and SNE public schools (7 Feb 2026) — [Capital FM](https://www.capitalfm.co.ke/business/2026/02/moe-gazettes-school-fees-caps-in-efforts-to-protect-households/)
- Schools were reported charging above approved first-term amounts — [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001538540/fees-racket-how-principals-are-using-underhand-tricks-to-fleece-parents)

### Inferences
- A public-school fee module should enforce or warn on caps per cluster and boarding/day status, separate capitation (government) from parental fees, and record vote heads. Termly instalment proportions apply, but the official split was not found.

### Gaps
- Basic Education Act 2013 text and Regulations 2015 were not fetched. Specific record-keeping duties (admission register, attendance register, discipline/child-protection logs, retention periods) and Basic Education Statistics returns could not be cited in this session. The current section numbers in the 2013 Act include s.28/s.29 (free and compulsory education) and corporal punishment ban s.36, but these are unverified.
- The official 2026 gazette notice text and the term-by-term fee split were not retrieved.

## 7. KRA eTIMS for private schools

### Takeaway
KRA's position is that **all persons in business must onboard eTIMS** and issue electronic tax invoices, even when supplies are VAT-exempt (education services are VAT-exempt). Industry sources disagree on whether school-fee receipts specifically must go through eTIMS. Customers who claim the expense need eTIMS invoices.

### Cited Findings
- KRA: all persons engaged in business must onboard eTIMS. Schools supplying education services are listed among VAT-exempt businesses, yet they are still required to issue eTIMS invoices — [KRA](https://www.kra.go.ke/business/etims-electronic-tax-invoice-management-system/learn-about-etims/what-is-etims); [KRA FAQ](https://www.kra.go.ke/helping-tax-payers/faqs/learn-about-etims)
- KRA "no exemptions" policy on eTIMS registration — [Kenyans.co.ke](https://www.kenyans.co.ke/news/99623-kra-mandates-etims-all-no-exceptions-small-businesses)
- An industry source says schools were previously not required to use tax software because fees are tax-exempt, and that eTIMS changed this — [KNA](https://www.kenyanews.go.ke/digitax-to-simplify-tax-compliance-for-private-schools/)
- A vendor (DigiTax, which sells the service) says schools must issue e-invoices for all supplies, VAT and non-VAT. Church-owned income-tax-exempt schools may not need eTIMS invoices for purchases, but their customers may want eTIMS invoices — [DigiTax](https://news.digitax.tech/p/the-education-industry-and-etims)
- KPMG published a 2026 eTIMS note (not opened in this session) — [KPMG 2026 eTIMS](https://assets.kpmg.com/content/dam/kpmgsites/ke/pdf/thought_leaderships/tax/2026/eTIMS.pdf.coredownload.inline.pdf)

### Inferences
- The SMS fee module should support eTIMS integration (OSCU/VSCU API via a KRA-approved third-party integrator, or eTIMS Lite) to transmit invoices or receipts with an exempt tax code. It should store the KRA control unit invoice number and QR on receipts. Purchase/expense modules should capture supplier eTIMS invoice numbers.

### Gaps
- No KRA public notice was found that explicitly exempts or includes school-fee invoices, so confirm with KRA (timsupport@kra.go.ke).
- The KPMG PDF was not opened. The widely reported rule that, since Jan 2024, expenses not backed by eTIMS invoices are disallowed for income tax (Finance Act 2023) comes from training memory and was not re-verified here.
