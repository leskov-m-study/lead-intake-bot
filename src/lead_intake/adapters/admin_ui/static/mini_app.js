const miniApp = window.Telegram?.WebApp;
const form = document.getElementById("mini-app-login");
const statusMessage = document.getElementById("mini-app-status");

miniApp?.ready();
if (miniApp?.initData) {
  miniApp.expand();
  form.elements.namedItem("init_data").value = miniApp.initData;
  form.submit();
} else {
  statusMessage.textContent = "Откройте приложение из меню бота в Telegram.";
}
