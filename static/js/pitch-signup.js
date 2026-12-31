const form = document.getElementById("submitForm");
const modal = document.getElementById("submitModal");
const step1 = document.getElementById("signupStep1");
const step2 = document.getElementById("signupStep2");
const subtitle = document.getElementById("submitSubtitle");
const errorEl = document.getElementById("submitError");
const verifyErrorEl = document.getElementById("verifyError");
const sentMessage = document.getElementById("verificationSent");
const sendCodeBtn = document.getElementById("sendCodeBtn");
const verifyCodeBtn = document.getElementById("verifyCodeBtn");
const resendCodeBtn = document.getElementById("resendCodeBtn");
const backBtn = document.getElementById("backToStep1Btn");
const codeInput = document.getElementById("verificationCode");

let pendingEmail = "";
let signupChallenge = "";
let lastSignupPayload = null;

function showError(el, msg) {
  el.textContent = msg;
  el.hidden = false;
}

form?.addEventListener("submit", async (e) => {
  e.preventDefault();
  errorEl.hidden = true;
  sentMessage.hidden = true;

  const data = new FormData(form);
  const payload = {
    firstName: String(data.get("firstName") || "").trim(),
    lastName: String(data.get("lastName") || "").trim(),
    email: String(data.get("email") || "").trim().toLowerCase(),
    password: String(data.get("password") || ""),
    grade: String(data.get("grade") || ""),
  };

  sendCodeBtn.disabled = true;
  sendCodeBtn.textContent = "Sending code...";

  try {
    const res = await fetch("/api/auth/send-signup-code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || "Could not send verification code.");
    }
    if (!body.challenge) throw new Error("Please refresh the page and try again.");

    pendingEmail = payload.email;
    signupChallenge = body.challenge;
    lastSignupPayload = payload;
    step1.hidden = true;
    step2.hidden = false;
    sentMessage.textContent = "Verification email sent successfully.";
    sentMessage.hidden = false;
    subtitle.textContent = `Enter the 6-digit code we sent to ${pendingEmail}.`;
    step2.scrollIntoView({ behavior: "smooth", block: "center" });
    codeInput.focus({ preventScroll: true });
  } catch (err) {
    showError(errorEl, err.message || "Could not send verification code.");
  } finally {
    sendCodeBtn.disabled = false;
    sendCodeBtn.textContent = "Send verification code";
  }
});

backBtn?.addEventListener("click", () => {
  verifyErrorEl.hidden = true;
  sentMessage.hidden = true;
  signupChallenge = "";
  lastSignupPayload = null;
  codeInput.value = "";
  step2.hidden = true;
  step1.hidden = false;
  subtitle.textContent = "Sign up with your email and we will send you a 6-digit verification code.";
});

resendCodeBtn?.addEventListener("click", async () => {
  if (!lastSignupPayload) return;
  verifyErrorEl.hidden = true;
  sentMessage.hidden = true;
  resendCodeBtn.disabled = true;
  verifyCodeBtn.disabled = true;
  backBtn.disabled = true;
  resendCodeBtn.textContent = "Sending...";
  try {
    const res = await fetch("/api/auth/send-signup-code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(lastSignupPayload),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || "Could not resend code.");
    if (!body.challenge) throw new Error("Please refresh the page and try again.");
    signupChallenge = body.challenge;
    codeInput.value = "";
    subtitle.textContent = `A new 6-digit code was sent to ${pendingEmail}.`;
    sentMessage.textContent = "New verification email sent successfully.";
    sentMessage.hidden = false;
  } catch (err) {
    showError(verifyErrorEl, err.message || "Could not resend code.");
  } finally {
    resendCodeBtn.disabled = false;
    verifyCodeBtn.disabled = false;
    backBtn.disabled = false;
    resendCodeBtn.textContent = "Resend code";
  }
});

verifyCodeBtn?.addEventListener("click", async () => {
  verifyErrorEl.hidden = true;
  const code = String(codeInput.value || "").trim();
  if (!/^\d{6}$/.test(code)) {
    return showError(verifyErrorEl, "Enter the 6-digit verification code.");
  }
  if (!signupChallenge || !lastSignupPayload) {
    return showError(verifyErrorEl, "Please request a new verification code.");
  }

  verifyCodeBtn.disabled = true;
  resendCodeBtn.disabled = true;
  backBtn.disabled = true;
  verifyCodeBtn.textContent = "Verifying...";

  try {
    const res = await fetch("/api/auth/verify-signup-code", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        email: pendingEmail,
        code,
        challenge: signupChallenge,
        password: lastSignupPayload.password,
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(body.error || "Invalid verification code.");
    }

    form.hidden = true;
    lastSignupPayload = null;
    signupChallenge = "";
    modal.querySelector(".success").style.display = "block";
    window.location.href = body.redirect || "/portal";
  } catch (err) {
    showError(verifyErrorEl, err.message || "Could not verify code.");
  } finally {
    verifyCodeBtn.disabled = false;
    resendCodeBtn.disabled = false;
    backBtn.disabled = false;
    verifyCodeBtn.textContent = "Verify & create account";
  }
});
