// Helpers shared by the GIF pages, on top of the SGON stage runtime (stage.js).
(function () {
  "use strict";
  const $ = (id) => {
    const el = document.getElementById(id);
    if (!el) throw new Error(`gif page: no element #${id}`);
    return el;
  };

  /** Scales the 800x450 stage to the frame and returns it. */
  function fit() {
    const stage = document.querySelector(".stage");
    stage.style.transform = `scale(${innerWidth / 800})`;
    return stage;
  }

  /** Draws a stroked path to fraction k (0..1) of its length. */
  function draw(path, k) {
    const len = path.getTotalLength();
    path.style.strokeDasharray = `${len} ${len}`;
    path.style.strokeDashoffset = len * (1 - k);
  }

  /** The point at fraction k of a path. */
  function along(path, k) {
    return path.getPointAtLength(path.getTotalLength() * Math.min(1, Math.max(0, k)));
  }

  /** Fraction of a path where it first enters each element's box (stage coordinates). */
  function arrivals(path, ids, steps = 600) {
    const len = path.getTotalLength();
    return Object.fromEntries(ids.map((id) => {
      const el = $(id);
      const x0 = el.offsetLeft, y0 = el.offsetTop, x1 = x0 + el.offsetWidth, y1 = y0 + el.offsetHeight;
      for (let i = 0; i <= steps; i++) {
        const p = path.getPointAtLength((len * i) / steps);
        if (p.x >= x0 && p.x <= x1 && p.y >= y0 && p.y <= y1) return [id, i / steps];
      }
      throw new Error(`gif page: path never reaches #${id}`);
    }));
  }

  function place(el, x, y) { el.setAttribute("cx", x); el.setAttribute("cy", y); }
  const show = (el, v) => { el.style.opacity = v; };

  window.Scene = { $, fit, draw, along, arrivals, place, show };
})();
