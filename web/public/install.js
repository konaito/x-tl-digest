const row = document.querySelector('[data-role="install"]');
const button = row?.querySelector('button[data-role="install-button"]');

let offer = null;

function render(state) {
  row.dataset.installState = state;
  row.hidden = state !== "offered";
}

if (row && button) {
  window.addEventListener("beforeinstallprompt", (event) => {
    offer = event;
    render("offered");
  });
  window.addEventListener("appinstalled", () => {
    offer = null;
    render("installed");
  });
  button.addEventListener("click", () => {
    const current = offer;
    offer = null;
    render("prompted");
    current?.prompt();
  });
  render("waiting");
}
