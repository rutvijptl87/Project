# Creator Consultant — Project & Payment Management System

## Original Problem Statement
> "i want to built such types of software, i am not from this field so dont have any knowledge regarding the coding. so guide me like a baby"

User shared a screenshot of an existing "Creator Consultant" app. Built a modern, polished replica + full functionality.

## User Choices (confirmed)
- **Authentication**: Open app (no login)
- **Features**: Projects CRUD, Clients CRUD, Architects CRUD, Record Payment, Export Excel, Import historic Excel, Dashboard totals, Client phone & email
- **Currency**: Indian Rupees (₹) with Indian number system (1,00,000)
- **Branding**: "Creator Consultant"
- **Design**: Green + white combination (designed as sophisticated deep green #0A2E1F + emerald accent #10B981 + white + IBM Plex/Cabinet Grotesk typography)
- **Demo data**: Seeded (7 projects, 4 clients, 3 architects)

## User Personas
- **Primary**: Consultancy firm owner / office admin tracking quotes, clients, architects, and outstanding payments per project
- **Non-technical user** — needs obvious navigation, one-click actions

## Architecture
- **Backend**: FastAPI (Python) + Motor async MongoDB
- **Frontend**: React 19 + React Router 7 + Tailwind + custom CSS tokens (no shadcn bloat, pure custom components)
- **Data**: MongoDB collections — `projects`, `clients`, `architects`, `payments`, `counters` (sequential CC-0001 IDs)
- **Excel**: `openpyxl` for export/import (multi-sheet workbooks)

## Core Requirements (static)
1. CRUD for Projects, Clients, Architects
2. Record Payment modal that auto-updates received/outstanding/status
3. Dashboard KPIs: Total Quoted, Received, Outstanding, Projects count
4. Indian rupee formatting everywhere
5. Excel export (3-sheet workbook) + import (resolves clients/architects by name)
6. Search across project code / name / client / architect / location
7. Auto-sequential project codes (CC-0001, CC-0002, …)

## What's Been Implemented — 2026-01 (Session 1)
- ✅ Full FastAPI backend at `/app/backend/server.py` with 25+ endpoints under `/api`
- ✅ Auto-seed demo data on first boot (7 projects, 4 clients, 3 architects)
- ✅ Sequential project code generator using MongoDB counters collection
- ✅ Record Payment endpoint that atomically updates `received_amount`, `outstanding_amount`, and auto-flips status to Settled
- ✅ Cascade: delete project → deletes payments; delete/update client/architect → syncs or nullifies in projects
- ✅ Multi-sheet Excel export (Projects + Clients + Architects) with styled headers

## What's Been Implemented — 2026-02 (Session continuation)
- ✅ PDF Invoice & Receipt generation via ReportLab (dynamic per project/payment)
- ✅ Sortable columns + Archive / Restore (soft-delete) for Projects
- ✅ Offers module: custom type codes (CC-QTxx), status pipeline, conversion to Project, fully editable Offer PDFs
- ✅ SQLite legacy data import (70 projects + clients + payments + activity logs)
- ✅ Global password protection (bcrypt) — blocks write ops via axios interceptor; Settings page to change password
- ✅ Project Detail redesign: quote revisions, activity timeline, Excel export per project, clickable architect/client links
- ✅ Widened UI to 1600px; contact shortcuts (Call/Email/WhatsApp) in Projects list
- ✅ **Delete confirmation + forced password re-verification** (2026-02) — every delete action (Projects, Clients, Architects, Offers, Project Detail, Payments) requires BOTH a `window.confirm("Are you sure...")` and a red "Confirm Delete — Enter Password" modal that prompts even when the session is already unlocked. Verified via testing agent iteration_7 (8/8 assertions passed).
- ✅ **Google Drive Auto-Backup** (2026-02) — personal OAuth connect, scheduled full-DB JSON dump every 6 hours via APScheduler, local server copy + upload to "Creator Consultant Backups" Drive folder, retention = last 30, manual "Run Backup Now" button, "Download Latest Backup", history view. New files: `/app/backend/backup.py`, `/app/frontend/src/components/BackupCard.jsx`. New env vars: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_DRIVE_REDIRECT_URI`, `FRONTEND_URL`, `BACKUP_FOLDER_NAME`, `BACKUP_INTERVAL_HOURS=6`, `BACKUP_RETENTION_COUNT=30`. New Mongo collections: `google_drive_config`, `backup_log`.
- ✅ **Audits module + Offers removed** (2026-02) — new "Audits" tab replaces "Offers" in the navbar with columns matching user's screenshot: Audit ID (auto AUD-0001, editable), Audit Offer (free text like "Structural Audit"), Report ID (auto RPT-YYYY-001, editable), Name (linked to Clients), Total/Received/Outstanding, Status, Notes, Actions (Invoice/Pay/Edit/Archive/Restore/Delete). Separate `audit_payments` collection. Reuses existing invoice + receipt PDF builders via `_audit_to_project_shape` adapter. Offers tab, page file and all 3 demo offers deleted. Tested via iteration_8: 12/12 backend + 22/22 frontend assertions passed.
- ✅ **Password gate removed + Undo delete (60s)** (2026-02) — per user request, all password protection has been removed (navbar lock indicator, Settings security card, axios interceptor). Every delete now shows "Are you sure?" confirm → optimistically hides the row → displays a green "Undo" toast at the bottom-center with a 60-second countdown. User can undo (no API call made) or wait for auto-commit. Implemented in `/app/frontend/src/lib/undo.jsx` (UndoProvider + UndoBar); applied to ProjectsPage, AuditsPage, ClientsPage, ArchitectsPage, and ProjectDetailPage (both project and payment deletes).
- ✅ **Inline Client/Architect creation** (2026-02) — while filling a Project form or Audit form, user can click "+ New Client" or "+ New Architect" next to the dropdown to open a small modal that creates the entity on the fly and auto-selects it. No navigation to Clients/Architects pages needed. New file: `/app/frontend/src/components/InlinePicker.jsx`. Modal now uses React portal (`createPortal` to `document.body`) to avoid invalid nested-form HTML issue where the child form was bubbling its submit to the outer form.
- ✅ **Backup 404 fix + Restore-from-Backup** (2026-02) — replaced `window.open` with a hidden `<a download>` anchor (`/app/frontend/src/lib/download.js`) across all PDF/Excel/JSON download buttons to eliminate Cloudflare 404 blank-tab issue. New "Restore from Backup" card in Settings lets user upload a JSON backup OR pick from Drive, shows a preview (per-collection "will add" vs "already exists" counts), requires typing `RESTORE` to confirm, auto-takes a safety snapshot, then merge-adds only records that don't already exist. Backend endpoints: `POST /api/backup/restore/preview`, `POST /api/backup/restore` (multipart), `GET /api/backup/drive/backups`, `POST /api/backup/restore/drive`. Idempotency keyed on `id` for every collection (and `_id` for `counters`).
- ✅ **Audit Detail page wired up** (2026-02) — `/audits/:id` route registered in `App.js`. Audit ID code in the Audits table and new "Eye" View button both link to the detail page. AuditDetailPage already had full feature parity with ProjectDetail: KPI cards, contact bar, inline Notes editor, Payment Records w/ delete & receipt PDF, Quote Revisions form + table, Activity History with initials badges, Export Excel / Invoice PDF / Archive / Delete actions. Verified via Playwright smoke test.

- ✅ **Searchable Project/Audit picker in Record Payment modal** (2026-02) — replaced the native `<select>` with a typeahead combobox in `RecordPaymentModal.jsx`. Type to filter all 88+ projects by code/name/client/architect/location with token-prefix matching ("CC" finds CC-0001). Keyboard nav (↑/↓/Enter/Esc), inline clear "X", chip showing selected entity with outstanding amount. Also resolves the prior React `<span>-in-<option>` hydration warning. Works identically for the Audit version.

- ✅ **Documents module** (2026-02) — new "Documents" tab for generating numbered certificates, letters, quotations and reports. Each document type has its own auto-incrementing counter that resets every calendar year. Number format: `CC/{PREFIX}/{YYYY}/{counter:03}` (e.g. `CC/QT/2026/001`, `CC/STAB/2026/047`). 20 default types seeded (Audit Offer, Quotation, PMC Quotation, Inspection Report Letter, Acceptance Letter, Demolition Letter, Supervision/Stability/Earthquake/Commencement/MCGM/Plinth Completion/Column Location/Audit Report/RERA/Lift/General/Scaffolding/Declaration Certificates, To Whomsoever It May Concern). Common form: Document Type, Date, Client (typeahead via InlinePicker), Plot/Place, Phase, Number (free text), Remark, Contact Person, Mobile, Update Date, Other Comments. Per-document branded PDF download. Filter list by type, search by number/client/plot/contact, archive/restore, delete with 60s Undo. Settings → "Document Number Series" card lets owner add/edit/delete types, change prefix/name, toggle yearly reset, reset counter, and preview live next-number. New files: `/app/backend/server.py` (added ~280 lines of routes), `/app/frontend/src/pages/DocumentsPage.jsx`, `/app/frontend/src/components/DocumentTypesCard.jsx`. New Mongo collections: `documents`, `document_types` (both auto-included in Google Drive backups). Verified end-to-end via Playwright smoke test (modal preview shows next number, PDF returns 200, settings card lists all 20 types).

- ✅ **Project Detail WhatsApp shortcut + Monthly Revenue chart** (2026-02) — Client/Architect contact bar on `/projects/:id` now shows Call + Email + **WhatsApp** (auto-pre-fills `Hi {name}, regarding {project name} ({code}) — outstanding is ₹X.XX.`). New `GET /api/dashboard/monthly-revenue?months=12` aggregates `payments` + `audit_payments` into per-month buckets (last 6/12/24 months). New `MonthlyRevenueChart` component (recharts stacked bar — Projects green / Audits dark green) added to Projects dashboard right below the KPI row. Header shows total received in that period + a range selector.

- ✅ **Site Visit Inspection module + Site Engineer role + PWA** (2026-02-28) — major feature for on-site engineers.
  - New `engineer` role added to auth (alongside `admin` / `draftsman`). Engineer login lands on `/site-visits`; navbar shows only "Site Visits + Projects"; `/audits /documents /clients /architects /settings` all redirect to `/site-visits`.
  - Backend: `site_visits` + `site_visit_templates` Mongo collections. 5 default templates seeded on startup (Column / Slab / Beam / Foundation / Waterproofing). 12 endpoints under `/api/site-visits` and `/api/site-visit-templates` covering full CRUD + photo upload + PDF.
  - Photos uploaded as separate files on disk under `/app/backend/uploads/site-visits/<random>.{jpg|png|webp|heic}` and served via mounted `StaticFiles` at `/api/uploads/`. Random-token filenames so URLs are unguessable. Multipart upload endpoint: `POST /api/site-visits/uploads`.
  - PDF generation via ReportLab — branded Creator RCC Consultant LLP header, checklist table with Yes/No/N/A compliance pills, observations list, photo grid (2-up), and two signature blocks. Endpoint: `GET /api/site-visits/{id}/pdf` (JWT).
  - **WhatsApp sharing**: each visit gets a random `public_token` on create. Public PDF endpoint `GET /api/site-visits/public/{token}/pdf` (mounted on the unauth public router) lets the receiver open the PDF without logging in. Detail page opens `https://wa.me/<phone>?text=...` with a pre-filled message containing the visit code, project info and the public PDF URL.
  - Frontend: 3 new pages — `SiteVisitsPage` (mobile cards + desktop table + floating "+" FAB), `SiteVisitFormPage` (mobile-first: template picker, checklist with Yes/No/N/A + remark, observations, multi-photo upload with caption + delete, two signature pads, sticky save-bar at bottom), `SiteVisitDetailPage` (KPI grid + checklist table + photos + signature view + WhatsApp share modal). New `SignaturePad` canvas component supporting touch + mouse. New `SiteVisitTemplatesCard` in Settings to add/edit/delete checklist templates.
  - **PWA**: `manifest.json` with green theme, `sw.js` minimal service worker (network-first for navigations, no API caching), `<link rel="manifest">` + iOS apple-touch-icon meta tags. Service worker auto-registered in `src/index.js`. App is installable on phone home screen.
  - Tested via iteration_9: 13/13 pytest backend tests pass; frontend ~90% — fixed the single RBAC gap (engineer was able to reach `/settings`).

- ✅ **Site Visit follow-ups — engineer assignment, Excel export, compression, project-detail shortcut, drive backup** (2026-02-28, iteration 10) — five P1/P2/P3 enhancements after the initial SV ship.
  - `projects.assigned_engineer_ids: List[str]` field added (ProjectIn/Project models + multi-select chip UI on ProjectFormPage). The `GET /api/projects` endpoint now scopes by `assigned_engineer_ids: $in user.id` for engineer role — engineers see ONLY their assigned projects.
  - **"+ New Site Visit"** button on Project Detail page action bar → routes to `/site-visits/new?project_id=<id>` with the project dropdown pre-filled. One-tap inspection start.
  - **Excel export** for site visits: `GET /api/site-visits/export/excel?month=YYYY-MM&engineer_id=&project_id=` — 2-sheet workbook (Visits + By Engineer summary). Month picker + Export button on the Site Visits page (admin-only). Engineers are auto-scoped to their own visits.
  - **Image compression** before upload: a canvas resizes to max 1280px on the longest edge, JPEG q=0.82. Big 5-8 MB phone photos become 200-400 KB → much faster site Wi-Fi uploads.
  - **Drive backup** now includes `site_visits`, `site_visit_templates`, and `users` collections.
  - PDF download buttons (in SV row + detail page) switched from `<a href>` to `downloadFile()` helper so axios's bearer token actually rides along.
  - Tested via iteration_10: 23/23 pytest backend (10 new + 13 regression), 100% frontend flows green.

- ✅ **Notifications + Activity log for Site Visits** (2026-02-28, iteration 11) — closes the "who edited what" + admin-alerting loop.
  - **In-app notification bell** in the navbar (admin-only). Polls `GET /api/notifications` every 30 s, shows unread red badge with count, dropdown lists recent submissions, click navigates to the visit and marks the item read. Bulk "Mark all read" action included. Engineer's role-scoped `target_role='admin'` filter means engineers never see admin-bound notifications.
  - **Notification generated automatically** when an engineer (or any non-admin) creates a visit with `status='submitted'` OR flips an existing visit from `draft → submitted`. Admin self-actions are NOT notified.
  - **Activity log entries** wired into `create_site_visit / update_site_visit / delete_site_visit` (parallels the project/audit activity_log pattern). Events: `VISIT CREATED / VISIT UPDATED / STATUS CHANGED / VISIT DELETED`.
  - **Activity History card** on the SiteVisitDetailPage shows chronological events with color-coded action badges + user + timestamp.
  - **Cascading cleanup** — deleting a site visit also removes any pending notifications referencing it (no dead links).
  - Endpoints: `GET /api/site-visits/{vid}/activity`, `GET /api/notifications`, `POST /api/notifications/{nid}/read`, `POST /api/notifications/read-all`. New Mongo collection: `notifications` (auto-included in Drive backups in the next session).
  - Tested via iteration_11: 27/27 pytest backend (14 new + 13 regression), 100% frontend flows green.

- ✅ **Dashboard SV-stats KPI + Per-Engineer Activity feed in Settings** (2026-02-28, iteration 12) — visibility for admins.
  - New KPI card on the Projects dashboard: **"Site Visits (7d) — <draft> / <submitted>"** with subline "(N draft · N submitted, last 7 days)". Card is wrapped in a `<Link>` to `/site-visits` so it doubles as a shortcut.
  - New endpoint `GET /api/dashboard/site-visit-stats?days=7` returns `{days, total, draft, submitted, by_engineer[10], recent_drafts[5]}`. `days` is clamped 1-90.
  - New endpoint `GET /api/users/{user_id}/activity?limit=100` returns `{activity: [activity_log rows], visits: [site_visits owned by user]}`. Enriches missing `site_visit_code` and `project_code` on the fly. `limit` clamped 1-500.
  - `UserActivityCard` mounted in Settings — user picker dropdown (engineers sorted to top), default-selects the first engineer, two side-by-side panels: "Recent Events" (color-coded action badges, click code to jump to visit) and "Site Visits Created By This User" (status-tagged, click to open). Both panels scroll independently capped at 380px.
  - Tested via iteration_12: 40/40 pytest backend (13 new + 27 regression) — fixed 2 HIGH-priority clamp bugs (the `int(x or N)` short-circuit was treating 0 as None) before close. 100% frontend pass.

- ✅ **Web Push (VAPID) + activity-feed entity links + KPI drill-down** (2026-02-28, iteration 13) — out-of-tab alerts and feed/dashboard polish.
  - **Web Push (P2)**: real out-of-tab notifications via VAPID. On first startup the server auto-generates a P-256 keypair (stored in `app_settings` as `private_pem` + `private_raw_b64` + `public`) so no manual config is required. `pywebpush 2.3.0` is wired to use the *raw base64url* private (the SEC1 PEM that the library historically wanted is no longer accepted in v2.x — a tested-and-fixed gotcha). New endpoints: `GET /api/push/vapid-public`, `POST /api/push/subscribe` (upserts by endpoint), `POST /api/push/unsubscribe`, `GET /api/push/status`, `POST /api/push/test`. Dead subscriptions (HTTP 404/410 from FCM/Apple/Mozilla) are pruned automatically on every failed send. New `usePushSubscription` React hook + Enable/Disable/Test row in the notification bell. The service worker (`/sw.js`) now handles `push` + `notificationclick` events with a logo icon, vibration pattern, and focus-or-open behaviour. The existing `_notify_admins` flow fires both an in-app row AND a real Web Push — so admins get phone-style alerts when an engineer submits a visit, even with the app closed.
  - **Activity feed entity links (P3)**: per-engineer activity rows now link by entity type — `site_visit_id` → `/site-visits/<id>`, `project_id` → `/projects/<id>`, `audit_id` → `/audits/<id>`. Backend enriches `audit_code` on the fly (alongside the existing `project_code` and `site_visit_code` enrichers).
  - **KPI drill-down (P3)**: the SV-stats KPI sub-line ("N draft · N submitted") is now two clickable `<Link>`s that navigate to `/site-visits?status=<v>`. SiteVisitsPage reads the `?status=` query param and toggles a status filter pill bar (All / Draft / Submitted) with counts.
  - Tested via iteration_13: backend 40/40 regression + 12/13 new passing (the failing test exposed the pywebpush 2.x raw-key gotcha which was fixed inline). After fix, end-to-end verified: fake FCM subscription → /push/test → HTTP 410 → pruned (status count dropped 1→0). Frontend 100% pass on KPI drill-down, status pills, activity-feed entity links, NotificationBell push row.

- ✅ **Daily housekeeping + Project-detail SV history card** (2026-02-28, iteration 14) — bookkeeping polish.
  - **Notification auto-cleanup**: new APScheduler `cleanup_old_notifications` job runs daily at 03:15 UTC, deleting in-app notifications older than `NOTIFICATION_TTL_DAYS = 30` that have been read by at least one user. Unread items are NEVER deleted by the cleaner so nothing slips through. New endpoint `POST /api/notifications/cleanup` triggers the same job synchronously (admin-only, 403 for everyone else). Scheduler cleanly stops on supervisor restart.
  - **Site Visit History card on Project Detail**: renders the existing `GET /api/site-visits?project_id=<id>` as a table directly on the project page, with Open links and a "+ New Site Visit" button. Shows a friendly empty-state when no visits exist yet.
  - Tested via iteration_14: 46/46 pytest backend (6 new + 40 regression), 100% frontend pass, zero issues.

- ✅ **"My Visits This Month" chart + photo watermarking** (2026-02-28, iteration 15) — visibility for engineers + tamper-evident on-site photos.
  - **Weekly chart**: new `GET /api/dashboard/my-sv-weekly?month=YYYY-MM&engineer_id=` returns `{month, target_user_id, weeks:[W1..W5 {draft, submitted, total}], by_project[8], total}`. Days 1-7 → W1 … 29-31 → W5. Engineers are auto-scoped to themselves; admins can inspect anyone via `engineer_id`. Invalid month → 400.
  - **MySvWeeklyChart React component** mounted on the Site Visits page above the filter pills. Recharts stacked bar (draft = amber, submitted = green) + month dropdown (last 6 months) + sub-line with total count and top project. 140px-tall card so it doesn't push the table down on mobile.
  - **Photo watermarking**: the existing client-side `compressImage` canvas step now also burns a dark-green badge in the bottom-right corner with the engineer's name + ISO timestamp before the file is uploaded. Engineer name auto-defaults to the logged-in `user.username` so the watermark works even if the user never opens the Signatures section. Verified via PIL pixel inspection: ~8% of bottom-right ROI pixels match the watermark backdrop color (10, 46, 31). Original 5-8 MB phone JPEGs still come out ~200-400 KB.
  - Tested via iteration_15: **55/55 pytest backend** (9 new + 46 regression), **100% frontend** (chart + month re-fetch + engineer auto-fill + watermark file verification). Only findings are 2 cosmetic console warnings from the platform's injector + recharts initial layout tick — both non-blocking and not in our code.

- ✅ **Pin Visit + Smart project picker + Auto-fill + GPS capture** (2026-02-29) — major Site Visit form UX upgrade based on user screenshot feedback.
  - **Pin this visit**: new `POST /api/site-visits/{vid}/pin` toggle and `is_pinned` field. Project Detail page surfaces pinned visits in an amber "Key Inspections" strip at the top so clients/admins see them front-and-center.
  - **Project picker** in Site Visit form is now a search box + dropdown (replaced the native `<select>`). Shows just the **4-digit project code tail** (no `CC-` prefix). Searches across job number, name, customer and site location.
  - **Smart Job No** — typing a 4-digit job number into the Job No field looks up the matching project and auto-fills the Customer and Site Location.
  - Renamed `Plot No` → `Site Location` throughout (form, detail page, table, mobile cards, Excel export, PDF). Old visits' `plot_no` value still appears as a fallback.
  - **GPS capture** via `navigator.geolocation` — new Fetch GPS button stamps lat/lng + accuracy onto the visit. Shown as a Google-Maps link on the detail page + included as an extra row in the PDF.
  - Backend `_enrich_site_visit` now auto-fills blank `customer` / `site_location` on read from the linked project too, so historical visits without those fields look right.

- ✅ **Per-photo GPS + Customer contact strip on Site Visit form** (2026-02-29) — two requested P3 enhancements.
  - **Per-photo GPS**: when an engineer adds a photo, we capture a one-shot lat/lng/accuracy at that moment and store it on the photo record (`SiteVisitPhoto.latitude/longitude/geo_accuracy/captured_at`). If the visit doesn't yet have a GPS fix, the first photo's location is auto-promoted to the visit-level GPS — saves the user a tap. Each photo card (form + detail page) shows a tiny "📍 GPS" badge linking to Google Maps at those coordinates. If the visit already has GPS, subsequent photos reuse it instead of asking for permission again.
  - **Customer contact strip**: below the Customer input on the form, when a project is linked we show clickable phone (`tel:`), WhatsApp (`wa.me/`), and email (`mailto:`) badges — so site engineers can call the customer directly without leaving the form. Phone/email come from the linked client via the existing project enrichment, so no extra DB work.

- ✅ **Site Walk-around Map (P3)** (2026-02-29) — small Leaflet + OpenStreetMap embed on the Site Visit detail page.
  - Plots all photos that have lat/lng as numbered pins (1, 2, 3 …) plus the visit-level GPS as a green star.
  - Auto-fits the map to the bounds of all markers with padding (max zoom 19).
  - Each pin opens a popup with the photo caption + 6-decimal coordinates.
  - Free / no API key — uses `tile.openstreetmap.org` directly. Bundle adds ~180KB (leaflet only, no react-leaflet wrapper).
  - Card hides itself entirely when there are zero geotagged photos AND no visit-level GPS, so old visits look clean.

- ✅ Excel import that auto-creates missing clients/architects by name, skips duplicates
- ✅ Beautiful green+white UI — Cabinet Grotesk headings, IBM Plex Sans body, IBM Plex Mono for numbers
- ✅ All pages: Projects (dashboard+table), Clients, Architects, New/Edit Project form, Project Detail + payment history, Settings
- ✅ Tested by testing_agent_v3 → 28/28 backend tests pass, all frontend flows pass

## Session 2 — 2026-01 (Iteration 2)
- ✅ **PDF Invoice generation** per project — branded green header, client details, line item, totals box, outstanding highlight. Endpoint: `GET /api/projects/{id}/invoice`
- ✅ **PDF Receipt generation** per payment — received amount banner, running totals (quoted / total received / outstanding), notes, signature line. Endpoint: `GET /api/payments/{id}/receipt`
- ✅ **Sortable columns** on projects table — click any header to sort asc/desc (Project ID, Name, Client, Architect, Quoted, Received, Outstanding, Status)
- ✅ **Archive / soft-delete** — `POST /api/projects/{id}/archive` and `/unarchive`; list endpoint accepts `include_archived` and `archived_only` params; frontend has "View Archived" toggle with Restore and permanent Delete actions
- ✅ Invoice PDF button on each project row + project detail page; Receipt PDF button on each payment in history
- ✅ Tested → 41/41 backend tests pass, all frontend flows pass

## Session 3 — 2026-01 (Contact Shortcuts + Detail Pages + Offers)
- ✅ **Logo updated** to user-provided green building logo (navbar + favicon)
- ✅ **Contact shortcuts** (phone/email/WhatsApp) on Projects table under client and architect names
- ✅ **Architect Detail page** (`/architects/:id`) — click any architect to see their profile + all their projects with KPIs (total projects, quoted, received, outstanding)
- ✅ **Client Detail page** (`/clients/:id`) — same pattern; click client to see all their projects + contact shortcuts
- ✅ **Deployment health check PASS** — fixed N+1 query via `_enrich_projects_batch()` helper; optimized dashboard_stats projection
- ✅ **Offers module** (new) — track proposals before they become projects
  - Offer types: RCC, Steel, Audit, PMC, Retrofitting, **Other (custom)**
  - Fields: reference no., client, description, site location, base amount, GST %, **file path on PC**, status (Pending/Accepted/Rejected), date, notes
  - Auto-calc of GST amount + grand total (live preview in form)
  - **Convert to Project** — one-click creates project with GST-inclusive amount, inherits client/location/notes, stores offer linkage (offer_code, offer_type, file_path)
  - Filter tabs (All/Pending/Accepted/Rejected) + search
  - Copy file-path button on every row
- ✅ **Offer type badge** shown before project name in Projects table + Project Detail page (color-coded per type)
- ✅ **Linked Offer card** on Project Detail — shows offer ID, type, file path with Copy button
- ✅ 3 demo offers auto-seeded (OFR-0001 Audit, OFR-0002 Steel, OFR-0003 PMC)
- ✅ Tested → 69/69 backend tests pass, all frontend flows pass

## Session 6 — 2026-01 (Project Detail redesign: Quote Revisions + Activity Log + Per-project Excel)
- ✅ **Session 4 & 5 features** still working (branded Offer PDF, password gate, SQLite import, fully editable offer PDF)
- ✅ **Project Detail page redesigned** to match user's reference screenshot
  - Header with project name (+ offer type badge), code, **clickable client/architect** links, location, date, status badge
  - 3 color-coded KPI cards: Current Quoted | Total Received | Outstanding
  - Action bar: Export Excel | Invoice PDF | Edit | Archive | Delete
  - Contact bar showing client + architect phone/email
- ✅ **Quote Revisions** feature
  - Inline form on detail page: New Amount + Reason → Revise button
  - History table with # / Old / New / Reason / Date
  - Endpoint `POST /api/projects/{id}/revise-quote` updates project & logs activity
  - Endpoint `GET /api/projects/{id}/revisions`
- ✅ **Activity History**
  - Color-coded action badges (PROJECT CREATED green, PAYMENT ADDED blue, PROJECT UPDATED yellow, PAYMENT DELETED red, QUOTE REVISED yellow, PROJECT ARCHIVED purple)
  - Auto-logged on create / update / delete / archive / unarchive / payment-add / payment-delete / revise-quote
  - 132 legacy activity entries imported from user's SQLite
  - Endpoint `GET /api/projects/{id}/activity`
- ✅ **Delete payment** — new `DELETE /api/payments/{id}` subtracts amount from project received, recomputes outstanding/status, logs activity
- ✅ **Per-project Excel export** — `GET /api/projects/{id}/export` returns 4-sheet workbook (Project Info, Payments, Quote Revisions, Activity)
- ✅ **Cascade delete** — deleting a project now also removes its payments, revisions, and activity
- ✅ Tested → **35/35 new backend tests pass** (iter-6), all frontend flows verified

- ✅ **Session 4 (Offer PDF + Password Gate)** features still fully working: branded Creator RCC Consultant LLP offer PDF + bcrypt password gate with Settings change flow
- ✅ **Imported user's real SQLite DB** — 70 projects, 37 clients, 2 architects, 27 payments (CC-0001 to CC-0072 codes preserved, received amounts + status auto-computed from payments)
- ✅ Total Quoted ₹44,47,492 / Received ₹10,12,500 / Outstanding ₹34,34,992
- ✅ New **POST /api/import/sqlite** endpoint — accepts `.db` file upload, merge or replace mode, validates magic bytes, auto-resolves client/architect by name
- ✅ **Settings → Import SQLite DB** button — upload historic DB files anytime
- ✅ **Offer PDF fully editable** per-offer — all content from header to signature can be overridden:
  - Subject line, Scope of Work (multi-line), **Payment Schedule** (dynamic list of `{label, percent}` rows with add/remove), **Terms & Conditions** (dynamic list with add/remove), Bank Details, Signatory Name, Intro Paragraph, Company Header/Tagline/Address
  - All fields optional; sensible defaults used when blank
  - Live percentage total indicator for payment schedule (warns if not 100%)
  - "Customize PDF Content" collapsible section in Offer modal
- ✅ Tested → **29/29 new backend tests pass** (iter-5), all frontend flows verified

- ✅ **Branded Offer PDF generation** matching Creator RCC Consultant LLP sample format
  - Header with company name + address + phone + email
  - TO section with client details
  - SUBJECT line
  - Intro paragraph (BMC/NMMC/TMC authorized)
  - SCOPE OF WORK block (rendered from offer description + notes)
  - PROFESSIONAL FEES table (Base + GST + Grand Total highlighted row)
  - PAYMENT TERMS (50% advance + 50% completion)
  - TERMS & CONDITIONS (GST responsibility, drill-hole filling clause, etc.)
  - Bank details footer
  - Signature line "For Creator RCC Consultant LLP — Mr. Rutvij Patel, Consulting Structural Engineer"
  - Endpoint: `GET /api/offers/{id}/pdf`
  - "PDF" Download button added to every offer row
- ✅ **Password gate for edit actions** (single shared password, bcrypt-hashed)
  - 3 auth endpoints: `GET /api/auth/status`, `POST /api/auth/verify`, `POST /api/auth/set-password`
  - Axios interceptor auto-prompts on any POST/PUT/DELETE (except /auth/* and GETs)
  - First-time setup flow: if no password set, first edit attempt prompts user to set one
  - Unlock persists in sessionStorage until tab closes
  - Navbar lock indicator (green Unlocked / yellow Locked)
  - Settings → Edit Password card with Set Password / Change Password / Lock Now UI
  - Current-password required when changing (not on first-time setup)
  - Min 4 characters enforced backend-side
- ✅ Tested → **90/90 backend tests pass**, all frontend flows pass
- ✅ `/app/memory/test_credentials.md` updated




## Prioritized Backlog
- **P1** — WhatsApp / SMS share of payment reminder (via Twilio) to clients with outstanding balance
- **P2** — Monthly revenue chart on dashboard (recharts already installed)
- **P2** — Multi-currency support (currently INR only)
- **P3** — Multi-user with roles (admin / draftsman) + Google Auth if needed
- **P3** — PWA/offline mode

## Next Tasks
- Collect user feedback on initial version
- Gather first real historic data for import testing
- Pick next feature from P1 backlog based on user priority

## File Map
```
/app/backend/
  server.py              (all API + models + seed)
  requirements.txt
/app/frontend/src/
  App.js                 (router)
  index.css              (all custom tokens + tailwind)
  lib/api.js             (axios)
  lib/format.js          (formatINR)
  components/
    Navbar.jsx
    Modal.jsx
    RecordPaymentModal.jsx
    DashboardKPI.jsx
  pages/
    ProjectsPage.jsx
    ProjectFormPage.jsx  (new + edit)
    ProjectDetailPage.jsx
    ClientsPage.jsx
    ArchitectsPage.jsx
    SettingsPage.jsx
```


---

## Session 16 — 2026-02 (Regression Pass)
- ✅ Verified per-photo GPS exif capture end-to-end (lat/lng persisted in `site_visits.photos[]`)
- ✅ Verified Leaflet `PhotoMap` renders numbered photo markers + green visit-pin
- ✅ Verified Customer phone/email contact strip on `SiteVisitFormPage`
- ✅ Verified smart 4-digit Job No search auto-fills Site Location + Customer
- ✅ Verified Pin-this-visit-to-project on project header
- ✅ Verified web push (VAPID + pywebpush 2.3.0 raw base64url) subscribe & notify
- ✅ Verified engineer RBAC, PDF/Excel exports, dashboard `my-sv-weekly`, notifications, activity log, CRUD regression
- ✅ 27/27 backend pytest pass — `/app/backend/tests/test_iteration16_sv_enhancements.py`
- ✅ Cosmetic: PhotoMap wrapper now exposes `data-testid="photo-map"`

### Still Pending (Backlog)
- **P0 (carried over)**: Email Digest via Resend — 7 AM daily summary + instant admin alerts. Package installed; **user opted to SKIP for now** (no API key provided).
- **P2**: Per-project engineer assignment filtering (engineers currently see all projects; schema supports `assigned_engineer_ids`)
- **P3**: Refactor `/app/backend/server.py` (4624 lines) into routers (`projects.py`, `site_visits.py`, `push_service.py`, `pdf_builder.py`, `export_utils.py`)
- **P3**: Native mobile (Expo/React Native) — only if PWA proves insufficient
- **Known op-issue**: Google Drive Backup needs re-auth from production domain (`creatorconsultant.online`)

### Known Cosmetic (non-blocking)
- React hydration warning from a stray child node inside an `<option>` (could not reproduce in current code; likely cleared)
- Recharts `width(-1)/height(-1)` warning when chart mounts hidden — harmless

### Test Credentials
- Admin: `rutvij0213` / `Rutvij4141*`
- Engineer: `test_engineer` / `EngTest123!`


---

## Session 17 — 2026-02 (Job No + Default Signature + Mobile Notifications)
- ✅ **Project.job_no**: Added optional `job_no` field to `Project`/`ProjectIn` model. Surfaced as a "Job No" input on the Project form, shown as a badge on the Project detail header, and included in `/api/projects?search=` query.
- ✅ **Site Visit Job No auto-fill** now prefers `project.job_no` (e.g. "3324") over the project_code tail ("0126"). Fallback chain: `job_no → name → codeTail(project_code)`. Smart Job No typing also matches by `job_no`.
- ✅ **Default Signature**: New `default_signature` field on User, with `PUT /api/auth/me/signature` (set/clear with size + format validation). New `DefaultSignatureCard` lets the user draw and save it; SiteVisitFormPage auto-loads it on **new** visits (skipped on edit, never overwrites a user-drawn one).
- ✅ **Mobile Notifications**: New `MobileNotificationsCard` exposes a prominent Enable/Disable + Send Test for Web Push using the existing `usePushSubscription` hook. iOS detection shows "Add to Home Screen" hint when needed.
- ✅ **`/profile` route** accessible to every role (admin/draftsman/engineer). New "Profile" nav link in engineer's desktop nav + mobile bottom-nav. Admin's user-info chip in navbar is now a Link to `/profile`. Settings page also mounts both cards for admins.
- ✅ Tests: 13/13 new backend pytest cases pass (`/app/backend/tests/test_iteration17_jobno_signature_profile.py`); iter16 27/27 regression still green; frontend e2e confirms all flows.

### Files added / changed (iter17)
- Backend: `/app/backend/server.py` (Project.job_no + search), `/app/backend/auth.py` (UserPublic.default_signature, `DefaultSignatureIn`, `PUT /auth/me/signature`)
- Frontend new: `DefaultSignatureCard.jsx`, `MobileNotificationsCard.jsx`, `ProfilePage.jsx`
- Frontend edited: `App.js` (route), `Navbar.jsx` (Profile link), `SettingsPage.jsx` (mounts new cards), `SiteVisitFormPage.jsx` (job_no logic + signature pre-fill), `ProjectFormPage.jsx` (Job No input), `ProjectDetailPage.jsx` (Job No badge)

### Backlog (unchanged)
- P0: Email Digest via Resend (user-paused)
- P3: Split server.py into routers
- P3: Native mobile (Expo) if PWA proves insufficient
- Op: Google Drive re-auth from production domain


---

## Session 18 — 2026-02 (Production Hotfix: GridFS Photos + Engineer Projects + Linked Financials)
Four critical issues reported on production (`creatorconsultant.online`) after the first real engineer-submitted site visit. All fixed in preview, verified end-to-end, ready for redeploy.

### Fixes
- **(P0) Engineer's project picker was empty.** Removed `assigned_engineer_ids` filter on `list_projects`. Engineers now browse all non-archived projects (write endpoints still RBAC-locked).
- **(P0) Photos broke when admin viewed engineer's uploads.** Root cause: photos stored on the pod's ephemeral local disk. Fix: switched to **MongoDB GridFS** (bucket `site_visit_photos`). Upload writes to GridFS; new public `GET /api/uploads/site-visits/{filename}` streams from GridFS with disk fallback. PDF builder gets bytes pre-loaded asynchronously via `_preload_visit_photo_bytes`.
- **(P1) Accounting hidden from admin's site visit review.** SiteVisitDetailPage now fetches the linked project and renders a Linked Project card (admin/draftsman only) with Quoted/Received/Outstanding tiles.
- **(NEW) Visit code listings now show Job No.** Both card and table views show `SV-NNNN · Job NNNN`.

### Tests
- 22/22 backend pytest green (`test_iteration18_gridfs_photos_and_engineer_projects.py` + iter17 regression)
- 100% frontend e2e via testing_agent_v3_fork (`iteration_18.json`)
- Photo persistence verified across backend restart

### Production redeploy notes
- Code-only changes — no manual migration
- GridFS bucket auto-creates on first upload
- **Legacy production photos uploaded BEFORE this fix are still lost** (pod disk wiped). Going forward all uploads persist.


---

## Session 19 — 2026-02 (Remove Audit Offer Numbering)

User requested removal of the "Audit Offer" entry from the Documents tab AND from the
Document Number Series in Settings. Audit Offer Numbers are now entered manually on
the Audit form (no auto-numbering).

### Changes
- **Backend** (`/app/backend/server.py`):
  - `_seed_document_types_if_missing` now deletes any existing `AUD-OFR` document type
    on startup (one-shot migration) and no longer back-fills it.
  - `create_audit` no longer auto-generates `audit_offer` from the AUD-OFR counter.
    The engineer types the number directly; blank values are accepted.
- **Frontend**:
  - `AuditsPage.jsx`: removed `offerPreview` state + `/document-types/by-prefix/AUD-OFR/preview`
    call. Placeholder/help text updated to "Type Audit Offer Number" with no auto-fill hint.
  - `DocumentsPage.jsx`: removed `AUD-OFR` from `auditPrefixes` auto-link detection list
    (only `AUD-RPT` remains for the Audit-picker default).

### Verified
- DB: `db.document_types.find({prefix:'AUD-OFR'})` returns nothing.

---

## Session 20 — 2026-02 (Engineer Edit + Compact Revenue Chart + 'Account' Role)

Three independent UI/UX requests delivered in one batch.

### 1. Engineer can now edit submitted site visits
- `SiteVisitDetailPage.jsx` — Edit button is shown for ALL roles (admin/draftsman/engineer) regardless of visit status (draft/submitted). Delete button stays admin/draftsman-only via new `canDelete` flag.

### 2. MonthlyRevenueChart compacted
- Card padding `p-5 → p-3`, `mb-6 → mb-4`
- Container height `280px → 160px`
- Title `text-lg → text-sm`, icon `18 → 14`
- Subtitle removed
- Axis ticks `11 → 9`, Y-axis width `70 → 48`, legend `11 → 10`
- Chart margins `{top:10,right:10,left:0,bottom:10} → {top:4,right:6,left:0,bottom:4}`
- Range dropdown width `130 → 110`, added `fontSize: 11`
- Label `Last {range} months → Last {range} mo`
- Verified card height collapses from ~400px to 245px in production.

### 3. New `account` (read-only) role
**Backend (`/app/backend/auth.py`):**
- `account` accepted by `POST /api/auth/users` and `PUT /api/auth/users/{id}` (validation expanded from 3 → 4 roles).
- `get_current_user` middleware rejects any non-GET request for `account` users (except `/auth/change-password`, `/auth/change-username`, `/auth/logout`) with **403 read-only**.
- `get_current_user` middleware blocks **all** `/api/site-visits*` access for the `account` role.

**Frontend:**
- `App.js` — `account` users have no `/site-visits/*`, `/projects/new`, `/projects/:id/edit`, `/settings` routes.
- `Navbar.jsx` — `account` users see Projects + Audits + Documents + Clients + Architects only (no Site Visits, no Settings). New Project / Record Payment buttons hidden. Purple "ACCOUNT" badge in user chip.
- `ProjectsPage.jsx` — `MonthlyRevenueChart` hidden, all row write-actions (Pay/Edit/Archive/Delete) hidden; only View + Invoice PDF shown. "New Project" and "Import Historic" hidden; "Export Excel" still allowed.
- `MonthlyRevenueChart.jsx` — defensive `useAuth` check renders `null` for `account` role.
- `SiteVisitsPage.jsx` & `SiteVisitDetailPage.jsx` — render `<Navigate to="/" replace />` if user is `account`.
- `UserManagementCard.jsx` — admin can pick "Account (Read-only)" in the new-user form and switch any existing user to the `account` role.

### Verification (curl on production preview)
| Endpoint | account user expectation | result |
|---|---|---|
| `GET /api/projects` | 200 | ✅ 200 |
| `GET /api/dashboard/stats` | 200 | ✅ 200 |
| `GET /api/audits / clients / documents / payments / monthly-revenue` | 200 each | ✅ all 200 |
| `GET /api/site-visits` | 403 | ✅ 403 |
| `POST /api/projects` | 403 | ✅ 403 |
| `DELETE /api/projects/x` | 403 | ✅ 403 |
| `POST /api/auth/users` with `role:"hacker"` | 400 | ✅ "Role must be 'admin', 'draftsman', 'engineer' or 'account'" |

Frontend visual verification — account user lands on `/`, sees correct nav and hidden chart; admin user still sees compact chart at 245px card height.

### Session 20b — Account role refinement
User asked for two follow-ups on the account role:
1. **Hide SITE VISITS (7D) KPI card** on the dashboard for account users → `DashboardKPI` now accepts a `hideSiteVisits` prop, drops the grid from `md:grid-cols-5` to `md:grid-cols-4`, and skips the SV card.
2. **Make Projects fully editable** for account users (Create/Edit/Delete). Everything else (audits/clients/architects/payments/site visits) stays read-only/blocked.

**Backend (`/app/backend/auth.py`)** — middleware now permits POST/PUT/DELETE on `/api/projects` and `/api/projects/{id}/*` for the account role.

**Frontend** — `App.js` re-enables `/projects/new` and `/projects/:id/edit` for account; `Navbar.jsx` shows "New Project" button (still no Record Payment); `ProjectsPage.jsx` shows Edit/Archive/Delete/Invoice row buttons (no Pay) and the New Project + Export Excel header buttons (Import Historic stays hidden).

**Verified:** account user can POST → 200 (created CC-0145), PUT → 200, DELETE → 200. Still blocked: POST /payments → 403, POST /audits → 403, POST /clients → 403, GET /site-visits → 403. UI screenshot confirms 4-column KPI grid and full project action buttons.


- `GET /api/document-types` lists 18 types (no AUD-OFR).
- `POST /api/audits` with `{audit_offer:"MANUAL/AUD/2026/001"}` stores value as-is.
- Settings → User Management page HTML contains no "AUD-OFR" / "Audit Offer" strings.


---

## Session 20c — Remove Invoice/Archive globally + Account = Admin minus Site Visits

**Final shape of the account role:**
- Same as admin in every way EXCEPT:
  - `/api/site-visits*` blocked (403) and no Site Visits nav/route
  - SITE VISITS (7D) KPI card hidden (`hideSiteVisits` prop on `DashboardKPI`)
  - Monthly Revenue Chart hidden

**Global UI cleanup (all roles):**
- Removed per-project-row **Invoice PDF** download button (`btn-invoice-*`)
- Removed per-project-row **Archive** button (`btn-archive-*`)
- Removed Project Detail page **Invoice PDF** + **Archive** buttons (`detail-btn-invoice`, `detail-btn-archive`)
- Header "View Archived" toggle kept so legacy archived projects can still be restored

**Backend (`auth.py`):** Account write-blocking middleware simplified — only blocks `/api/site-visits*`. All other POST/PUT/DELETE on projects, payments, audits, clients, architects, documents allowed.

**Frontend:** App.js / Navbar.jsx / ProjectsPage.jsx / ProjectDetailPage.jsx all collapsed the special-cased `isAccount` branches; account now uses the admin code paths everywhere else.

### Verified
| Account user request | Expected | Actual |
|---|---|---|
| POST /api/payments | not 403 | ✅ 422 (validation) |
| POST /api/audits | 200 | ✅ 200 |
| POST /api/clients | 200 | ✅ 200 |
| POST /api/site-visits | 403 | ✅ 403 |
| GET /api/site-visits | 403 | ✅ 403 |
| UI: Settings nav | VISIBLE | ✅ |
| UI: Record Payment btn | VISIBLE | ✅ |
| UI: SITE VISITS KPI | HIDDEN | ✅ |
| UI: Monthly Revenue Chart | HIDDEN | ✅ |
| UI: Site Visits nav | HIDDEN | ✅ |
| UI: Invoice/Archive row btns | 0 | ✅ (was 89 each) |
| Admin UI: Detail page Invoice/Archive | REMOVED | ✅ |


---

## 2026-02-26 — Tax Invoices Enhancements + Monthly Statement (P0)

### What was implemented
1. **Row Color-Coding on Tax Invoices**: derived `payment_status` from balance (paid=green, partial=amber, pending=red) with row tint + inset left border and status chip beside invoice number.
2. **Advanced Filter Bar** on Tax Invoices list: `payment_status`, `month`, `year`, `from_date`, `to_date`, `client_id`, plus existing `q` search. Backend `GET /api/invoices/paginated` now returns `{data, total, summary}` with counts + payable/received/balance totals. Summary strip renders 7 tiles.
3. **Excel Export respects all filters**: `GET /api/invoices/export/excel` accepts the same params (backward-compatible with legacy `start_date`/`end_date`). Two new columns: **Balance (INR)** and **Payment Status**.
4. **Receipts collection** for Without-Bill / Cash / Non-GST collections:
   - Models: `Receipt`, `ReceiptIn` (date, client_id/name, project_id/name, description, amount, mode, reference, notes).
   - Auto-numbering: `CC-RCP-<FY>-####` per financial year via `counters` collection.
   - CRUD routes: `GET/POST /api/receipts`, `PUT/DELETE /api/receipts/{id}`.
5. **Monthly Statement** aggregation:
   - `GET /api/reports/monthly-statement?month=&year=` returns `billed[]` (tax invoices), `without_bill[]` (receipts), `payments[]` (project `payments` collection PLUS without-bill receipts, per user's request "payments should be fetched from project and invoice and all from month"), and `totals` block with by-mode grouping.
   - `GET /api/reports/monthly-statement/excel` — 4-sheet workbook.
   - `GET /api/reports/monthly-statement/pdf` — landscape PDF with 4 sections.
6. **Frontend**: New `MonthlyStatementPage.jsx` with month/year picker, 4 totals cards, Billed/Without-Bill/Payments tables, Record Receipt (Without Bill) modal with full form. Route `/monthly-statement` and "Statement" nav link added; "Monthly Statement" button on Tax Invoices header.
7. **Ops fix**: Added `DANGEROUSLY_DISABLE_HOST_CHECK=true` to `/app/frontend/.env` (CRA webpack-dev-server was rejecting the preview hostname after restart).

### Test outcome
- Backend: 21/21 pytest cases passed (filter combinations, status derivation with 0.5 tolerance, receipts CRUD, monthly statement aggregation, Excel/PDF exports, 400 on invalid month).
- Frontend: All key testids verified; row color-coding, summary strip, filter dropdowns, and Record Receipt modal all functional.

### New API endpoints
- `GET /api/invoices/paginated` — extended with `payment_status`, `month`, `year`, `from_date`, `to_date` params; response now `{data, total, summary}`.
- `GET /api/invoices/export/excel` — accepts same filters; adds Balance & Payment Status columns.
- `GET /api/receipts`, `POST /api/receipts`, `PUT /api/receipts/{id}`, `DELETE /api/receipts/{id}`.
- `GET /api/reports/monthly-statement`, `.../excel`, `.../pdf`.

### Backlog (P1/P2)
- P2: Email digest (Resend/SendGrid) for daily 7 AM summaries.
- P2: Per-project engineer assignment filtering (review).
- Refactor: split `server.py` (~13k lines) into `routes/`, `models/`, `services/`.
- Refactor: split `InvoicesPage.jsx` (~1.5k lines) into smaller components.
- Native mobile app (Expo/React Native) if PWA insufficient.

## 2026-02-26 (contd) — Bug Fix: Project search in Task modals
- **Issue**: In "New Engineering Task" (and Accounting Task) modal, the Project dropdown only matched project name/Job No — typing client name, architect name, or site location returned nothing.
- **Fix**: Option labels now include `name (Job/Code) — client_name — architect_name — site_location` (react-select filters on label). Applied to `EngineeringTasksPage.jsx` and `AccountingTasksPage.jsx`.
- **Verified by testing agent**: 7/7 checks passed (client/architect/site/job-no searches, selection + site autofill, accounting modal parity). Report: `/app/test_reports/iteration_2.json`.

## 2026-02-26 (contd) — Feature: "Due This Week" quick filter on Engineering Tasks
- **Backend**: `GET /api/tasks/paginated` now accepts `due_from` / `due_to` (inclusive range on `due_date`, next-day `$lt` for datetime safety).
- **Frontend**: Blue `DUE THIS WEEK` pill (`data-testid="filter-due-this-week"`) in the Engineering Tasks status-pill row; filters to current calendar week (Mon–Sun), combines with status pills (AND), removable chip in Active Filters bar, reset by Clear Filters.
- **Verified by testing agent**: backend 100%, frontend 100% including 390px mobile overflow check. Report: `/app/test_reports/iteration_3.json`. Seed tasks "DueFilter test - inside/outside week" left in DB for regression.

## 2026-02-27 — Receipt ↔ Project Sync + Architect in Client Selector
- **Receipt → Project sync**: A Without-Bill Receipt with a `project_id` now inserts a mirror row into the `payments` collection (`receipt_ref` field). Project's `received_amount`/`outstanding_amount`/`status` are re-computed on create/edit/delete via existing `_recalculate_project_received`, so Project Detail + Dashboard KPIs stay in sync. Edit with project-change reverses old project and applies to new. Delete reverts. Monthly Statement `payments` section filters out mirror rows to avoid double-counting.
- **Architects in Receipt "Client" dropdown**: MonthlyStatementPage now loads /api/architects; the receipt modal shows a unified **Client / Architect** list with `(Architect)` suffix on architect rows, and the Project dropdown filters by either `client_id` or `architect_id` so you can record a receipt against an architect's project too.
- **Verified by testing agent**: 4/4 backend pytest cases + full frontend flow. No double-counting on monthly statement. Report: `/app/test_reports/iteration_4.json`. Regression test file: `/app/backend/tests/test_iteration20_receipts_project_sync.py`.

## 2026-02-27 (contd) — Client Detail Merge: linked architects on Client Detail page
- **Backend**: `GET /api/clients/{id}` now returns an `architects` array — unique architects derived from the client's projects + audits (via `architect_id`), each with name/phone/email/company + `project_count` + `audit_count`, sorted by name.
- **Frontend**: `ClientDetailPage.jsx` has a new "Architects linked to {client}" card with a table (Name / Company / Phone / Email / Projects / Audits) and an "Open architect" button → `/architects/:id`. Empty state shows when none linked.
- **Verified by testing agent**: 100% backend (4/4 pytest) + 100% frontend incl. mobile overflow + regressions. Report: `/app/test_reports/iteration_5.json`. Regression test: `/app/backend/tests/test_client_detail_architects.py`.

## 2026-02-27 (contd) — Architect Detail Merge: clients brought by architect
- **Backend**: `GET /api/architects/{id}` now returns a `clients` array — unique clients aggregated from the architect's projects + audits (audits bridged via client_id), each with name/phone/email/company + project_count/audit_count + quoted_total/received_total/outstanding_total.
- **Frontend**: `ArchitectDetailPage.jsx` has a new "Clients brought by {architect}" card (Client / Company / Phone / Projects / Audits / Quoted / Received / Outstanding — red when >0) with "Open client" button → `/clients/:id`.
- **Bonus fix**: KPI cards on Architect Detail now wrap large INR values on mobile (were clipped, e.g. "₹ 37,62,000.0|0").
- **Verified by testing agent**: 100% backend + frontend. Report: `/app/test_reports/iteration_6.json`. Regression: `/app/backend/tests/test_architect_clients.py`.

## 2026-02-27 (contd) — Overdue pill + Receipt attachments
- **OVERDUE pill (Engineering Tasks)**: `GET /api/tasks/paginated` accepts `overdue=true` (due_date < today, status not done/cancelled) and always returns `total_overdue`. Red pill (`filter-overdue`) with live count, AND-combines with other pills, removable chip in Active Filters bar.
- **Receipt attachments**: GridFS bucket `receipt_attachments`. `POST/GET/DELETE /api/receipts/{id}/attachment` (images + PDF, max 10 MB, upload replaces old, receipt delete cascades). Frontend: attachment section in Record Receipt modal (choose file → uploads after save; View/Remove for existing), paperclip button per row in Without-Bill table opens attachment in a new tab.
- **Latent bug fixed**: monthly-statement `without_bill` rows now include `id`, `client_id`, `project_id`, `notes`, attachment fields — edit-from-statement previously would have hit `PUT /receipts/undefined`.
- **Verified by testing agent**: 11/11 backend pytest + full frontend incl. mobile. Report: `/app/test_reports/iteration_7.json`. Regression: `/app/backend/tests/test_iteration7_overdue_and_attachment.py`.

## 2026-06 — Bug Fix: Clients/Architects missing from Project form picker
- Root cause: `GET /api/clients` and `GET /api/architects` hard-capped results at 1000 (`to_list(1000)`), so clients beyond the first 1000 never reached the InlinePicker ("Showing 0 of 1000 clients").
- Fix: removed the cap on both list endpoints (`to_list(None)`). Verified with 1110 seeded clients → all returned, oldest client searchable in New Project form. Test data cleaned up.

## 2026-06 — Duplicate Client/Architect Warning + Recent Clients First
- Duplicate check (name / phone last-10-digits / email) BLOCKS save on POST+PUT /clients and /architects with structured 409 `{message, field, duplicate}`.
- New `DuplicateAlert` component: red "Duplicate <field> — not saved" banner; "Use existing" (InlinePicker popups on Project/Audit/Documents forms) or "Open existing" link (Clients/Architects pages).
- `GET /api/clients/recent?limit=5` — clients from newest projects/audits; InlinePicker shows "Recently used" section at top when search is empty.
- Testing: iteration_8.json — backend 12/12, frontend 7/7 passed.

## 2026-06 — Bug Fix: Invoice date reset on edit
- Root cause: InvoicesPage handleSubmit always sent `invoice_date = today`, even on edit (e.g. marking payment received), so saved/downloaded invoices showed the current date.
- Fix: edit form keeps original `invoice_date`; backend PUT /invoices/{id} always preserves existing invoice_date. Verified via curl + UI (CC > ARL > 058 kept 2026-09-26).

## 2026-06 — Feature: Invoice numbering settings (Tax + Proforma)
- Settings → "Tax Invoice Numbering" / "Proforma Invoice Numbering" cards (InvoiceSeriesCard.jsx): prefix, padding, next serial, toggles for Month / Financial Year / Project name, live preview; counters stay per-FY.
- Backend: `GET/PUT /api/invoices/series/{tax|proforma}`; config in `settings` collection (`invoice_series_<kind>`); generators refactored into `_next_invoice_no`; clash check refuses a starting serial already used by an existing invoice.
- Also fixed pre-existing lint blockers: SalesOrderCreatePage (undefined fetchSalesOrder → implemented edit load; removed non-existent UOMCreateModal), dead fetch* fallbacks in 12 list pages, missing X icon import.
- Testing: iteration_9.json — backend 10/10, frontend passed.

## 2026-06 — Feature: Admin-only invoice number edit
- Edit Invoice form shows an "Invoice Number (admin edit)" input for admins (read-only for other roles). PUT /invoices/{id} accepts `invoice_no`; non-admin change → 403; duplicate number → 400; linked payment records (`payments.invoice_no`) are re-pointed on rename. Verified via curl (admin OK, engineer 403) and UI (rename + restore).

## 2026-06 — Feature: Invoice → auto Accounting Task
- Creating a Proforma/Tax invoice auto-creates an accounting "Follow up payment — <kind> Invoice <no> (₹payable)" task (notes: client, date, payable/received/balance; contact from client; start_date=invoice date; follow-up date left blank; assigned_to_user_id = default accountant). Task fields `invoice_id`/`invoice_no` added to TaskOut.
- Invoice edit re-syncs task text and auto-marks done when fully paid (reverts to pending if unpaid); invoice_no rename propagates; invoice delete removes pending linked task (done tasks kept).
- Settings → "Invoice Follow-up Tasks" card (AccountingDefaultsCard.jsx) with GET/PUT /api/settings/accounting-defaults. Accounting Tasks table shows "Auto · Invoice" badge.
- Testing: iteration_10.json backend 11/11; badge bug (TaskOut stripped invoice_id) and Assign-To field fixed and self-verified.

## 2026-06 — Fix: Accounting Task Work/Notes limits removed
- AccountingTasksPage: removed 30-char Work and 120-char Notes limits (counter shows length only). Engineering Tasks limits untouched.
- Auto invoice tasks now get site_location = client address or "Office" so the required field does not block editing.

## 2026-06 — Change: paid invoices remove their follow-up task
- `_sync_invoice_task`: when received covers payable (balance 0) the linked accounting task is DELETED (not marked done); invoice gets `followup_task_closed` flag so the task is recreated if the balance reopens. Invoices already fully paid at creation get no task. Verified via curl lifecycle.

## 2026-06 — Feature: Partial payment chip on accounting task rows
- `_enrich_task` adds invoice_payable/received/balance for invoice-linked tasks (TaskOut fields). Accounting Tasks row shows "₹X of ₹Y received / ₹Z due" chip (amber when partly paid, red when nothing received). Verified desktop + mobile.

## 2026-06 — Engineering task statuses simplified + architect project link in invoices
- Engineering Tasks: status dropdown now only In Progress / Hold; separate green tick marks Done (badge + reopen button); PENDING pill replaced by HOLD pill. New engineering tasks default to "in progress". Backend accepts "hold", returns `total_hold`; startup migration converts engineering pending → in progress. Accounting Tasks untouched.
- Invoices: when Bill To is an architect, "Link to Project" lists that architect's projects (matched by architect_id, label shows client name).

## 2026-06 — Hold reason + architect bill totals
- Engineering Tasks: choosing Hold prompts (SweetAlert input) for a required reason; `PUT /tasks/{id}/status` accepts `hold_reason` (400 if missing on hold, cleared on other statuses); reason shown italic under the status pill and in the view modal (TaskOut.hold_reason).
- Invoices: Link to Project totals box now has data-testids and, for architect-billed invoices, a "Billed via Architect · Project client: X" note above Total/Received/Outstanding.

## 2026-06 — Payment Reminder Nudge (platform cron)
- `.emergent/crons.yml`: `payment-reminders` daily 09:30 IST → POST /api/cron/payment-reminders (bearer `WEBHOOK_CRON_SECRET` in backend/.env, constant-time compare, idempotent via `cron_runs`, work backgrounded; path whitelisted in auth._PUBLIC_PATHS).
- `_run_payment_reminders`: accounting tasks with invoice_id, not done/cancelled, follow_up_date <= today (IST), invoice balance > 0 → in-app + web-push notification (type `payment_reminder`) to assigned accountant (admins if unassigned); one reminder per follow-up date (`reminder_sent_for`). Bell links payment reminders to /accounting-tasks.
- Verified: 401 on bad auth, 202 accept/duplicate, reminder created once and deduped on second run.

## 2026-06 — Ledger export (Client/Architect) + IGST
- `GET /api/clients/{id}/ledger/export` (rewritten) and new `GET /api/architects/{id}/ledger/export` → 2-sheet XLSX via `_build_contact_ledger_xlsx`: "Work Items" (projects+audits, quoted/received/outstanding, totals) and "Transactions" (tax invoices debit, payments & audit payments credit, running balance). "Export Ledger" button on Client/Architect detail pages.
- IGST: `InvoiceIn.gst_type` (auto|cgst_sgst|igst); `_resolve_gst_type` auto-detects inter-state from place_of_supply / client GSTIN state code vs company (27 Maharashtra). PDF HSN table renders a merged IGST column; form shows GST Type select with detected value + IGST line in summary.
- pymupdf added to requirements (used only for PDF verification).

## 2026-06 — GST Summary Report
- `GET /api/reports/gst-summary?fy=2026-27` (+ `/excel`): FY Apr–Mar month-wise taxable, CGST, SGST, IGST, totals and invoice-wise breakup for TAX invoices only (uses `_resolve_gst_type`). New page `/gst-summary` (GstSummaryPage.jsx) with FY selector, KPIs, month table, collapsible invoice list, Excel export; nav link "GST" next to Statement (desktop + mobile).

## 2026-06 — Payment edit + bulk task creation
- `PUT /api/payments/{id}` (amount/date/notes; refuses invoice/receipt mirror rows) recalculates project received/outstanding and logs "PAYMENT EDITED". Project Detail payment rows have a pencil Edit button (modal) for manual payments.
- `POST /api/tasks/bulk` {tasks:[TaskIn]} → per-item results. New `BulkTaskModal` ("Add Multiple" button on Engineering + Accounting Tasks) with two modes: one row per task (project/work/assignee/date) and same task copied to ticked projects (searchable list, select-all).

## 2026-06 — Payment edit history + audit payment edit
- `PUT /api/audit-payments/{id}` (amount/date/notes) with `_recalculate_audit_received` (sum of audit_payments → received/outstanding/status) and "PAYMENT EDITED" activity. Pencil button + modal on Audit Detail payment rows.
- Both payment update endpoints push `edit_history` entries {at, by_username, old/new amount, date, notes}; `PaymentEditBadge` shows an amber "Edited (old → new)" chip with full history in the hover tooltip on Project and Audit payment rows.

## 2026-06 — Dashboard hide/show toggles
- Projects page (admin): "Hide/Show Summary" and "Hide/Show Revenue Chart" buttons above KPI cards & Monthly Revenue chart. Preference persisted in localStorage (`cc_hidden_widgets`). Verified via screenshot (hide, reload persists, restore).
- Bulk Task modal (Eng + Accounting) no longer closes on outside click (`closeOnOverlay={false}` on shared Modal); only X / Cancel / Esc close it. Verified via screenshot.
- Bulk Task modal: "Discard these tasks?" inline confirm (Keep editing / Discard) when closing via X, Cancel or Esc with any filled row/field; empty form closes directly. Verified via screenshot.
- Tax/Proforma invoice Bill-To client search now matches client name, company/firm name or GSTIN; company shown under name in dropdown; typing exact company name + blur also selects the client. Verified via screenshot.
- Outside-click no longer closes: New/Edit Engineering Task, New/Edit Accounting Task, Structural Audit Edit Task, Record Payment, Edit Payment (project & audit) modals (`closeOnOverlay={false}`).
- Bulk Task modal (rows mode): "Assign all tasks to the same person" tick + dropdown; fills all rows, locks per-row assignee, new rows inherit. Verified via screenshot.
- Bulk Task modal: "Same due/follow-up date for all" tick + date input (locks per-row dates, new rows inherit); per-row Duplicate (copy icon) clones work/assignee/date right below with empty project. Verified via screenshot.
- Bulk Engineering Task modal: Work field now uses the same CreatableSearchableSelect with all 12 WORK_OPTIONS (Foundation Plan … Quantity) as the single task form; custom text still allowed. (Previous datalist rendered objects → options were broken.) Accounting bulk keeps free-text work.
- Settings → "Engineering Work List" card (WorkOptionsCard): add/remove/reorder work dropdown options; GET/PUT /api/settings/work-options (admin write; defaults to the original 12 when unset). EngineeringTasksPage single + bulk forms now load options from API. Verified e2e via screenshot.
- Work List card: click an option name to rename inline (Enter/blur saves to draft, Esc cancels, duplicate guard); Save persists. Verified via screenshot.
- Tax & Proforma invoice list: company name (client_company) shown in grey below client name in the Client column. Verified via screenshot.
- Invoice list search (/invoices/paginated q=) now also matches client_company. Placeholder updated. Verified via curl.

## 2026-06 — Daily backup by email
- Emergent managed email (Resend proxy) via backend/emailer.py (guardrail gate, from_name=EMAIL_FROM_NAME). .env: EMERGENT_EMAIL_KEY, EMAIL_FROM_NAME.
- backup.py: every backup now also stored zipped in GridFS bucket `backups` (retention BACKUP_RETENTION_COUNT); export now includes invoices, receipts, tasks, settings, auth_config, sales_tax_templates, tax_categories, and keeps `_id` for counters/settings/auth_config so they restore; restore accepts .json or .zip.
- Endpoints: GET/PUT /api/backup/email-settings (admin; stores email, enabled, app_url from frontend origin), POST /api/backup/email-now (admin), GET /api/backup/files/{id}/download?token= (public, HMAC-signed 7-day link), GET /api/backup/download-latest now serves zip from GridFS. Cron POST /api/cron/daily-backup (WEBHOOK_CRON_SECRET) at 06:00 IST in .emergent/crons.yml.
- Settings → "Daily Backup by Email" card (BackupEmailCard): email, on/off, Save, Send backup now, Download backup (.zip), last emailed/error.
- Verified: send-now returned email id (to delivered@resend.dev test address), signed link downloads zip w/o login, tampered token 403, cron 202 + unauth 401, zip restore preview OK. Recipient address left EMPTY for the user to fill in Settings.
- Backup failure alert: scheduled backup-email failure inserts `backup_failed` notification for every admin; bell turns red/pulses while unread, row shown red with warning icon and links to /settings. Verified via forced failure + screenshot; test data cleaned.
- Daily Backup card: "Last 7 backup emails" table (date, size, sent to, manual/scheduled) via GET /api/backup/email-history. Verified via screenshot.
- Site Visit PDF photos: 2x2 grid, max 4 photos per page, cells sized to fill the full area between header and letterhead footer (images keep aspect ratio, centered; caption centered below). 1–2 photos → single row full height; a lone photo spans full width. Verified by rendering PDF.
- Site Visit PDF photos: smart cover-crop (centre crop up to 45% of a side) so photos fill the cell edge-to-edge; wider mismatches stay whole & centred. "Photo N — caption" label under each image (numbering continues across pages). Verified by rendering PDF.
- Site Visit form: photos reorderable by drag-and-drop (desktop) or ‹ › buttons (mobile); "Photo N" badge on each card. PDF observations: "Photo 2", "photo 1 & 3", "Photos 2-4" auto-highlighted bold green; observation text now XML-escaped. Verified via PDF render + screenshots.
- Site Visit form: per-photo "List ▾" picker fills caption from checklist item names; per-observation "Photo ▾" picker appends "(see Photo N)" (or "See Photo N: " when empty). Verified via screenshots (desktop + mobile).
- Caption memory: GET /api/site-visits/caption-suggestions (distinct past captions, most used first, case-insensitive). Photo caption "List ▾" picker now has "Checklist items" + "Used before" groups. Verified via curl + browser.

## 2026-06 — Invoice discount + bulk task delete
- Tax & Proforma invoices: one overall discount (₹ or %) before GST. Fields discount_type/discount_value on InvoiceIn; backend `_invoice_base()` used by all 6 computation sites (status/payable, create, update, payment sync, PDF, GST summary). PDF shows a "Discount (10%)" negative row in the items table so TOTAL row reconciles. Frontend Calculations Summary: Gross → Discount box (₹/% toggle + input) → Taxable Base; list payable also discount-aware; convert proforma→tax carries discount.
- Bulk delete tasks (admin only): POST /api/tasks/bulk-delete {ids} (max 500). Engineering + Accounting task tables: checkbox column + select-all header (admin only), sticky green bar "N selected · Clear · Delete selected" with Swal confirm. Shared component components/TaskBulkSelect.jsx.
- Verified: curl (discount amounts, PDF text, engineer 403, admin deletes 2) + browser screenshots.
- Bulk task actions (admin): POST /api/tasks/bulk-status {ids,status,hold_reason} (in progress/hold/done/cancelled; hold requires reason) and POST /api/tasks/bulk-assign {ids,assigned_to_user_id} (notifies new assignee once). Selection bar now has Mark Done · Hold… (inline reason) · In Progress · Reassign to… dropdown (Swal confirm) · Clear · Delete. Verified via curl + browser; test tasks reverted/cleaned.
- Bulk due date (admin): POST /api/tasks/bulk-due-date {ids, mode:set|shift, date|days}; shift skips tasks with no due date (reports skipped). Bar "Due date…" panel: Set to <date> or shift by ± days.
- Select across pages: selections persist across pagination (select-all header toggles only the current page's rows); bar shows "Select all N matching" link that fetches all ids for the current filters. Verified via curl + browser.
- Monthly Revenue chart: added `invoice_amount` series — received_amount of invoices with no project_id (bucketed by invoice_date, since no receipt date is stored); amber "Other invoices (not linked to a project)" stacked bar + tooltip row; total_received includes it. Verified via API + screenshot.
- Site Visit PDF letterhead replaced: backend/assets/letterhead.pdf regenerated from user's new footer band (assets/letterhead_footer.png, "CREATOR RCC CONSULTANT LLP", project@creatorconsultant.net); old file kept as letterhead_old_backup.pdf. LH_BOTTOM_RESERVE 46→57mm. PDF filename now "{job_no or project_code} - Plot {plot_no} - DD-MM-YYYY.pdf". Verified by rendering.
- Monthly Revenue chart: "Other invoices" series REMOVED again at user request (projects + audits only).
- Site visits: new `project_visit_no` (per-project running number 1,2,3…) set on create; legacy visits get it derived from creation order (and persisted) when their PDF is generated. PDF header shows "VISIT NO. n" with small "Ref SV-xxxx" beneath; visits without a project still show the SV code. Verified via API + PDF render; test visits deleted and SV counter reset.
- project_visit_no: startup backfill (idempotent) for legacy visits; shown as "Visit N" (SV code small beneath) in Site Visits list (card + table, header "Visit No.") and Project detail (pinned + table). PDF filename now "{job} - Plot {plot} - Visit {n} - DD-MM-YYYY.pdf". Verified via API + screenshot.
- BUGFIX: Task tables (Accounting + Engineering) — Actions column pinned to the right edge (`cc-sticky-right`, position: sticky, inset shadow) so edit/view/delete are always visible without using the bottom horizontal scrollbar. Toolbar (search/filter/add multiple/new task) now wraps at tablet width (no page overflow at 768px). Verified by testing_agent (iteration_11) + screenshot.
- Accounting Tasks table made compact so all columns incl. Actions fit at ~1580px: `.cc-table-compact` (tighter padding), Site/Contact Name clamped to 2 lines (tooltip), Contact No & dates nowrap, 2-digit year, Work cell max-w 260px, Assign By hidden below xl. Verified: table 1514px fits wrapper at 1580 viewport; Actions pinned when it does overflow (1280).
- BUGFIX: bulk Due date on Accounting tasks did nothing — endpoint wrote `due_date` but accounting uses `follow_up_date`; now per-category (set + shift). Also TaskBulkSelect toasts switched from sonner → react-toastify (app only mounts react-toastify), so bulk actions now show success/error toasts. Verified by testing_agent iteration_12 (backend pytest + UI).
- Site Visits page (admin only): "Team Visits This Month" card (TeamSvMonthlyCard) via GET /api/dashboard/sv-team-monthly?month= — weekly stacked draft/submitted totals for ALL engineers, month selector (12 months), per-engineer rows (bar, total, submitted/draft) expandable to that engineer's visit list (date, project code, Visit N, title, status, Open link). Non-admins get 403 and don't see the card. Verified via curl + screenshot.
- Engineer filter: Team card rows have a "Filter list" chip → sets ?engineer=&engineer_name=&month= in URL; /api/site-visits/paginated now accepts engineer_id & month (YYYY-MM). Green banner "Showing visits by X in Month" with "Show all visits" clears. Verified via browser (omkar May 2026 → 8 rows).

## 2026-06 — Other Income (cash not linked to project/document)
- Backend: `other_income` collection; GET/POST /api/other-income (month filter, total), PUT /api/other-income/{id}, DELETE (admin). Engineers denied. Monthly Revenue adds `other_amount` series (by received_date); total includes it.
- Frontend: /other-income page (nav "Other Income", non-engineers): month filter, total card, table with edit (pencil) & admin delete, "Add Income". Record Payment modal (Projects toolbar) has toggle "Project payment | Other income (no project)" with Received from / Mode / Amount / Date / Notes. Chart: amber "Other income (cash, no project)" series + tooltip row.
- Tester fixes: modal resets otherMode/from/mode on open; App.js uses useLocation so the global Record Payment button shows on /projects too.
- Verified by testing_agent iteration_13 (9/9 backend, full UI, cleanup done).


## 2026-12 — Other Income categories
- `category` field on other_income: consultancy_fee | site_charge | misc (unknown → misc; old rows default misc). GET /api/other-income accepts `category` filter and returns `by_category` [{key,label,total}] + `grand_total` (totals computed over the month, before category filter).
- UI: Category select in Record Other Income modal + Edit modal; Category column with coloured pill; 4 clickable total cards (All / per category with % share) that filter the table; "Showing X · Clear" note.
- Self-tested via curl + Playwright (create with category, totals, filter, bogus category → misc); test rows deleted.

## 2026-12 — Invoices: menu search, 30 descriptions, multi-project per description
- Invoices menu (/invoices dashboard view): global search box (≥2 chars, debounced) hits GET /api/invoices/paginated without `type` → Tax + Proforma together; results show type badge, no, date, client/company, payable (`payable_amount` now returned per row); Open → list with search prefilled; Edit → form. Search also matches items.service_description.
- Items: MAX 30 (backend 400 + frontend "Add Description" button disabled, n/30 counter, #n badge, stable _key).
- Per-description project links: InvoiceItem.project_links = [{project_id, amount}] (taxable share). Backend `_validate_invoice_items` (sum must equal line total ±0.5, no duplicate project, ≤30 items). `_invoice_project_shares` → per-project payable (amount × payable/gross) and taxable (× base/gross, discount-aware); line links take priority over invoice-level project_id (fallback unchanged). `_sync_invoice_payments` creates/updates/deletes one auto payment per project keyed by invoice_no (used by create/update; delete removes all). Client/architect ledgers include invoices linked via items.project_links. PDF unchanged (user choice).
- UI: ItemProjectLinks.jsx (toggle → react-select add project, per-project ₹ input, Split equally, Allocated X of Y ✓/red), note in "Link to Project" card when line links exist; links cleared when client changes; validation error → toast + scroll to the bad line.
- Verified: curl (400s, 6480/9720 split, re-sync on edit, cleanup on delete) + testing_agent iteration_14 (13/14; the 3 reported issues fixed afterwards and self-checked).

- 2026-12: Tax & Proforma lists have a "Projects" column (hidden <md) with chips of job no./project code from per-line links (or invoice-level project as fallback); testid invoice-projects-<id>.

## 2026-12 — Revenue Statement Excel
- GET /api/reports/revenue-statement/excel?from_month=YYYY-MM&to_month=YYYY-MM (admin/account only via _deny_engineer; max 36 months; same sources/bucketing as /dashboard/monthly-revenue). Summary sheet + one sheet per month, "-" for empty cells, TOTAL rows. Button (RevenueStatementButton.jsx) beside Hide/Show Summary + Revenue Chart on /projects (admin only), default range = April of current FY → current month, uses downloadFile(). Verified: Summary totals == chart per month and grand total; browser download OK; engineer 403.

- 2026-12 fix: invoice PDF (_build_invoice_document_pdf) now paginates the services table — rows pre-measured, greedy page fill, bottom blocks (TOTAL/math/HSN/words/footer) anchored on the last page; continuation pages get a compact header (company, inv no, date, bill-to), "Page x of y", "Continued on next page…". 30 descriptions → 2 pages, 1-item invoices unchanged.

- 2026-12 prod fix: revenue-statement excel crashed (500) in production on mixed tz-aware/naive dates (`TypeError: can't compare offset-naive and offset-aware datetimes` in sort). bucket_of() now normalizes naive → UTC. Reproduced in preview with a tz-aware probe row → 200. RevenueStatementButton toast now shows detail + HTTP status.

- 2026-12-18: cherry-picked GitHub commit 0d78950 (rutvijptl87/Project) — BILL TO client/company name in Roboto-Bold on invoice PDF; notification bell shows date+time via new formatDateTime() in lib/format.js. Only those 3 files changed.

## 2026-12-23
- Cherry-picked afcc56f, 187592e, de156a1 from rutvijptl87/Project (client page Site Visits card, "Not linked to a project" filter, auto-link by job no.); bebf848 already present.
- Site visit auto-link now matches project Job No OR Project Name (unique match only); startup backfill links existing unlinked visits by job no. and assigns per-project visit number.
- Fixed missing selectedIds state in SalesOrdersPage.jsx (lint blocker).
- Pending: confirm on production (job 3444) after redeploy.
