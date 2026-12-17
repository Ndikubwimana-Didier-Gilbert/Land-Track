// Load the home page statistics with AJAX, the same idea as LandTrack v1,
// but the numbers now come from the Django database through /api/stats/.
// Steps: 1) wait until the page is loaded, 2) ask the server for the numbers (fetch),
// 3) turn the answer into a JavaScript object (response.json()),
// 4) put each number into the element that has a matching data-stat="..." attribute.
document.addEventListener("DOMContentLoaded", function () {
  // window.STATS_URL is set in home.html with {% url 'registry:api_stats' %}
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
    // If the server cannot be reached, say so instead of showing empty numbers.
    .catch(function () {
      document.getElementById("stats").insertAdjacentHTML(
        "beforeend", "<p class='text-body-secondary w-100 mb-0'>Statistics could not be loaded right now.</p>");
    });
});
