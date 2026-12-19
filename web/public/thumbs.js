const dropThumb = (img) => img.closest('[data-role="thumb"]')?.remove();
document.addEventListener("error", (event) => {
  if (event.target instanceof HTMLImageElement && event.target.closest('[data-role="thumb"]')) dropThumb(event.target);
}, true);
for (const img of document.querySelectorAll('[data-role="thumb"] img')) {
  if (img.complete && img.naturalWidth === 0) dropThumb(img);
}
