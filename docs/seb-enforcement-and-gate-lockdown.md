# Safe Exam Browser (SEB) Enforcement & Gate Lockdown

## Overview
This document explains how Safe Exam Browser (SEB) enforcement works in Conlatus, what caused standard Chrome to remain unblocked despite setting `BYPASS_SEB_CHECK=false`, and how the issue was resolved across client and server layers.

---

## 1. Root Cause Analysis

When attempting to enforce Safe Exam Browser by setting `BYPASS_SEB_CHECK=false`, candidate sessions in Google Chrome still opened without prompting for SEB due to three distinct issues:

1. **Rogue Local Env File (`frontend/.env.local`)**:
   Next.js gives `.env.local` precedence over parent `.env` files. A legacy `frontend/.env.local` existed containing `NEXT_PUBLIC_BYPASS_SEB_CHECK=true`. Consequently, the Next.js client runtime ignored the root `.env` and hardcoded bypass mode to active.

2. **Decoupled Bypass Flags**:
   The backend had both `BYPASS_SEB_CHECK` and `DEV_SKIP_SEB=true`. In `backend/core/config.py`, `is_seb_bypassed` was evaluated as `self.BYPASS_SEB_CHECK or self.DEV_SKIP_SEB`. When `BYPASS_SEB_CHECK` was turned to `false`, `DEV_SKIP_SEB` remained `true`, leaving the backend open.

3. **Missing SEB Gate on Root Interview Route**:
   The `/interview/[code]` page properly mounted `<SebGate />`, but the generic `/interview` entry portal lacked the `isSEB()` check, allowing direct entry in standard browsers.

---

## 2. Technical Architecture & Resolution

### A. Removal of `frontend/.env.local` & Strict Root Sync
- Deleted `frontend/.env.local`.
- Updated `frontend/next.config.mjs` to dynamically parse the single canonical root `.env` (`../.env`) and inject `NEXT_PUBLIC_BYPASS_SEB_CHECK`, `NEXT_PUBLIC_API_URL`, and `NEXT_PUBLIC_SEB_CONFIG_HOST` into Next.js client bundles at compile time.

### B. Route-Level Lockdown (`/interview` & `/interview/[code]`)
In both `frontend/src/app/interview/page.tsx` and `frontend/src/app/interview/[code]/page.tsx`:
- Invokes `isSEB()`, which verifies:
  1. `NEXT_PUBLIC_BYPASS_SEB_CHECK === "true"`
  2. `navigator.userAgent.toLowerCase().includes("seb")`
  3. `?via=seb` query parameter.
- If running in standard Chrome with bypass disabled, renders `<SebGate code={code} />`.

### C. Safe Exam Browser Launch Mechanism
Web browsers like Google Chrome cannot natively launch external applications without user interaction. When a candidate opens Chrome:
1. Chrome displays the **SebGate** interface indicating that Safe Exam Browser is strictly required.
2. The candidate clicks **"Open in Safe Exam Browser"**, which triggers the custom protocol link:
   `seb://localhost:8000/seb/config.seb`
3. Windows/macOS prompts the user to launch **Safe Exam Browser**.
4. SEB opens in fullscreen kiosk lockdown mode, queries `GET /seb/config.seb`, and navigates to the interview with verified HTTP headers (`x-safeexambrowser-configkeyhash`).

