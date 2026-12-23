function closeAuthModals() {
  ["page-login", "page-register", "page-forgot"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.classList.remove("open");
  });
}

function showPage(pageName, event) {
  if (event) event.preventDefault();

  if (pageName === "login" || pageName === "register" || pageName === "forgot") {
    closeAuthModals();
    const modal = document.getElementById(`page-${pageName}`);
    if (modal) modal.classList.add("open");
    return;
  }

  closeAuthModals();
  const target = document.getElementById(`page-${pageName}`);
  if (target) {
    target.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  document.querySelectorAll(".pub-link").forEach((el) => {
    el.classList.toggle("active", el.dataset.page === pageName);
  });
  const pubLinks = document.getElementById("pubLinks");
  if (pubLinks) pubLinks.classList.remove("open");
}

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeAuthModals();
});

// Highlight active nav link while scrolling through sections
(function initScrollSpy() {
  const sections = ["home", "about", "services", "pricing", "contact"]
    .map((name) => ({ name, el: document.getElementById(`page-${name}`) }))
    .filter((item) => item.el);

  if (!sections.length || !("IntersectionObserver" in window)) return;

  const observer = new IntersectionObserver(
    (entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          const name = entry.target.id.replace("page-", "");
          document.querySelectorAll(".pub-link").forEach((el) => {
            el.classList.toggle("active", el.dataset.page === name);
          });
        }
      });
    },
    { rootMargin: "-40% 0px -50% 0px" }
  );

  sections.forEach((s) => observer.observe(s.el));
})();

function togglePassword(inputId, btn) {
  const input = document.getElementById(inputId);
  if (input.type === "password") {
    input.type = "text";
    btn.textContent = "Hide";
  } else {
    input.type = "password";
    btn.textContent = "Show";
  }
}

function setBilling(mode) {
  document.getElementById("btnMonthly").classList.toggle("active", mode === "monthly");
  document.getElementById("btnAnnual").classList.toggle("active", mode === "annual");
  document.querySelectorAll(".price-amt").forEach((el) => {
    const val = el.dataset[mode];
    el.innerHTML = `₹${val} <span>/month</span>`;
  });
}

function showToast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3200);
}

function showAlert(containerId, message, type = "error") {
  const el = document.getElementById(containerId);
  el.innerHTML = `<div class="alert alert-${type}">${message}</div>`;
}

async function handleContact(e) {
  e.preventDefault();
  const payload = {
    name: document.getElementById("contactName").value,
    email: document.getElementById("contactEmail").value,
    subject: document.getElementById("contactSubject").value,
    message: document.getElementById("contactMessage").value,
  };
  try {
    const res = await fetch("/api/contact", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Failed to send message.");
    showAlert("contactAlert", data.message, "success");
    e.target.reset();
  } catch (err) {
    showAlert("contactAlert", err.message, "error");
  }
}

async function handleLogin(e) {
  e.preventDefault();
  const email = document.getElementById("loginEmail").value;
  const password = document.getElementById("loginPassword").value;
  try {
    const res = await fetch("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Login failed.");
    window.location.href = "/app";
  } catch (err) {
    showAlert("loginAlert", err.message, "error");
  }
}

async function handleForgotPassword(e) {
  e.preventDefault();
  const email = document.getElementById("forgotEmail").value;
  try {
    const res = await fetch("/api/auth/forgot-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Failed to request reset.");
    showAlert("forgotAlert", data.message, "success");
    if (data.reset_token) {
      document.getElementById("resetTokenInput").value = data.reset_token;
      document.getElementById("forgotStep2Form").style.display = "block";
    }
  } catch (err) {
    showAlert("forgotAlert", err.message, "error");
  }
}

async function handleResetPassword(e) {
  e.preventDefault();
  const token = document.getElementById("resetTokenInput").value;
  const new_password = document.getElementById("resetNewPassword").value;
  try {
    const res = await fetch("/api/auth/reset-password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, new_password }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Reset failed.");
    showAlert("forgotAlert", data.message, "success");
    document.getElementById("forgotStep2Form").style.display = "none";
    setTimeout(() => showPage("login"), 1200);
  } catch (err) {
    showAlert("forgotAlert", err.message, "error");
  }
}

(function checkResetTokenInUrl() {
  const params = new URLSearchParams(window.location.search);
  const t = params.get("reset_token");
  if (t) {
    document.getElementById("resetTokenInput").value = t;
    document.getElementById("forgotStep1Form").style.display = "none";
    document.getElementById("forgotStep2Form").style.display = "block";
    showPage("forgot");
  }
})();

async function handleRegister(e) {
  e.preventDefault();
  const password = document.getElementById("regPassword").value;
  const confirm = document.getElementById("regConfirm").value;
  if (password !== confirm) {
    showAlert("regAlert", "Passwords do not match.", "error");
    return;
  }
  const payload = {
    full_name: document.getElementById("regName").value,
    phone: document.getElementById("regPhone").value,
    business_name: document.getElementById("regBusiness").value,
    email: document.getElementById("regEmail").value,
    password,
  };
  try {
    const res = await fetch("/api/auth/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Registration failed.");
    window.location.href = "/app";
  } catch (err) {
    showAlert("regAlert", err.message, "error");
  }
}

async function launchDemo() {
  if (window.location.protocol === "file:") {
    window.location.href = "http://127.0.0.1:5000/demo";
    return;
  }
  try {
    const res = await fetch("/api/auth/demo-login", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (res.status === 404 || res.status === 405) {
      window.location.href = "http://127.0.0.1:5000/demo";
      return;
    }
    if (!res.ok) {
      throw new Error(data.error || "Could not start demo.");
    }
    window.location.href = "/app";
  } catch (err) {
    showToast(err.message || "Could not connect to backend server.");
  }
}

let isLoggedInSession = false;

function openDashboardNav(e) {
  if (e) e.preventDefault();
  if (isLoggedInSession) {
    window.location.href = "/app";
  } else {
    launchDemo();
  }
}

// Check if already logged in when visiting /
(async function checkSession() {
  try {
    const res = await fetch("/api/auth/me");
    if (res.ok) {
      isLoggedInSession = true;
    }
  } catch (_) {}
})();

(function initHeroTypewriter() {
  const el = document.getElementById("heroTypedWord");
  if (!el) return;

  const words = [
    "Modern Businesses.",
    "Growing Teams.",
    "Smart Freelancers.",
    "GST & Agencies."
  ];
  let wordIndex = 0;
  let charIndex = words[0].length;
  let isDeleting = true;

  function tick() {
    const current = words[wordIndex];
    if (isDeleting) {
      charIndex--;
      el.textContent = current.slice(0, charIndex);
      if (charIndex === 0) {
        isDeleting = false;
        wordIndex = (wordIndex + 1) % words.length;
        setTimeout(tick, 320);
        return;
      }
      setTimeout(tick, 42);
    } else {
      charIndex++;
      el.textContent = current.slice(0, charIndex);
      if (charIndex === current.length) {
        isDeleting = true;
        setTimeout(tick, 1700);
        return;
      }
      setTimeout(tick, 75);
    }
  }

  setTimeout(tick, 1500);
})();
