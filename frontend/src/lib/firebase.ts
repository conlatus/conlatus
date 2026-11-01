import { initializeApp, getApps, getApp, FirebaseApp } from "firebase/app";
import { getAuth, GoogleAuthProvider, signInWithPopup, Auth, UserCredential } from "firebase/auth";
import { getStorage, FirebaseStorage } from "firebase/storage";
import { getFirestore, Firestore, doc, getDoc, collection, onSnapshot } from "firebase/firestore";

const firebaseConfig = {
  apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
  authDomain: process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN,
  projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID,
  storageBucket: process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET,
  messagingSenderId: process.env.NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID,
  appId: process.env.NEXT_PUBLIC_FIREBASE_APP_ID,
};

export const isFirebaseConfigured = (): boolean => {
  return Boolean(
    process.env.NEXT_PUBLIC_FIREBASE_API_KEY &&
    process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID
  );
};

export function getFirebaseApp(): FirebaseApp {
  if (typeof window === "undefined") {
    throw new Error("Firebase should only be initialized on the client side.");
  }
  if (getApps().length > 0) {
    return getApp();
  }
  return initializeApp(firebaseConfig);
}

export function getFirebaseAuth(): Auth {
  return getAuth(getFirebaseApp());
}

export function getFirebaseStorage(): FirebaseStorage {
  return getStorage(getFirebaseApp());
}

export function getFirebaseFirestore(): Firestore {
  return getFirestore(getFirebaseApp());
}

/**
 * Listens in real-time to interview session state updates from Cloud Firestore
 */
export function subscribeToInterviewSession(
  sessionId: string,
  onUpdate: (data: any) => void,
  onError?: (err: Error) => void
): () => void {
  if (!isFirebaseConfigured() || typeof window === "undefined") {
    return () => {};
  }
  try {
    const db = getFirebaseFirestore();
    const docRef = doc(db, "interviews", sessionId);
    return onSnapshot(
      docRef,
      (snapshot) => {
        if (snapshot.exists()) {
          onUpdate(snapshot.data());
        }
      },
      (err) => {
        if (onError) onError(err);
      }
    );
  } catch (err) {
    if (onError) onError(err as Error);
    return () => {};
  }
}

/**
 * Fetches an interview evaluation report directly from Cloud Firestore
 */
export async function getInterviewReportFromFirestore(interviewId: string): Promise<any | null> {
  if (!isFirebaseConfigured() || typeof window === "undefined") {
    return null;
  }
  try {
    const db = getFirebaseFirestore();
    const docRef = doc(db, "reports", interviewId);
    const snap = await getDoc(docRef);
    return snap.exists() ? snap.data() : null;
  } catch (err) {
    console.warn("Could not fetch report from Firestore:", err);
    return null;
  }
}

export const googleProvider = new GoogleAuthProvider();

export async function signInWithGooglePopup(): Promise<{
  idToken: string;
  user: any;
}> {
  if (!isFirebaseConfigured()) {
    throw new Error(
      "Firebase is not configured yet. Please verify NEXT_PUBLIC_FIREBASE_API_KEY and NEXT_PUBLIC_FIREBASE_PROJECT_ID in frontend/.env.local."
    );
  }

  const authInstance = getFirebaseAuth();
  const provider = new GoogleAuthProvider();

  // Fast sign-in: do not force re-prompting if the user is already signed in
  const result: UserCredential = await signInWithPopup(authInstance, provider);
  const idToken = await result.user.getIdToken();

  return {
    idToken,
    user: result.user,
  };
}
