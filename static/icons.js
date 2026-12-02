/* Inline SVG weather icons (no emoji fonts or network needed on the Pi). */
(function () {
  const C = {
    sun: "#FFC94A", moon: "#DCE3F7", cloud: "#D3DBE8", cloudDark: "#8D99AE",
    rain: "#5AB0FF", snow: "#FFFFFF", bolt: "#FFD23F", fog: "#A9B4C6",
  };
  const CLOUD = "M18 48a10 10 0 0 1 0-20a13 13 0 0 1 25-4a12 12 0 0 1 3 24z";

  function sun(cx, cy, r) {
    let rays = "";
    for (let k = 0; k < 8; k++) {
      const a = (Math.PI / 4) * k, c = Math.cos(a), s = Math.sin(a);
      rays += `<line x1="${cx + c * (r + 4)}" y1="${cy + s * (r + 4)}" x2="${cx + c * (r + 9)}" y2="${cy + s * (r + 9)}"/>`;
    }
    return `<g stroke="${C.sun}" stroke-width="3.5" stroke-linecap="round">${rays}</g>` +
           `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${C.sun}"/>`;
  }
  function moon(cx, cy, r) {
    // crescent: disc minus an offset disc
    const id = "m" + Math.random().toString(36).slice(2, 8);
    return `<defs><mask id="${id}"><rect width="64" height="64" fill="#fff"/>` +
           `<circle cx="${cx + r * 0.55}" cy="${cy - r * 0.45}" r="${r * 0.85}" fill="#000"/></mask></defs>` +
           `<circle cx="${cx}" cy="${cy}" r="${r}" fill="${C.moon}" mask="url(#${id})"/>`;
  }
  const orb = (day, cx, cy, r) => (day ? sun(cx, cy, r) : moon(cx, cy, r + 3));
  const cloud = (fill, tx = 0, ty = 0, s = 1) =>
    `<path d="${CLOUD}" fill="${fill}" transform="translate(${tx} ${ty}) scale(${s})"/>`;
  const lines = (color, segs, w = 3.5) =>
    `<g stroke="${color}" stroke-width="${w}" stroke-linecap="round">` +
    segs.map(([a, b, c, d]) => `<line x1="${a}" y1="${b}" x2="${c}" y2="${d}"/>`).join("") + `</g>`;
  const dots = (color, pts, r = 2.6) => pts.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${color}"/>`).join("");

  const DRAW = {
    "clear": (d) => orb(d, 32, 32, 12),
    "mostly-clear": (d) => orb(d, 28, 27, 11) + cloud(C.cloud, 27, 30, 0.58),
    // Big sun up and to the right, cloud covering its lower-left third
    "partly-cloudy": (d) => orb(d, 38, 24, 11) + cloud(C.cloud, -1, 15, 0.85),
    "cloudy": () => cloud(C.cloudDark, 12, -2, 0.8) + cloud(C.cloud, -1, 6, 0.95),
    "fog": () => cloud(C.cloud, 0, -8) + lines(C.fog, [[12, 48, 52, 48], [8, 55, 44, 55], [20, 62, 56, 62]]),
    "drizzle": () => cloud(C.cloud, 0, -8) + lines(C.rain, [[22, 48, 21, 52], [32, 50, 31, 54], [42, 48, 41, 52], [27, 57, 26, 61], [37, 57, 36, 61]], 3),
    "rain": () => cloud(C.cloud, 0, -8) + lines(C.rain, [[22, 46, 18, 58], [32, 46, 28, 58], [42, 46, 38, 58]]),
    "sleet": () => cloud(C.cloud, 0, -8) + lines(C.rain, [[22, 46, 19, 55], [40, 46, 37, 55]]) + dots(C.snow, [[31, 52], [26, 60], [44, 60]]),
    "snow": () => cloud(C.cloud, 0, -8) + dots(C.snow, [[20, 49], [32, 49], [44, 49], [26, 58], [38, 58]], 3),
    "thunder": () => cloud(C.cloudDark, 0, -8) + `<path d="M34 40 L25 53 H32 L28 63 L41 48 H34 L38 40z" fill="${C.bolt}"/>`,
  };

  window.weatherIcon = function (name, isDay = true) {
    const draw = DRAW[name] || DRAW.cloudy;
    return `<svg class="wx" viewBox="0 0 64 64" aria-hidden="true">${draw(isDay)}</svg>`;
  };
})();
