// Load the home page statistics with AJAX, the same idea as LandTrack v1,
// but the numbers now come from the Django database through /api/stats/.
document.addEventListener("DOMContentLoaded", function () {
  fetch(window.STATS_URL)
    .then(function (response) {
      if (!response.ok) throw new Error("HTTP " + response.status);
      return response.json();
    })
    .then(function (stats) {
      document.querySelectorAll("[data-stat]").forEach(function (el) {
        var value = stats[el.dataset.stat];
        if (value !== undefined) el.textContent = value.toLocaleString();
      });
    })
    .catch(function () {
      document.getElementById("stats").insertAdjacentHTML(
        "beforeend", "<p class='text-body-secondary w-100 mb-0'>Statistics could not be loaded right now.</p>");
    });
});
