import { initializeApp } from "https://www.gstatic.com/firebasejs/11.1.0/firebase-app.js";
import {
  getAuth,
  signInWithEmailAndPassword,
  createUserWithEmailAndPassword,
  updateProfile,
  sendEmailVerification,
  sendPasswordResetEmail,
  GoogleAuthProvider,
  signInWithPopup,
} from "https://www.gstatic.com/firebasejs/11.1.0/firebase-auth.js";
import {
  getFirestore,
  doc,
  setDoc,
  getDoc,
  serverTimestamp,
} from "https://www.gstatic.com/firebasejs/11.1.0/firebase-firestore.js";

const configEl = document.getElementById("firebase-config-data");
const firebaseConfig = configEl ? JSON.parse(configEl.textContent || "{}") : {};
const isConfigured = Boolean(
  firebaseConfig.apiKey && firebaseConfig.authDomain && firebaseConfig.projectId
);

let auth = null;
let db = null;
if (isConfigured) {
  const app = initializeApp(firebaseConfig);
  auth = getAuth(app);
  db = getFirestore(app);
}

// UI elements
const messageEl = document.getElementById("auth-message");
const tabs = document.querySelectorAll(".auth-tab");
const signInForm = document.getElementById("panel-signin");
const signUpForm = document.getElementById("panel-signup");
const forgotBtn = document.getElementById("forgot-password-btn");
const googleBtn = document.getElementById("google-signin-btn");

function showMessage(text, type = "error") {
  messageEl.textContent = text;
  messageEl.className = `auth-alert auth-alert-${type}`;
  messageEl.hidden = false;
}

function clearMessage() {
  messageEl.hidden = true;
  messageEl.textContent = "";
}

function setLoading(button, loading, idleLabel) {
  button.disabled = loading;
  button.textContent = loading ? "Please wait..." : idleLabel;
}

function friendlyError(code) {
  const map = {
    "auth/invalid-email": "Please enter a valid email address.",
    "auth/invalid-credential": "Incorrect email or password. Please try again.",
    "auth/user-not-found": "No account found with that email address.",
    "auth/wrong-password": "Incorrect password. Please try again.",
    "auth/email-already-in-use": "An account with this email already exists. Try signing in instead.",
    "auth/weak-password": "Password is too weak. Use at least 8 characters.",
    "auth/too-many-requests": "Too many attempts. Please wait a moment and try again.",
    "auth/popup-closed-by-user": "Google sign-in was closed before finishing.",
    "auth/network-request-failed": "Network error. Check your connection and try again.",
  };
  return map[code] || "Something went wrong. Please try again.";
}

function switchMode(mode) {
  clearMessage();
  tabs.forEach((tab) => {
    const active = tab.dataset.mode === mode;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", String(active));
  });
  signInForm.hidden = mode !== "signin";
  signUpForm.hidden = mode !== "signup";
}

tabs.forEach((tab) => {
  tab.addEventListener("click", () => switchMode(tab.dataset.mode));
});

// Password visibility toggles
document.querySelectorAll(".pw-toggle").forEach((btn) => {
  btn.addEventListener("click", () => {
    const input = document.getElementById(btn.dataset.target);
    if (!input) return;
    const isHidden = input.type === "password";
    input.type = isHidden ? "text" : "password";
    btn.textContent = isHidden ? "Hide" : "Show";
    btn.setAttribute("aria-label", isHidden ? "Hide password" : "Show password");
  });
});

async function exchangeTokenForSession(user) {
  const idToken = await user.getIdToken(true);
  const res = await fetch("/api/auth/session", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ idToken }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.error || "Could not start your session. Please try again.");
  }
  window.location.href = data.redirect || "/portal";
}

function ensureConfigured() {
  if (!isConfigured || !auth) {
    showMessage(
      "Firebase is not configured yet. Add your Firebase keys to .env and restart the server.",
      "info"
    );
    return false;
  }
  return true;
}

// Sign In
signInForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearMessage();
  if (!ensureConfigured()) return;

  const email = document.getElementById("signin-email").value.trim();
  const password = document.getElementById("signin-password").value;
  if (!email || !password) {
    showMessage("Please enter both your email and password.");
    return;
  }

  const submitBtn = document.getElementById("signin-submit");
  setLoading(submitBtn, true, "Sign in to portal");
  try {
    const credential = await signInWithEmailAndPassword(auth, email, password);
    await exchangeTokenForSession(credential.user);
  } catch (err) {
    showMessage(err.code ? friendlyError(err.code) : err.message);
    setLoading(submitBtn, false, "Sign in to portal");
  }
});

// Sign Up
signUpForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearMessage();
  if (!ensureConfigured()) return;

  const name = document.getElementById("signup-name").value.trim();
  const organization = document.getElementById("signup-org").value.trim();
  const email = document.getElementById("signup-email").value.trim();
  const password = document.getElementById("signup-password").value;
  const confirmPassword = document.getElementById("signup-confirm").value;

  if (!name || !email || !password) {
    showMessage("Please fill out all required fields.");
    return;
  }
  if (password.length < 8) {
    showMessage("Password must be at least 8 characters long.");
    return;
  }
  if (password !== confirmPassword) {
    showMessage("Passwords do not match.");
    return;
  }

  const submitBtn = document.getElementById("signup-submit");
  setLoading(submitBtn, true, "Create participant account");
  try {
    const credential = await createUserWithEmailAndPassword(auth, email, password);
    const user = credential.user;

    await updateProfile(user, { displayName: name });
    if (db) {
      await setDoc(doc(db, "users", user.uid), {
        uid: user.uid,
        name,
        email: user.email,
        organization,
        role: "participant",
        createdAt: serverTimestamp(),
      });
    }
    sendEmailVerification(user).catch(() => {});
    await exchangeTokenForSession(user);
  } catch (err) {
    showMessage(err.code ? friendlyError(err.code) : err.message);
    setLoading(submitBtn, false, "Create participant account");
  }
});

// Forgot password
forgotBtn.addEventListener("click", async () => {
  clearMessage();
  if (!ensureConfigured()) return;

  const email = document.getElementById("signin-email").value.trim();
  if (!email) {
    showMessage("Enter your email address above first, then click Forgot password.");
    document.getElementById("signin-email").focus();
    return;
  }

  try {
    await sendPasswordResetEmail(auth, email);
    showMessage("Password reset email sent. Check your inbox (and spam folder).", "success");
  } catch (err) {
    showMessage(friendlyError(err.code));
  }
});

// Google Sign-In
googleBtn.addEventListener("click", async () => {
  clearMessage();
  if (!ensureConfigured()) return;

  setLoading(googleBtn, true, "Continue with Google");
  try {
    const provider = new GoogleAuthProvider();
    const credential = await signInWithPopup(auth, provider);
    const user = credential.user;

    if (db) {
      const ref = doc(db, "users", user.uid);
      const snap = await getDoc(ref);
      if (!snap.exists()) {
        await setDoc(ref, {
          uid: user.uid,
          name: user.displayName || "",
          email: user.email || "",
          organization: "",
          role: "participant",
          createdAt: serverTimestamp(),
        });
      }
    }

    await exchangeTokenForSession(user);
  } catch (err) {
    showMessage(err.code ? friendlyError(err.code) : err.message);
    setLoading(googleBtn, false, "Continue with Google");
  }
});
