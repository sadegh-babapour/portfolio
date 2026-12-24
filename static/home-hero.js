// The home page picture (app/pages/home.py, static/hero/). The SVG drawing is in the HTML; this
// lays a video loop over it, one file per theme because the page colour is part of the picture.
//   - The SVG stays visible until the video is really playing, so a missing file, a blocked
//     script or a slow connection leaves the SVG, never a hole.
//   - Reduced motion, or a browser that refuses autoplay (iPhone Low Power Mode): the still.
//   - Only the current theme's file is loaded; switching theme loads the other.
(() => {
  const box = document.querySelector(".sp-hero-media");
  if (!box) return;
  const root = document.documentElement;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let layer = null;
  let shown = "";

  function clear() {
    box.classList.remove("has-media");
    if (!layer) return;
    const old = layer;
    layer = null; // first, so the old element's late events are ignored
    old.remove();
    if (old.tagName === "VIDEO") {
      old.pause();
      old.removeAttribute("src");
      old.load(); // stops the download
    }
  }

  function place(element, readyEvent) {
    clear();
    layer = element;
    element.className = "sp-hero-layer";
    element.addEventListener(readyEvent, () => {
      if (layer === element) box.classList.add("has-media");
    });
    element.addEventListener("error", () => {
      if (layer === element) clear();
    });
    box.append(element);
  }

  function showStill(theme) {
    const image = new Image(1280, 800);
    image.alt = "";
    place(image, "load");
    image.src = box.dataset[`${theme}Still`];
  }

  function showVideo(theme) {
    const video = document.createElement("video");
    video.width = 1280;
    video.height = 800;
    video.muted = true; // muted and playsinline: phones refuse to autoplay without them
    video.loop = true;
    video.playsInline = true;
    video.disablePictureInPicture = true;
    place(video, "playing");
    video.src = box.dataset[`${theme}Video`];
    video.play().catch((error) => {
      if (layer === video && error.name === "NotAllowedError") showStill(theme);
    });
  }

  function update() {
    const theme = root.dataset.theme === "dark" ? "dark" : "light";
    const wanted = `${theme} ${reduced.matches ? "still" : "video"}`;
    if (wanted === shown) return; // the header script sets the theme again without a change
    shown = wanted;
    if (reduced.matches) showStill(theme);
    else showVideo(theme);
  }

  new MutationObserver(update).observe(root, { attributes: true, attributeFilter: ["data-theme"] });
  reduced.addEventListener("change", update);
  update();
})();
