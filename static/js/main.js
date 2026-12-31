/* Magnitudo homepage interactions */

const pageBody = document.body;
const modals = document.querySelectorAll(".modal");
const menuToggle = document.getElementById("menuToggle");
const navLinks = document.getElementById("navLinks");
const updatesForm = document.getElementById("updatesForm");
const submissionDeadline = new Date("2027-05-01T23:59:59");

const countdownElements = {
  days: document.getElementById("countdownDays"),
  hours: document.getElementById("countdownHours"),
  minutes: document.getElementById("countdownMinutes"),
  seconds: document.getElementById("countdownSeconds"),
};

function updateCountdown() {
  if (!countdownElements.days || !countdownElements.hours || !countdownElements.minutes || !countdownElements.seconds) {
    return;
  }
  const millisecondsLeft = Math.max(0, submissionDeadline - Date.now());
  const days = Math.floor(millisecondsLeft / 86_400_000);
  const hours = Math.floor((millisecondsLeft % 86_400_000) / 3_600_000);
  const minutes = Math.floor((millisecondsLeft % 3_600_000) / 60_000);
  const seconds = Math.floor((millisecondsLeft % 60_000) / 1_000);

  countdownElements.days.textContent = String(days).padStart(3, "0");
  countdownElements.hours.textContent = String(hours).padStart(2, "0");
  countdownElements.minutes.textContent = String(minutes).padStart(2, "0");
  countdownElements.seconds.textContent = String(seconds).padStart(2, "0");
}

if (countdownElements.days) {
  updateCountdown();
  window.setInterval(updateCountdown, 1_000);
}

function openModal(modalId) {
  const modal = document.getElementById(modalId);

  modal.classList.add("open");
  pageBody.classList.add("locked");

  // Move keyboard focus into the newly opened form.
  window.setTimeout(() => modal.querySelector("input")?.focus(), 50);
}

function closeModal(modal) {
  modal.classList.remove("open");
  pageBody.classList.remove("locked");
}

function showFormSuccess(form) {
  const modal = form.closest(".modal");

  form.hidden = true;
  modal.querySelector(".success").style.display = "block";
}

// Submission and sponsorship modal triggers.
document.querySelectorAll(".submit-trigger").forEach((button) => {
  button.addEventListener("click", () => openModal("submitModal"));
});

document.querySelectorAll(".sponsor-trigger").forEach((button) => {
  button.addEventListener("click", () => openModal("sponsorModal"));
});

document.querySelectorAll(".close-modal").forEach((button) => {
  button.addEventListener("click", () => {
    closeModal(document.getElementById(button.dataset.close));
  });
});

modals.forEach((modal) => {
  modal.addEventListener("click", (event) => {
    if (event.target === modal) closeModal(modal);
  });
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") modals.forEach(closeModal);
});

// Mobile navigation.
if (menuToggle && navLinks) {
  menuToggle.addEventListener("click", () => {
    const isOpen = navLinks.classList.toggle("open");

    menuToggle.setAttribute("aria-expanded", String(isOpen));
    menuToggle.textContent = isOpen ? "✕" : "☰";
  });

  navLinks.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", () => {
      navLinks.classList.remove("open");
      menuToggle.setAttribute("aria-expanded", "false");
      menuToggle.textContent = "☰";
    });
  });
}

// Temporary success state for the email updates form.
if (updatesForm) {
  updatesForm.addEventListener("submit", (event) => {
    event.preventDefault();

    const emailInput = updatesForm.querySelector("input");
    emailInput.value = "";
    emailInput.placeholder = "You are on the list — thank you";
  });
}

// Account dropdown toggle for signed-in users.
const accountToggle = document.getElementById("accountToggle");
const accountDropdown = document.getElementById("accountDropdown");

if (accountToggle && accountDropdown) {
  accountToggle.addEventListener("click", (event) => {
    event.stopPropagation();
    const isOpen = accountDropdown.hidden;
    accountDropdown.hidden = !isOpen;
    accountToggle.setAttribute("aria-expanded", String(isOpen));
  });

  document.addEventListener("click", (event) => {
    if (!accountDropdown.hidden && !event.target.closest("#navAccount")) {
      accountDropdown.hidden = true;
      accountToggle.setAttribute("aria-expanded", "false");
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !accountDropdown.hidden) {
      accountDropdown.hidden = true;
      accountToggle.setAttribute("aria-expanded", "false");
    }
  });
}
