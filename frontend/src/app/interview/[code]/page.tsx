"use client";

import React, { use, useEffect, useState } from "react";
import CandidateInterviewPage from "../page";
import SebGate from "@/components/interview/SebGate";
import { isSEB } from "@/lib/seb";

export default function CandidateDirectCodePage({
  params,
}: {
  params: Promise<{ code: string }>;
}) {
  const resolvedParams = use(params);
  const code = resolvedParams?.code || "";

  // isSEB() reads navigator.userAgent and env bypass flags (client-side only)
  const [sebDetected, setSebDetected] = useState<boolean | null>(null);

  useEffect(() => {
    setSebDetected(isSEB());
  }, []);

  // Avoid flash of content while checking environment
  if (sebDetected === null) {
    return (
      <div className="flex h-screen items-center justify-center bg-[#050505]" />
    );
  }

  // Not inside SEB and not in bypass mode -> Show branded SEB gate
  if (!sebDetected) {
    return <SebGate code={code} />;
  }

  // Inside SEB or Bypass active -> Proceed to interview onboarding flow
  return <CandidateInterviewPage initialCode={code} />;
}
