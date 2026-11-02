# Devlog: Cracking the Case of the Stealthy Bypass 🛡️🕵️‍♂️

**Date:** November 2, 2026  
**Mood:** Laser-focused, victorious, and ready for defense day.  
**Soundtrack:** Heavy 80s synth basslines.  

---

### The Mystery: "I turned off bypass, why is Chrome still opening?!" ☕

Here was the situation: you diligently open your `.env` file, flip `BYPASS_SEB_CHECK=false`, paste in your cryptographic `SEB_CONFIG_KEY` hash, open Chrome... and boom: the interview page cheerfully greets you right inside Chrome without any complaint! No lockdown screen, no SEB prompt. What gives?!

We did a full audit across both backend and frontend layers to track down why the gate wasn't clamping shut. Here's what we discovered under the hood:

---

### The Culprits 🔍

1. **The Secret Override (`frontend/.env.local`):**  
   Tucked away inside the `frontend/` directory was an old `.env.local` file with `NEXT_PUBLIC_BYPASS_SEB_CHECK=true`. In the Next.js framework, `.env.local` takes absolute priority over any environment variables passed in from parent directories. So while your root `.env` said `false`, the client browser bundle was being compiled with `true`!
2. **The Sneaky Alias (`DEV_SKIP_SEB`):**  
   In the backend `core/config.py`, `is_seb_bypassed` was evaluated as:  
   `return bool(self.BYPASS_SEB_CHECK or self.DEV_SKIP_SEB)`.  
   Even with `BYPASS_SEB_CHECK=false`, `DEV_SKIP_SEB` was still sitting at `true`, keeping FastAPI's SEB middleware completely wide open!
3. **The Unprotected Route (`/interview`):**  
   While `/interview/[code]` had the `<SebGate />` component wired up, the root `/interview` portal didn't check `isSEB()` at all before rendering the entry form.

---

### The Fix 🛠️

1. **Purged `frontend/.env.local`**: Next.js now reads exclusively from the single canonical root `.env` via dynamic parsing in `frontend/next.config.mjs`.
2. **Synchronized All Three Flags in `.env`**:
   ```env
   BYPASS_SEB_CHECK=false
   DEV_SKIP_SEB=false
   NEXT_PUBLIC_BYPASS_SEB_CHECK=false
   SEB_CONFIG_KEY=44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a
   ```
3. **Locked Down the Root `/interview` Route**: Added `isSEB()` verification and `<SebGate />` fallback to `frontend/src/app/interview/page.tsx`.

---

### How to Conduct the Interview in SEB Now 🚀

Remember: Chrome **cannot** physically transform itself into Safe Exam Browser. When you navigate to `http://localhost:3000/interview` in Chrome:
1. Chrome will now display the **Conlatus Safe Exam Browser Required** screen.
2. Click the big violet **"Open in Safe Exam Browser"** button.
3. Windows will ask to open the `seb://` link, launching Safe Exam Browser in locked-down kiosk mode.
4. If you ever need to quickly debug in Chrome again without launching SEB, just flip `BYPASS_SEB_CHECK=true`, `DEV_SKIP_SEB=true`, and `NEXT_PUBLIC_BYPASS_SEB_CHECK=true` in `.env` and restart!

All 4 SEB unit tests pass with flying colors. We are locked, loaded, and 100% presentation ready! 🎯

