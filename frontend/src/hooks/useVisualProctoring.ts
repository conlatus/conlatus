"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import { FaceLandmarker, FilesetResolver } from "@mediapipe/tasks-vision";
import { API_BASE_URL as DEFAULT_API_BASE_URL } from "@/lib/config";

// Suppress normal TensorFlow Lite / MediaPipe C++ stderr INFO logs from triggering Next.js error overlay
if (typeof window !== "undefined" && !(window as any).__mediapipe_log_intercepted) {
  (window as any).__mediapipe_log_intercepted = true;
  const originalError = console.error;
  console.error = (...args: any[]) => {
    if (
      typeof args[0] === "string" &&
      (args[0].startsWith("INFO:") || args[0].includes("Created TensorFlow Lite"))
    ) {
      console.info(...args);
      return;
    }
    originalError.apply(console, args);
  };
}

export type VisualStatus = "focused" | "looking_away" | "alert";

export interface WarningAlert {
  type: "EYES_OFF_SCREEN" | "NO_FACE" | "MULTIPLE_FACES" | "HEAD_DOWN";
  title: string;
  description: string;
}

export interface ProctoringState {
  status: VisualStatus;
  message: string;
  faceCount: number;
  isModelReady: boolean;
  integrityScore: number;
  warningAlert: WarningAlert | null;
}

export interface TelemetryEvent {
  event_type: "NO_FACE_IN_FRAME" | "MULTIPLE_FACES_DETECTED" | "OFF_SCREEN_GAZE" | "HEAD_DOWN";
  severity: "low" | "medium" | "critical";
  duration_seconds: number;
  timestamp: string;
  metadata?: Record<string, any>;
}

interface UseVisualProctoringProps {
  videoRef: React.RefObject<HTMLVideoElement | null>;
  canvasRef?: React.RefObject<HTMLCanvasElement | null>;
  sessionId: string | null;
  token?: string;
  isEnabled: boolean;
  apiBaseUrl?: string;
}

// MediaPipe 478 Landmark Indices
const LEFT_EYE_INNER = 133;
const LEFT_EYE_OUTER = 33;
const LEFT_IRIS = 468;

const RIGHT_EYE_INNER = 362;
const RIGHT_EYE_OUTER = 263;
const RIGHT_IRIS = 473;

const NOSE_TIP = 1;
const MID_EYES = 168;
const CHIN = 152;
const LEFT_CHEEK = 234;
const RIGHT_CHEEK = 454;

/**
 * Draws HUD biometric bounding box and eye tracking reticles over the video
 */
function drawHUD(
  canvas: HTMLCanvasElement,
  video: HTMLVideoElement,
  faces: any[],
  status: VisualStatus,
  isGazeOffScreen: boolean,
  isHeadDown: boolean
) {
  if (canvas.width !== video.videoWidth || canvas.height !== video.videoHeight) {
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
  }
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  if (faces.length === 0) {
    // Face not visible: Draw center target guide box
    const guideW = w * 0.4;
    const guideH = h * 0.55;
    const guideX = (w - guideW) / 2;
    const guideY = (h - guideH) / 2;

    ctx.save();
    ctx.strokeStyle = "rgba(244, 63, 94, 0.75)";
    ctx.lineWidth = 2.5;
    ctx.setLineDash([8, 6]);
    ctx.beginPath();
    ctx.roundRect(guideX, guideY, guideW, guideH, 16);
    ctx.stroke();

    ctx.setLineDash([]);
    ctx.fillStyle = "rgba(244, 63, 94, 0.95)";
    ctx.font = "bold 13px ui-sans-serif, system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.save();
    ctx.translate(w / 2, guideY - 12);
    ctx.scale(-1, 1);
    ctx.fillText("POSITION FACE IN FRAME", 0, 0);
    ctx.restore();
    ctx.restore();
    return;
  }

  // Draw face bounding box and eye tracking for each face
  faces.forEach((lm: any, faceIndex: number) => {
    let minX = 1;
    let maxX = 0;
    let minY = 1;
    let maxY = 0;
    for (let i = 0; i < 468; i++) {
      const pt = lm[i];
      if (pt) {
        if (pt.x < minX) minX = pt.x;
        if (pt.x > maxX) maxX = pt.x;
        if (pt.y < minY) minY = pt.y;
        if (pt.y > maxY) maxY = pt.y;
      }
    }

    const padX = (maxX - minX) * 0.12;
    const padY = (maxY - minY) * 0.14;
    const boxX = Math.max(0, (minX - padX) * w);
    const boxY = Math.max(0, (minY - padY) * h);
    const boxW = Math.min(w - boxX, (maxX - minX + padX * 2) * w);
    const boxH = Math.min(h - boxY, (maxY - minY + padY * 2) * h);

    const isPrimary = faceIndex === 0;
    const isMultiFace = faces.length > 1;

    let primaryColor = "#10b981"; // Emerald
    let glowColor = "rgba(16, 185, 129, 0.35)";
    let label = "FACE VERIFIED";

    if (isMultiFace) {
      primaryColor = isPrimary ? "#f59e0b" : "#ef4444";
      glowColor = isPrimary ? "rgba(245, 158, 11, 0.4)" : "rgba(239, 68, 68, 0.5)";
      label = isPrimary ? "CANDIDATE (PRIMARY)" : "UNAUTHORIZED PERSON";
    } else if (isHeadDown || isGazeOffScreen) {
      primaryColor = "#f59e0b"; // Warning amber
      glowColor = "rgba(245, 158, 11, 0.4)";
      label = isHeadDown ? "HEAD DOWN DETECTED" : "EYES OFF-SCREEN";
    }

    ctx.save();
    ctx.strokeStyle = primaryColor;
    ctx.lineWidth = 2.5;
    ctx.shadowColor = glowColor;
    ctx.shadowBlur = 8;

    const cornerSize = Math.min(boxW, boxH) * 0.22;

    // Corner brackets
    ctx.beginPath();
    ctx.moveTo(boxX, boxY + cornerSize);
    ctx.lineTo(boxX, boxY);
    ctx.lineTo(boxX + cornerSize, boxY);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(boxX + boxW - cornerSize, boxY);
    ctx.lineTo(boxX + boxW, boxY);
    ctx.lineTo(boxX + boxW, boxY + cornerSize);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(boxX, boxY + boxH - cornerSize);
    ctx.lineTo(boxX, boxY + boxH);
    ctx.lineTo(boxX + cornerSize, boxY + boxH);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(boxX + boxW - cornerSize, boxY + boxH);
    ctx.lineTo(boxX + boxW, boxY + boxH);
    ctx.lineTo(boxX + boxW, boxY + boxH - cornerSize);
    ctx.stroke();

    // Subtle dashed edge
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    ctx.strokeRect(boxX, boxY, boxW, boxH);
    ctx.setLineDash([]);

    // Header Label Tag (drawn left-to-right, un-inverted under CSS -scale-x-100)
    ctx.fillStyle = primaryColor;
    ctx.font = "bold 11px ui-sans-serif, system-ui, sans-serif";
    const labelW = ctx.measureText(label).width + 16;
    const tagX = Math.max(0, boxX + boxW - labelW);
    ctx.fillRect(tagX, Math.max(0, boxY - 20), labelW, 18);

    // Cancel out CSS -scale-x-100 so label text renders upright and left-to-right
    ctx.save();
    ctx.translate(boxX + boxW, 0);
    ctx.scale(-1, 1);
    ctx.fillStyle = "#ffffff";
    ctx.fillText(label, 8, Math.max(13, boxY - 7));
    ctx.restore();

    ctx.restore();
  });
}

export function useVisualProctoring({
  videoRef,
  canvasRef,
  sessionId,
  token,
  isEnabled,
  apiBaseUrl = DEFAULT_API_BASE_URL,
}: UseVisualProctoringProps) {
  const [proctoringState, setProctoringState] = useState<ProctoringState>({
    status: "focused",
    message: "Initializing camera check...",
    faceCount: 0,
    isModelReady: false,
    integrityScore: 100,
    warningAlert: null,
  });

  const landmarkerRef = useRef<FaceLandmarker | null>(null);
  const animFrameId = useRef<number | null>(null);
  const lastInferenceTime = useRef<number>(0);

  // Anomaly tracking timers
  const anomalyStartTimes = useRef<Record<string, number>>({});
  const bufferedEvents = useRef<TelemetryEvent[]>([]);
  const penaltyDeduction = useRef<number>(0);

  // 1. Initialize Google MediaPipe FaceLandmarker ONCE on mount
  useEffect(() => {
    let isCancelled = false;

    async function initModel() {
      if (landmarkerRef.current) return;
      try {
        const origin = typeof window !== "undefined" ? window.location.origin : "";

        let fileset;
        try {
          fileset = await FilesetResolver.forVisionTasks(`${origin}/mediapipe`);
        } catch (localWasmErr) {
          console.warn("[VisualProctoring] Local wasm load failed, trying CDN fallback:", localWasmErr);
          fileset = await FilesetResolver.forVisionTasks(
            "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@1.2.0/wasm"
          );
        }
        if (isCancelled) return;

        const modelUrl = `${origin}/mediapipe/face_landmarker.task`;

        let landmarker: FaceLandmarker;
        try {
          landmarker = await FaceLandmarker.createFromOptions(fileset, {
            baseOptions: {
              modelAssetPath: modelUrl,
              delegate: "GPU",
            },
            outputFaceBlendshapes: false,
            outputFacialTransformationMatrixes: false,
            runningMode: "VIDEO",
            numFaces: 2,
          });
        } catch (gpuErr) {
          console.warn("[VisualProctoring] GPU delegate unavailable, trying CPU:", gpuErr);
          try {
            landmarker = await FaceLandmarker.createFromOptions(fileset, {
              baseOptions: {
                modelAssetPath: modelUrl,
                delegate: "CPU",
              },
              outputFaceBlendshapes: false,
              outputFacialTransformationMatrixes: false,
              runningMode: "VIDEO",
              numFaces: 2,
            });
          } catch (modelErr) {
            console.warn("[VisualProctoring] Local model load failed, trying online CDN model:", modelErr);
            landmarker = await FaceLandmarker.createFromOptions(fileset, {
              baseOptions: {
                modelAssetPath:
                  "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
                delegate: "CPU",
              },
              outputFaceBlendshapes: false,
              outputFacialTransformationMatrixes: false,
              runningMode: "VIDEO",
              numFaces: 2,
            });
          }
        }

        if (isCancelled) {
          landmarker.close();
          return;
        }

        landmarkerRef.current = landmarker;
        setProctoringState((prev) => ({
          ...prev,
          isModelReady: true,
          message: "Webcam monitoring active",
        }));
        console.log("[VisualProctoring] AI Vision FaceLandmarker initialized and active!");
      } catch (err) {
        console.error("[VisualProctoring] FaceLandmarker failed to initialize:", err);
        setProctoringState((prev) => ({
          ...prev,
          isModelReady: false,
          message: "Proctoring fallback mode",
        }));
      }
    }

    if (typeof window !== "undefined") {
      initModel();
    }

    return () => {
      isCancelled = true;
      if (landmarkerRef.current) {
        try {
          landmarkerRef.current.close();
        } catch {}
        landmarkerRef.current = null;
      }
    };
  }, []);

  // 2. Batch flusher to backend
  const flushTelemetryBatch = useCallback(async () => {
    if (!sessionId || bufferedEvents.current.length === 0) return;

    const eventsToSend = [...bufferedEvents.current];
    bufferedEvents.current = [];

    try {
      let activeToken = token;
      if (!activeToken && typeof window !== "undefined") {
        activeToken =
          localStorage.getItem("interview_token") ||
          localStorage.getItem("access_token") ||
          "";
      }

      await fetch(`${apiBaseUrl}/interview/${sessionId}/telemetry`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          ...(activeToken ? { Authorization: `Bearer ${activeToken}` } : {}),
        },
        body: JSON.stringify({ events: eventsToSend }),
        keepalive: true,
      });
    } catch (err) {
      console.warn("Failed to flush telemetry events to backend:", err);
      // Restore failed events to retry next cycle
      bufferedEvents.current = [...eventsToSend, ...bufferedEvents.current].slice(0, 50);
    }
  }, [sessionId, token, apiBaseUrl]);

  // Periodic flusher every 6 seconds
  useEffect(() => {
    if (!sessionId) return;
    const interval = setInterval(flushTelemetryBatch, 6000);
    return () => clearInterval(interval);
  }, [sessionId, flushTelemetryBatch]);

  // Record an anomaly event when duration exceeds threshold
  const recordAnomalyEvent = useCallback(
    (
      type: TelemetryEvent["event_type"],
      severity: TelemetryEvent["severity"],
      durationSec: number,
      meta?: Record<string, any>
    ) => {
      bufferedEvents.current.push({
        event_type: type,
        severity,
        duration_seconds: Math.round(durationSec * 10) / 10,
        timestamp: new Date().toISOString(),
        metadata: meta,
      });

      // Update integrity score
      const penalty = severity === "critical" ? 12 : severity === "medium" ? 4 : 1;
      penaltyDeduction.current += penalty;
      const newScore = Math.max(0, 100 - penaltyDeduction.current);

      setProctoringState((prev) => ({
        ...prev,
        integrityScore: newScore,
      }));
    },
    []
  );

  // 3. Process each video frame & draw visual HUD on canvas
  useEffect(() => {
    if (!isEnabled || !landmarkerRef.current) {
      if (animFrameId.current) cancelAnimationFrame(animFrameId.current);
      if (canvasRef?.current) {
        const c = canvasRef.current;
        const ctx = c.getContext("2d");
        if (ctx) ctx.clearRect(0, 0, c.width, c.height);
      }
      return;
    }

    let isRunning = true;

    const processFrame = (now: number) => {
      if (!isRunning) return;

      const video = videoRef.current;
      const landmarker = landmarkerRef.current;
      const canvas = canvasRef?.current;

      // Throttle to ~10 FPS (100ms interval) to protect CPU/battery
      if (
        video &&
        video.readyState >= 2 &&
        video.videoWidth > 0 &&
        video.videoHeight > 0 &&
        landmarker &&
        now - lastInferenceTime.current >= 100
      ) {
        lastInferenceTime.current = now;

        try {
          const result = landmarker.detectForVideo(video, now);
          const faces = result.faceLandmarks || [];
          const numFaces = faces.length;

          const nowSec = now / 1000;

          // State classifications
          if (numFaces === 0) {
            // Case A: No Face Detected
            if (!anomalyStartTimes.current["NO_FACE"]) {
              anomalyStartTimes.current["NO_FACE"] = nowSec;
            }
            const duration = nowSec - anomalyStartTimes.current["NO_FACE"];

            if (duration >= 4.0) {
              recordAnomalyEvent("NO_FACE_IN_FRAME", "medium", duration);
              anomalyStartTimes.current["NO_FACE"] = nowSec;
            }

            const isAlerting = duration > 1.2;

            setProctoringState((prev) => ({
              ...prev,
              status: isAlerting ? "alert" : "focused",
              message: isAlerting ? "Camera obstructed or face not detected" : "Webcam active",
              faceCount: 0,
              warningAlert: isAlerting
                ? {
                    type: "NO_FACE",
                    title: "Face Not Visible",
                    description: "Please look directly at your webcam. Keep your face inside the tracking frame.",
                  }
                : null,
            }));

            if (canvas) {
              drawHUD(canvas, video, [], isAlerting ? "alert" : "focused", false, false);
            }
          } else if (numFaces >= 2) {
            // Case B: Multiple Faces Detected
            if (!anomalyStartTimes.current["MULTI_FACE"]) {
              anomalyStartTimes.current["MULTI_FACE"] = nowSec;
            }
            const duration = nowSec - anomalyStartTimes.current["MULTI_FACE"];

            if (duration >= 1.5) {
              recordAnomalyEvent("MULTIPLE_FACES_DETECTED", "critical", duration);
              anomalyStartTimes.current["MULTI_FACE"] = nowSec;
            }

            setProctoringState((prev) => ({
              ...prev,
              status: "alert",
              message: "Multiple people detected in frame",
              faceCount: numFaces,
              warningAlert: {
                type: "MULTIPLE_FACES",
                title: "Multiple Faces Detected",
                description: "Only the registered candidate may be present in frame during the live evaluation.",
              },
            }));

            if (canvas) {
              drawHUD(canvas, video, faces, "alert", false, false);
            }
          } else {
            // Case C: Exactly 1 Candidate Face
            delete anomalyStartTimes.current["NO_FACE"];
            delete anomalyStartTimes.current["MULTI_FACE"];

            const lm = faces[0];

            // 1. Iris Gaze Estimation
            const leftEyeWidth = Math.abs(lm[LEFT_EYE_INNER].x - lm[LEFT_EYE_OUTER].x);
            const rightEyeWidth = Math.abs(lm[RIGHT_EYE_INNER].x - lm[RIGHT_EYE_OUTER].x);

            const leftRatio =
              leftEyeWidth > 0.001
                ? Math.abs(lm[LEFT_IRIS].x - lm[LEFT_EYE_OUTER].x) / leftEyeWidth
                : 0.5;
            const rightRatio =
              rightEyeWidth > 0.001
                ? Math.abs(lm[RIGHT_IRIS].x - lm[RIGHT_EYE_OUTER].x) / rightEyeWidth
                : 0.5;

            const avgGazeRatio = (leftRatio + rightRatio) / 2;

            // 2. Head Yaw & Pitch Estimation
            const faceWidth = Math.abs(lm[RIGHT_CHEEK].x - lm[LEFT_CHEEK].x);
            const noseDistToLeft = Math.abs(lm[NOSE_TIP].x - lm[LEFT_CHEEK].x);
            const yawRatio = faceWidth > 0.001 ? noseDistToLeft / faceWidth : 0.5;

            // Pitch: Nose relative to mid-eyes and chin
            const eyeToChinHeight = Math.abs(lm[CHIN].y - lm[MID_EYES].y);
            const noseToChinHeight = Math.abs(lm[CHIN].y - lm[NOSE_TIP].y);
            const pitchRatio =
              eyeToChinHeight > 0.001 ? noseToChinHeight / eyeToChinHeight : 0.5;

            // Thresholds
            const isGazeOffScreen = avgGazeRatio < 0.28 || avgGazeRatio > 0.72;
            const isHeadTurned = yawRatio < 0.28 || yawRatio > 0.72;
            const isHeadDown = pitchRatio < 0.38;

            if (isHeadDown) {
              if (!anomalyStartTimes.current["HEAD_DOWN"]) {
                anomalyStartTimes.current["HEAD_DOWN"] = nowSec;
              }
              const duration = nowSec - anomalyStartTimes.current["HEAD_DOWN"];
              if (duration >= 3.5) {
                recordAnomalyEvent("HEAD_DOWN", "medium", duration, { pitchRatio });
                anomalyStartTimes.current["HEAD_DOWN"] = nowSec;
              }

              const isAlerting = duration > 1.2;

              setProctoringState((prev) => ({
                ...prev,
                status: isAlerting ? "looking_away" : "focused",
                message: isAlerting ? "Please look up toward your screen" : "Webcam active",
                faceCount: 1,
                warningAlert: isAlerting
                  ? {
                      type: "HEAD_DOWN",
                      title: "Please Look at the Screen",
                      description: "Head tilt detected. Please look up and face the screen and interviewer.",
                    }
                  : null,
              }));

              if (canvas) {
                drawHUD(canvas, video, faces, "looking_away", false, true);
              }
            } else if (isGazeOffScreen || isHeadTurned) {
              if (!anomalyStartTimes.current["OFF_SCREEN"]) {
                anomalyStartTimes.current["OFF_SCREEN"] = nowSec;
              }
              const duration = nowSec - anomalyStartTimes.current["OFF_SCREEN"];
              if (duration >= 4.5) {
                recordAnomalyEvent("OFF_SCREEN_GAZE", "low", duration, {
                  avgGazeRatio,
                  yawRatio,
                });
                anomalyStartTimes.current["OFF_SCREEN"] = nowSec;
              }

              const isAlerting = duration > 1.5;

              setProctoringState((prev) => ({
                ...prev,
                status: isAlerting ? "looking_away" : "focused",
                message: isAlerting ? "Looking away from screen" : "Webcam active",
                faceCount: 1,
                warningAlert: isAlerting
                  ? {
                      type: "EYES_OFF_SCREEN",
                      title: "Eye Tracking Alert",
                      description: "Please keep your eyes focused on the screen. Looking away is being logged.",
                    }
                  : null,
              }));

              if (canvas) {
                drawHUD(canvas, video, faces, "looking_away", true, false);
              }
            } else {
              // Natural on-screen focus
              delete anomalyStartTimes.current["HEAD_DOWN"];
              delete anomalyStartTimes.current["OFF_SCREEN"];

              setProctoringState((prev) => ({
                ...prev,
                status: "focused",
                message: "Focused on screen",
                faceCount: 1,
                warningAlert: null,
              }));

              if (canvas) {
                drawHUD(canvas, video, faces, "focused", false, false);
              }
            }
          }
        } catch {
          // Frame read errors are non-fatal
        }
      }

      animFrameId.current = requestAnimationFrame(processFrame);
    };

    animFrameId.current = requestAnimationFrame(processFrame);

    const activeCanvas = canvasRef?.current;
    return () => {
      isRunning = false;
      if (animFrameId.current) cancelAnimationFrame(animFrameId.current);
      if (activeCanvas) {
        const ctx = activeCanvas.getContext("2d");
        if (ctx) ctx.clearRect(0, 0, activeCanvas.width, activeCanvas.height);
      }
    };
  }, [isEnabled, proctoringState.isModelReady, recordAnomalyEvent, videoRef, canvasRef]);

  return {
    ...proctoringState,
    flushTelemetryBatch,
  };
}
