// Without JS the contents are open, and all links are normal fragment links.
const compact = window.matchMedia("(max-width: 959px)");
for (const contents of document.querySelectorAll(".contents")) {
  const setLayout = () => { contents.open = !compact.matches; };
  setLayout();
  contents.classList.add("enhanced");
  compact.addEventListener("change", setLayout);
  contents.addEventListener("click", (event) => {
    if (compact.matches && event.target.closest("a")) contents.open = false;
  });

  // Mark the first article still visible below the sticky bar.
  const links = [...contents.querySelectorAll("a")];
  const visible = new Set();
  let current;
  const observer = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (isIntersecting) visible.add(target.id);
      else visible.delete(target.id);
    }
    const next = links.find((link) => visible.has(link.hash.slice(1)));
    if (current === next) return;
    current?.removeAttribute("aria-current");
    next?.setAttribute("aria-current", "location");
    current = next;
  }, { rootMargin: "-100px 0px 0px" });
  for (const link of links) observer.observe(document.getElementById(link.hash.slice(1)));
}
