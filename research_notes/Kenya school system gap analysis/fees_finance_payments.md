# Fees, Finance and Payments: requirements for Kenyan school management software (as of Nov 2026)

Research notes. Sources are mostly Kenyan news, vendor and developer guides; official Safaricom/KRA/MoE primary documents could not be fetched directly (MoE PDF failed TLS; Daraja portal content not retrieved). Treat vendor-blog figures as secondary.

## 1. How Kenyan schools collect fees, and the common pain points

### Takeaway
A paybill (Safaricom paybill or the school bank's paybill) with the learner's admission number as the account reference is the dominant pattern. Tills and Pochi are unsuitable because they have no account field. The main pain points are wrong or shared admission numbers (siblings), instalment payments, payments to the wrong paybill, and mixing of funds. Public senior day schools are now fee-free. Public boarding schools charge a gazetted cap, spread 50:30:20 across terms.

### Cited Findings
- The recommended setup is a dedicated paybill with the pupil's admission number as the account reference. A till "has no account field and cannot map a payment to a specific pupil". Buy Goods and Pochi are called "fatal" for fee collection. Public schools may collect into the school bank account through the bank's paybill, with the admission number as the reference. — [paybillke: M-Pesa for schools 2026](https://paybillke.com/guides/mpesa-for-schools-2026)
- Suggested account-reference conventions: the admission number as primary key (example validation rule: six digits starting with the year), plus sub-account suffixes such as `ADM1234-TUIT` and `ADM1234-UNIF` that the finance system splits by suffix. Siblings each pay to their own admission number. — [paybillke](https://paybillke.com/guides/mpesa-for-schools-2026)
- Pain points listed:
  - Parents pay to the wrong admission number "surprisingly often", especially families with several children. Fix by moving the money in the school's records, or reverse via the M-PESA Business app or *234#.
  - Duplicate payments for siblings.
  - Partial payments, where each instalment adds charges.
  - Payment to the wrong paybill, which the school cannot see.
  - Missing payments: search by transaction ID, not by name.
  - Fees paid to a personal Pochi or personal M-PESA, "the most common audit finding".
  — [paybillke](https://paybillke.com/guides/mpesa-for-schools-2026)
- Recommended reconciliation workflow:
  - Reject malformed references at the validation URL.
  - Download the paybill statement CSV weekly, and daily in the last two weeks of term, then import it into fee software (Zeraki, School Manager, Sage, custom).
  - Send weekly balance SMS.
  - Offer STK Push from the parent portal so payments reconcile at credit time.
  - At term end, match total credits to invoices. Variances are unallocated payments or fee-schedule errors.
  — [paybillke](https://paybillke.com/guides/mpesa-for-schools-2026)
- The 2024 eCitizen-only fee payment order for public senior schools (with a KES 50 convenience fee) was struck down by the High Court on 1 April 2025. The Court of Appeal refused to suspend the ruling in Nov 2025. — [paybillke](https://paybillke.com/guides/mpesa-for-schools-2026) (secondary; verify against court records)
- Safaricom's M-PESA Bill Manager offers invoicing, receipting and "real-time payment reconciliation" for paybills. It is a competing or complementary product. — [Safaricom Bill Manager FAQ](https://safaricom.co.ke/media-center-landing/frequently-asked-questions/m-pesa-bill-manager)
- KCB school fee accounts offer "direct integration between the school's payment system and the bank for real-time reconciliation". — [KCB learning institutions](https://ke.kcbgroup.com/learning-institutions); [KCB school payment solutions](https://ke.kcbgroup.com/products/school-payment-solutions)
- Zeraki Finance markets receipting, expense tracking, cashflow summaries and financial reports. Its public page does not describe how M-Pesa matching works. — [Zeraki Finance](https://www.zeraki.app/zeraki-finance)
- 2026 fee policy for public senior schools:
  - Day schools: no household fees. Tuition is covered by capitation of KES 22,244 per learner per year.
  - Boarding: household non-tuition cap of KES 53,554 per year, or KES 40,535 for second-cluster boarding schools.
  - SNE: household KES 12,790 plus government KES 57,974, a total of KES 70,764.
  - The structure took effect 5 Jan 2026. Payments are spread 50:30:20 across the three terms.
  - No levies above the ceilings are allowed without gazettement.
  - The guidelines cover teaching materials, boarding equipment, maintenance, activity fees, medical insurance and admin costs.
  — [Capital FM, Feb 2026](https://capitalfm.africa/kenya-senior-school-fees-gazette-2026/); [Eastleigh Voice](https://eastleighvoice.co.ke/illegal%20school%20fees%20kenya-kenya%20school%20fees-school%20fees%20kenya-school%20fees%20payment%20kenya/236123/government-sets-annual-standard-fee-of-sh53-554-for-all-public-senior-boarding-schools); [HapaKenya](https://hapakenya.com/2025/11/05/senior-school-fees-standardized-at-ksh-53554-in-2026/)
- The KES 53,554 figure references Gazette Notice No. 1555 of 10 March 2015. The CS denied reports of an extra KES 9,374 levy. — [Citizen Digital](https://citizen.digital/article/education-ministry-denies-boarding-fee-hike-in-senior-public-schools-n372584); [People Daily](https://peopledaily.digital/news/ogamba-denies-increase-of-boarding-fees-in-senior-schools/amp)
- Schools may not send students away for non-payment of boarding fees (Basic Education Act 2013). — [Capital FM Business](https://www.capitalfm.co.ke/business/2026/02/moe-gazettes-school-fees-caps-in-efforts-to-protect-households/)
- Media reports "underhand tricks" by principals to levy extra charges, and a government ban on extra levies. — [Standard, fees racket](https://www.standardmedia.co.ke/business/amp/education/article/2001538540/fees-racket-how-principals-are-using-underhand-tricks-to-fleece-parents); [Standard, gag on levies](https://standardmedia.co.ke/business/amp/national/article/2001540628/government-gag-schools-on-extra-levies)
- Long-standing fee arrears at national schools were raised by Parliament's PIC on 3 Sep 2026. — [Kenya Times](https://thekenyatimes.com/latest-kenya-times-news/mps-national-schools-fee/)

### Inferences
- The system must enforce gazetted caps for public schools: block or warn when a fee structure exceeds the cap per category or cluster, apply the 50:30:20 term split by default, and make day-school household fees zero. Private schools need free-form structures.
- Admission number as the paybill account reference should be the canonical matching key. The system also needs a fuzzy-match and suspense ("unallocated") queue, sibling or family-level allocation, and auditable transfers between learners.
- "No send-home for non-payment" means clearance and gating features (report cards, exam slips) must be configurable and probably off by default for public schools.
- Supported channels should be: Safaricom paybill (Daraja C2B), bank paybills (bank IPN/statement import), STK Push from a parent portal, bank deposit slips, cheques and manual receipting, and in-kind contributions (gap: no source found on in-kind accounting).

### Gaps
- No primary source found for the bank paybill numbers schools use (e.g. Equity 247247, KCB 522522, Co-op 400200) or for bank-paybill account-number formats. These are commonly cited but were not verified here.
- No source on in-kind fee payments (e.g. maize or beans in rural boarding schools) or how they are valued and receipted.
- No source on prevalence or volume of cheque and bank-deposit payments versus M-Pesa.
- No primary source on sibling discounts (a private-school practice, not covered).
- Current status of the eCitizen school-fee order after the Court of Appeal stage was not verified from court or MoE sources.

## 2. M-Pesa Daraja and alternative payment rails

### Takeaway
C2B (register validation/confirmation URLs on the school's paybill) suits parent-initiated fee payments. STK Push suits portal-initiated payments. Transaction Status, Reversal, Account Balance and B2C cover status lookups, wrong-payment handling and refunds. Merchant fees are tiered and negotiable, and Safaricom cut business-side charges on 7 Aug 2026. Aggregators (Kopo Kopo at 0.55% capped at KES 200, Paystack, Pesapal, IntaSend) and bank APIs (KCB Buni IPN, Equity Jenga) are alternatives.

### Cited Findings
- Daraja endpoints:
  - OAuth: `/oauth/v1/generate`, with tokens lasting about 3599s.
  - STK Push: `/mpesa/stkpush/v1/processrequest`.
  - STK Query: `/mpesa/stkpushquery/v1/query`.
  - C2B Register URL: `/mpesa/c2b/v1/registerurl`.
  - C2B Simulate (sandbox only): `/mpesa/c2b/v1/simulate`.
  - B2C: `/mpesa/b2c/v1/paymentrequest`.
  - Account Balance: `/mpesa/accountbalance/v1/query`.
  - Transaction Status: `/mpesa/transactionstatus/v1/query`.
  - Reversal: `/mpesa/reversal/v1/request`.
  - Base hosts: sandbox.safaricom.co.ke and api.safaricom.co.ke.
  - Sandbox STK short code: 174379.
  — [paybillke Daraja guide 2026](https://paybillke.com/guides/mpesa-daraja-api-complete-guide-2026)
- Go-live: build and test on sandbox; provide HTTPS callbacks that return 200 within about 5s; submit Go-Live with the paybill or till, callbacks and settlement bank; swap in production keys; run a KES 10 production test. Approval takes 1 to 3 business days. — [paybillke](https://paybillke.com/guides/mpesa-daraja-api-complete-guide-2026)
- Rate limits are not published by Safaricom. Community estimates: OAuth about 300/min per key, STK about 100/min per short code. — [paybillke](https://paybillke.com/guides/mpesa-daraja-api-complete-guide-2026) (unofficial)
- Common error codes: 400.002.02 (invalid phone; use 2547/2541 format), 401.002.01 (invalid token), 404.001.03 (wrong environment), 500.001.1001 (subscriber locked), 500.001.1032 (cancelled by user), 2001 (invalid initiator, B2C). — [paybillke](https://paybillke.com/guides/mpesa-daraja-api-complete-guide-2026)
- Callback security guidance:
  - Use HTTPS.
  - Optionally whitelist Safaricom IPs. The guide is internally inconsistent on whether this is needed.
  - Match the STK CheckoutRequestID to a pending request.
  - Make handlers idempotent.
  — [paybillke](https://paybillke.com/guides/mpesa-daraja-api-complete-guide-2026)
- C2B fits "school fees" where the parent already knows the paybill and account number. Validation is optional; Safaricom calls the validation URL first, if enabled, and then the confirmation URL. — [mctaba Daraja C2B/B2C/B2B](https://mctaba.com/kb/daraja-c2b-b2c-b2b); [paybillke C2B 2026](https://paybillke.com/guides/mpesa-c2b-integration-2026)
- C2B confirmation fields: TransactionType, TransID, TransTime, TransAmount, BusinessShortCode, BillRefNumber (the account reference the customer typed), InvoiceNumber, OrgAccountBalance, ThirdPartyTransID, MSISDN (masked, e.g. `25470****149`), FirstName/MiddleName/LastName. Use TransID as the idempotency key. Safaricom reportedly retries confirmations over 24h. — [dev.to C2B guide](https://dev.to/msnmongare/m-pesa-daraja-api-c2b-integration-guide-djn); [paybillke C2B](https://paybillke.com/guides/mpesa-c2b-integration-2026); [hexdocs Daraja.C2B.Callback](https://daraja.hexdocs.pm/Daraja.C2B.Callback.html)
- Paybill charges:
  - Safaricom's paybill charge ranges KES 0 to 108 by band. The school chooses parent-pays, school-pays, or split ("Mgao").
  - Example: a KES 25,000 instalment carries a KES 67 charge (parent KES 20 and school KES 47 under Mgao).
  - Example: a 900-pupil private primary collecting KES 12.65M per term pays about KES 40,600 per term under Mgao (about 0.3%), or KES 66,800 (about 0.5%) if the school absorbs all charges.
  — [paybillke schools](https://paybillke.com/guides/mpesa-for-schools-2026)
  - Another estimate puts school-side cost at about 1% of collections. — [paybillke search summary](https://paybillke.com/guides/mpesa-paybill-charges-business-2026)
  - Figures conflict across secondary sites.
- Safaricom cut business-side Paybill and Buy Goods charges by up to 50%, effective 7 Aug 2026. — [Kenyan Wall Street](https://kenyanwallstreet.com/safaricom-reduces-m-pesa-paybill-fees/); [Business Today](https://businesstoday.co.ke/?p=154419)
- Excise duty on M-Pesa fees is reported as 15% by one source and 20% by another. This is unresolved. — [paybillke M-Pesa](https://paybillke.com/mpesa)
- Paybill merchant and B2C rates are negotiable per merchant through a Safaricom Business Account Manager. — [paybillke pricing summary](https://paybillke.com/guides/mpesa-business-pricing-summary-2026)
- Kopo Kopo official tariff: free up to KES 200; 0.55% for KES 200 to 36,365; flat KES 200 above that; KES 50 per transfer out to M-PESA, bank, till or paybill. — [Kopo Kopo help centre](https://kopokopoinc.zendesk.com/hc/en-us/articles/23970623687314-Tariff-Schedule)
  - A third-party site quotes 0.99% to 2.69%, which conflicts. — [paymentproviders.io](https://paymentproviders.io/compare/paypercut-vs-kopokopo)
- Paystack Kenya: the Charge API with `mobile_money.provider = "mpesa"` triggers an STK push; cards and Pesalink are also supported. Webhook `charge.success` is verified by HMAC-SHA512 over the raw body. Reconcile three ways: transactions, settlements (net of fees), and bank deposits. — [mctaba: school fees portal on Paystack](https://mctaba.com/learn/paystack/building-a-school-fees-portal-for-a-kenyan-school)
- KCB Buni:
  - An IPN push service calls the merchant endpoint on credits, with a signature to verify.
  - Go-live needs the account or Vooma till number and a signed request letter from the account signatories.
  - STK Push via Buni has a school-fees example.
  — [dev.to KCB Buni IPN](https://dev.to/msnmongare/instant-payment-notification-ipn-api-integration-with-kcb-bank-buni-api-gateway-4pdc); [dev.to KCB STK](https://dev.to/msnmongare/how-to-integrate-kcb-m-pesa-stk-push-api-n8j)
- Equity Jenga: community library docs cover auth, account services, airtime, loans and forex. No school-fee or IPN-specific docs were found. — [equity-jenga-api readthedocs](https://equity-jenga-api.readthedocs.io/en/stable/api.html); [ex_jenga](https://github.com/beamkenya/ex_jenga)
- Third-party Kenyan school platforms claim integrations with KCB, Equity, Co-op and Family Bank. — [cloudschool](https://cloudschool.co.ke/?p=18800)
- IntaSend publishes a 2026 Kenya payment-systems guide; no fee figures were retrieved. — [IntaSend](https://intasend.com/payments/payment-systems-in-kenya-complete-guide-2026)
- Pesalink transfer charges were cut by 19 banks in 2026. — [People Daily](https://peopledaily.digital/insights/pesalink-vs-m-pesa-charges-which-is-cheaper-in-2026-after-19-banks-slash-transfer-fees)

### Inferences
- Architecture:
  - Use C2B v1 Register URL with a validation endpoint that checks BillRefNumber against active admission numbers, optionally with a suffix for vote head or item. Validation must respond fast.
  - The confirmation handler should be idempotent on TransID and write to an immutable payments ledger, then allocate to invoices.
  - Run a daily or periodic reconciliation job against the paybill statement (CSV import or the Transaction Status API) to catch missed callbacks.
  - Use STK Push from the parent portal for exact-amount payments.
- Because the MSISDN is masked, matching a payer to a parent by phone number is unreliable. Matching must rely on BillRefNumber, with a manual suspense queue as the fallback.
- Multi-tenant SaaS: each school has its own shortcode and credentials, so the system needs per-tenant Daraja credentials storage (encrypted), per-tenant callback URLs, and token caching per tenant.
- Bank paybills (school bank account) require bank-side integrations (KCB Buni IPN, Equity Jenga, Co-op), or statement import (MT940/CSV) as the lowest-common-denominator.
- Refunds and overpayments: B2C requires a separate B2C shortcode and initiator credential. Many schools will prefer carrying credit forward to the next term over refunds.

### Gaps
- Daraja 3.0: no official source retrieved describing its changes. From memory, Safaricom relaunched the portal as Daraja 3.0 around late 2023, with self-service go-live and new APIs; this is unverified and should be checked at developer.safaricom.co.ke.
- C2B Register URL v2 (reported to return a hashed MSISDN) and validation result codes (e.g. C2B00011 to C2B00016): not confirmed by retrieved sources.
- Rules on one-time URL registration in production, and the ban on "mpesa"/"safaricom" in callback URLs: not verified.
- Official Safaricom customer and merchant tariff tables after the Aug 2026 cut were not retrieved.
- Pesapal, IntaSend and Flutterwave fee percentages were not found. Co-op Bank's API (Co-op Connect) for school fees was not found.

## 3. Fee structure features, bursaries and capitation

### Takeaway
Software must model fee structures per year, term, class or grade, and boarding status, broken down by vote heads or fee items. It also needs invoicing, balances, arrears carry-forward, SMS reminders and bursary credits. Capitation is the main revenue for public schools: approved annual rates are KES 1,420 (primary), KES 15,042 (JSS) and KES 22,244 (senior/secondary). Disbursements in 2026 are late and short, so tracking expected against received capitation by vote head is a real need.

### Cited Findings
- Approved annual capitation per learner: primary KES 1,420; junior secondary KES 15,042; senior secondary KES 22,244. — [Nation, schools get Sh18.5bn](https://www.nation.africa/kenya/news/education/schools-get-sh18-5bn-but-capitation-still-28pc-short-5569936)
  - Some sources cite the primary figure as KES 1,400. — [Kenya Times](https://thekenyatimes.com/education/govt-clarifies-primary-school-capitation-breakdown-under-ksh-1400-annual-allocation/)
- Secondary capitation of KES 22,244 per year is about KES 6,673 per term. — [Standard, JSS Sh4,193](https://www.standardmedia.co.ke/business/amp/education/article/2001538036/junior-secondary-learners-allocated-sh4193-as-capitation)
- Term 1 2026: KES 44.2bn released before reopening. — [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001537691/government-releases-sh44b-in-capitation-ahead-of-school-reopening); [AllAfrica](https://allafrica.com/stories/202601020237.html)
  - JSS learners received KES 4,193 that term. — [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001538036/junior-secondary-learners-allocated-sh4193-as-capitation)
- Term 3 2026: KES 18.5bn released, leaving schools at about 72% of the annual expectation (a balance of about KES 6,102 per learner). KESSHA says KES 2,000 per learner is retained by the Ministry for textbooks and curricular activities. — [Nation](https://www.nation.africa/kenya/news/education/schools-get-sh18-5bn-but-capitation-still-28pc-short-5569936); [Kenyans.co.ke](https://www.kenyans.co.ke/news/126687-schools-face-learning-disruption-principals-protest-funding-shortage)
- April 2026 primary breakdown: KES 95.25 per learner for learning materials and KES 93.08 for school operations. The operations line covers local transport and travel, electricity/water/conservancy, administration, activity, maintenance and improvement, and examinations. One analysis puts electricity/water/conservancy at KES 8 per learner per term. — [Capital FM](https://capitalfm.africa/education-ministry-clarifies-ksh95-capitation-allocation-for-primary-school-learners/); [AllAfrica](https://allafrica.com/stories/202604300104.html); [HapaKenya](https://hapakenya.com/2026/05/03/the-ministry-of-education-is-severely-underfunding-free-primary-education/)
- Primary capitation is planned to rise to KES 2,300 in FY2026/27; a budget document cites KES 2,330. — [Education News](https://educationnews.co.ke/?p=497565); [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001547786/budget-crisis-leaves-six-million-learners-without-state-funding)
- JSS faces a budget gap: KES 30.91bn allocated against KES 54.68bn needed. — [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001547786/budget-crisis-leaves-six-million-learners-without-state-funding)
- President Ruto ordered a capitation review (reported 5 Oct 2026). — [AllAfrica](https://allafrica.com/stories/202610050259.html)
- Capitation is released against defined vote heads. A 2026 MoE directive governs activity vote heads under FPE, FDSE and junior school capitation. — [Education News](https://educationnews.co.ke/?p=512782); [Arena](https://arena.co.ke/?p=23160)
- Lunch charges were scrapped in some public schools in 2026. — [Standard](https://www.standardmedia.co.ke/business/amp/education/article/2001538020/relief-to-parents-as-lunch-charges-scrap)
- Example data model from a developer guide:
  - `fee_structures` keyed by academic year, term, class and fee type, with amounts stored in cents.
  - `fee_balances` holds one row per student, fee and term, with a generated balance and an unpaid/partial/paid status.
  - Payments carry metadata (student_id, admission_number, fee_balance_id, fee_type, term, year).
  - Allocation follows a school-defined default order, with an optional parent override.
  - That guide rejects overpayments; no credit carry-forward is shown.
  - Receipts are A5 PDFs numbered by payment reference.
  - SMS reminders go through Africa's Talking about 2 weeks before term and 1 week before reporting, logged in `reminder_logs`.
  — [mctaba](https://mctaba.com/learn/paystack/building-a-school-fees-portal-for-a-kenyan-school)
- NG-CDF bursaries:
  - They run per constituency, typically in two cycles per year, for vulnerable secondary, college and university students who live in the constituency.
  - Attachments include KJSEA results, admission letter, parent ID and birth certificate. Amounts vary by constituency.
  - 2025/26 windows closed Jan–Feb 2026, and 2026 forms exist.
  — [Education News (West Mugirango)](https://educationnews.co.ke/?p=492911); [Central Imenti 2026 form](https://central-imenti.ngcdf.go.ke/wp-content/uploads/2026/06/BURSARY-FORM-2026.pdf); [Kapseret form](https://kapseret.ngcdf.go.ke/wp-content/uploads/2026/05/BURSARY-APPLICATION-FORM-1.pdf); [Opportunities for Young Kenyans](https://opportunitiesforyoungkenyans.co.ke/?p=311140)

### Inferences
- Model fee items or vote heads as configurable per school. For public schools, ship presets from MoE vote-head lists (capitation vote heads, plus boarding-fee items within the KES 53,554 cap).
- Capitation is "government as payer". The system should record expected capitation per learner per term (rate × enrolment × term ratio) against actual receipts, split by vote head, with a shortfall report. Enrolment accuracy matters, because MoE is clamping down on inflated enrolment ([Capital FM, Mar 2026](https://www.capitalfm.co.ke/business/2026/03/koskei-warns-schools-over-inflated-enrolment-misuse-of-education-funds)).
- Bursaries and scholarships (NG-CDF, county, Wings to Fly, sponsors) should be modelled as third-party payers. Each needs a sponsor record, a cheque or EFT that may cover many learners (one payment allocated across many students), and a pledged-versus-received status.
- Arrears carry-forward, credit balances (overpayment carried to the next term), family-level statements for siblings and term-split invoicing (50:30:20) are core features.

### Gaps
- Official MoE secondary capitation vote-head breakdown (e.g. tuition, RMI, LT&T, EWC, PE, activity, admin, medical) for 2026 was not retrieved. The MoE press release PDF failed to load.
- Equity Wings to Fly 2026 intake, coverage, and whether it pays schools directly: not found.
- County bursary payment mechanics (direct-to-school cheque or EFT): not confirmed.
- No source found on exam or report-card clearance practices in light of the no-send-home rule.

## 4. Accounting, payroll and tax compliance

### Takeaway
Public schools prepare PFM Act s.81 annual financial statements to PSASB standards (Treasury template) and are audited by the Auditor-General. Primary schools are included from FY2025/26, and 790 secondary schools were audited from Feb 2026. Payroll for BOM staff needs NSSF Year-4 rates (LEL 9,000 / UEL 108,000 from Feb 2026), SHIF at 2.75% (min KES 300; NHIF superseded) and the Housing Levy at 1.5% + 1.5%, with SHIF and AHL deductible before PAYE. Schools are within eTIMS scope even though education is VAT-exempt.

### Cited Findings
- PFM Act 2012 s.81 requires each national government school to prepare annual financial statements per PSASB standards. Treasury publishes an annual financial reporting template for public secondary schools (revised FY2022/23). — [Treasury template](https://www.treasury.go.ke/wp-content/uploads/2023/09/Annual-Financial-Reporting-Template-for-Public-Secondary-Schools-Revised-FY-2022-23.docx)
- MoE ordered an audit of 790 public secondary schools for the year ended 30 Jun 2025, at the Auditor-General's request, starting 9 Feb 2026. The audit covers financial management systems, procurement and use of public funds. — [Education News](https://educationnews.co.ke/?p=506114)
- Primary head teachers must prepare financial statements for Auditor-General audits starting FY2025/26. Accounts are due for audit within three months of financial year end. — [Education News, MoE guidelines](https://educationnews.co.ke/?p=459191)
- Planned governance reforms: internal audit frameworks and finance and audit committees in schools. A proposed law would make heads answerable to MoE. — [Standard](https://thestandard.ke/sports/amp/education/2001554798/school-heads-to-answer-to-ministry-in-proposed-law); [Capital FM](https://www.capitalfm.co.ke/business/2026/03/koskei-warns-schools-over-inflated-enrolment-misuse-of-education-funds)
- Audit findings flagged payments to KESSHA in breach of PFM (National Government) Regulations 2015, Reg 23(2)(c). MPs raised school debts and bank loans. — [Nation](https://nation.africa/kenya/news/education/high-school-heads-in-trouble-for-paying-millions-to-their-lobby--5553476); [Standard](https://standardmedia.co.ke/business/education/article/2001556948/mps-raise-concerns-over-school-debts-and-bank-loans)
- NSSF from Feb 2026 (Year 4):
  - Lower earnings limit KES 9,000; upper earnings limit KES 108,000 (up from 8,000 and 72,000). Rates are 6% employee plus 6% employer.
  - Tier I: KES 540 each.
  - Tier II: KES 5,940 each (Capital FM says 5,950, a conflict).
  - Maximum employee contribution: KES 6,480.
  - From Feb 2027 the upper limit is expected to track national average earnings published by KNBS.
  — [PaySpace](https://payspace.com/blog/kenya-nssf-rates-update-2026); [Capital FM](https://www.capitalfm.co.ke/business/2026/02/workers-to-pay-more-as-new-nssf-rates-take-effect/); [Education News](https://educationnews.co.ke/teachers-brace-for-higher-nssf-deductions-as-year-4-rates-take-effect-this-month/); [RSM](https://www.rsm.global/kenya/sites/default/files/media/RSMEA%20Newsletter%20-%20NSSF%20New%20Rates%20for%202026.pdf)
- SHIF is 2.75% of gross with a KES 300 minimum and no employer match. It replaced NHIF, which is superseded. AHL is 1.5% employee plus 1.5% employer. Under the Tax Laws (Amendment) Act 2024 (effective 27 Dec 2024), SHIF and AHL are deductible before PAYE. — [Serrari Group](https://serrarigroup.com/kenya-statutory-deductions-2026-nssf-shif-paye-guide/); [Outsource Accelerator](https://www.outsourceaccelerator.com/articles/kenya-statutory-deductions/); [paybillke](https://paybillke.com/guides/sha-deduction-order-vs-paye-nssf-housing-levy-kenya)
- Remittance deadlines: PAYE, NSSF and SHIF are due by the 9th of the following month. AHL is due by the 9th working day per one source, or the 9th per others (a conflict). Reported penalties: PAYE 5% plus 1% per month; AHL 3% per month; SHIF 2% per month. — [Serrari](https://serrarigroup.com/kenya-statutory-deductions-2026-nssf-shif-paye-guide/); [FaidiHR](https://faidihr.com/blog/what-every-employer-should-know-about-payroll-compliance-in-kenya)
- KRA's eTIMS FAQ lists "schools supplying education services" among persons in business that are not required to register for VAT but are within eTIMS. — [KRA eTIMS FAQ](https://www.kra.go.ke/helping-tax-payers/faqs/learn-about-etims)
  - A vendor states schools must issue eTIMS invoices for all supplies, VAT and non-VAT. — [DigiTax](https://news.digitax.tech/p/the-significance-of-digitax-for-etims)
  - From Jan 2026 KRA validates returns against eTIMS; expenses without eTIMS invoices are disallowed. — [Kenya Times](https://thekenyatimes.com/latest-kenya-times-news/kra-clarifies-on-etims-details-4-easy-options-for-taxpayers/); [KPMG eTIMS 2026](https://assets.kpmg.com/content/dam/kpmgsites/ke/pdf/thought_leaderships/tax/2026/eTIMS.pdf.coredownload.inline.pdf)
  - KRA confirmed that eTIMS and TIMS invoices are accepted for government (IFMIS) payments. — [VATupdate Oct 2026](https://www.vatupdate.com/2026/10/16/kra-confirms-etims-and-tims-invoices-are-both-accepted-for-government-payments-via-ifmis/)

### Inferences
- Public-school accounting needs:
  - A cash book per account/vote head (receipts and payments by vote head).
  - Bank reconciliation.
  - Fees register and debtors list.
  - Capitation receipts by vote head.
  - Votebook and budget control.
  - Exports matching the Treasury/PSASB annual financial statement template, for Auditor-General audits within three months of the 30 June year end.
  - Procurement records and petty cash with an approval trail.
- Private schools need eTIMS integration (OSCU/VSCU or eTIMS API) so that fee invoices and receipts are fiscalised, and so that suppliers' eTIMS invoices are captured for expense deductibility.
- The payroll module for BOM and non-TSC staff needs:
  - Versioned statutory-rate tables (NSSF tiers change each February; SHIF; AHL; PAYE bands and reliefs).
  - Correct deduction order (NSSF, SHIF and AHL before PAYE).
  - Remittance files and reports due by the 9th.

### Gaps
- MoE "Financial Management Guidelines / Accounting Manual for public schools" (current edition) and the prescribed vote-head bank accounts (e.g. separate tuition/operations accounts) were not retrieved.
- Current PAYE bands and personal relief were not re-verified for 2026; Finance Act 2026 changes were not checked.
- No evidence was found that eTIMS fiscalisation applies to public schools' fee receipts, as distinct from private schools.
- Procurement thresholds for schools (PPADA 2015 and regulations) were not researched.

## 5. Other money flows: pocket money, canteen, shop, uniforms, transport, activities

### Takeaway
Bank-issued prepaid student cards (Co-op, Equity, KCB) loaded via M-Pesa or bank channels are the 2026 trend for pocket money and canteen spending. Phones are banned in schools, so wallets are card or ID-based, not app-based. Uniforms, trips, activities and transport are typically separate billable items, often on paybill sub-accounts.

### Cited Findings
- Co-op, Equity and KCB issued prepaid student cards at Mang'u High School in Jan 2026. Parents load them via M-PESA paybills, apps or agents; balances are trackable, cards can be blocked, and parents get notifications. Students cannot carry phones, which limits app wallets, and some parents still give cash. — [TechCabal](https://techcabal.com/2026/02/17/kenyas-student-prepaid-card-race-for-future-bank-customers/)
- Co-op's card is a Visa prepaid card. — [Business Today](https://businesstoday.co.ke/manage-childrens-pocket-money-using-co-op-prepaid-card/); [TechArena](https://www.techarena.co.ke/2026/01/16/back-to-school-with-prepaid-card-for-students/)
- Equity's card is available to non-account holders. — [Newsline](https://www.newsline.co.ke/back-to-school-is-now-stress-free-with-prepaid-card-for-students/) (marketing)
- Worked example of separate fee streams in a private primary school: tuition, uniform (KES 3,500, 300 pupils) and trips/activities (KES 2,000, 400 pupils), each with its own M-Pesa charge. Sub-account suffixes are suggested (e.g. `-UNIF`). — [paybillke](https://paybillke.com/guides/mpesa-for-schools-2026)
- Fee categories in a developer reference design: tuition, boarding, activity, transport, computer lab. — [mctaba](https://mctaba.com/learn/paystack/building-a-school-fees-portal-for-a-kenyan-school)

### Inferences
- A pocket-money or canteen wallet in the SMS should be a per-student stored-value ledger. It would be topped up via the paybill (e.g. a `ADM-POCKET` suffix) and debited at a canteen or shop POS by admission number, QR or NFC card, with parent notifications and daily limits. Wallet funds must be segregated from fee income in the books, as a liability rather than revenue.
- Integration with bank prepaid cards is an alternative to building a wallet (partner instead of build).
- Transport, uniforms, school shop and activity fees should be optional or per-learner billable items, not part of the class fee structure. Public schools must keep these within gazetted caps.

### Gaps
- No Kenyan source found describing canteen POS or wallet features inside school management products, or the regulatory status (CBK) of school-run stored-value wallets.
- No data on school-transport fee practices or school shop inventory accounting.
