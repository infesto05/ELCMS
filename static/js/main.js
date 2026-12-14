// Small, dependency-free helpers. Works even if the Bootstrap CDN is down.
document.addEventListener("DOMContentLoaded", function () {
  // 1. Password visibility toggle (login page)
  var toggleBtn = document.getElementById("toggle-password");
  var passwordInput = document.getElementById("password");
  if (toggleBtn && passwordInput) {
    toggleBtn.addEventListener("click", function () {
      var showing = passwordInput.type === "text";
      passwordInput.type = showing ? "password" : "text";
      toggleBtn.textContent = showing ? "Show" : "Hide";
      toggleBtn.setAttribute("aria-label", showing ? "Show password" : "Hide password");
      toggleBtn.setAttribute("aria-pressed", showing ? "false" : "true");
    });
  }

  // 2. Mobile sidebar open/close
  var menuBtn = document.getElementById("sidebar-toggle");
  var sidebar = document.getElementById("sidebar");
  if (menuBtn && sidebar) {
    menuBtn.addEventListener("click", function () {
      var open = sidebar.classList.toggle("open");
      menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }

  // 3. Course form: certificates "No" -> clear and disable the validity field.
  //    (The server enforces the same rule; this is only a convenience.)
  var cert = document.getElementById("certificate_enabled");
  var validity = document.getElementById("validity_days");
  if (cert && validity && !cert.disabled) {
    var syncValidity = function () {
      if (cert.value === "0") { validity.value = ""; validity.disabled = true; }
      else { validity.disabled = false; }
    };
    cert.addEventListener("change", syncValidity);
    syncValidity();
  }

  // 4. Confirmation before destructive POST forms: <form data-confirm="...">
  document.querySelectorAll("form[data-confirm]").forEach(function (form) {
    form.addEventListener("submit", function (event) {
      if (!window.confirm(form.getAttribute("data-confirm"))) {
        event.preventDefault();
      }
    });
  });
});