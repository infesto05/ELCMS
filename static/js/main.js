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
});