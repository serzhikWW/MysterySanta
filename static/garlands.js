"use strict";

const garlands = document.querySelector("[data-garlands]");
const garlandToggle = document.querySelector("[data-garland-toggle]");
const garlandStorageKey = "santa-garlands";
let garlandsOn = true;
let unlitBulbs = new Set();

try {
  const saved = JSON.parse(localStorage.getItem(garlandStorageKey));
  if (saved) {
    garlandsOn = saved.on !== false;
    if (Array.isArray(saved.unlit)) unlitBulbs = new Set(saved.unlit);
  }
} catch {
  // The lights also work without browser storage.
}

const bulbs = [];
const bulbsPerSide = 10;

for (const strand of garlands.querySelectorAll("[data-side]")) {
  const left = strand.dataset.side === "left";
  const canvas = strand.querySelector("canvas");
  const context = canvas.getContext("2d");
  const wireX = position => {
    const wave = 0.49 + 0.25 * Math.sin(position * 12.8 + (left ? 0.4 : 1.2))
      + 0.06 * Math.sin(position * 24 - 0.6);
    return left ? wave : 1 - wave;
  };

  if (context) {
    context.strokeStyle = "#7886a2";
    context.lineWidth = 2.7;
    context.beginPath();
    for (let step = 0; step <= 120; step++) {
      const position = step / 120;
      context.lineTo(wireX(position) * canvas.width, position * canvas.height);
    }
    context.stroke();
  }

  for (let index = 0; index < bulbsPerSide; index++) {
    const position = (index + 0.65) / (bulbsPerSide + 0.25);
    const bulb = document.createElement("button");
    const id = `${strand.dataset.side}-${index}`;
    bulb.type = "button";
    bulb.className = "garland-bulb";
    bulb.setAttribute("aria-label", `Лампочка ${index + 1}, ${left ? "левая" : "правая"} гирлянда`);
    bulb.style.left = `${wireX(position) * 100}%`;
    bulb.style.top = `${position * 100}%`;
    bulb.style.setProperty("--lean", `${(wireX(position + 0.01) - wireX(position)) * -720}deg`);
    bulb.addEventListener("click", () => {
      if (unlitBulbs.has(id)) {
        unlitBulbs.delete(id);
      } else {
        unlitBulbs.add(id);
      }
      updateGarlands();
    });
    bulbs.push({ bulb, id });
    strand.append(bulb);
  }
}

function updateGarlands(save = true) {
  garlandToggle.setAttribute("aria-pressed", String(garlandsOn));
  for (const { bulb, id } of bulbs) {
    bulb.disabled = !garlandsOn;
    bulb.setAttribute("aria-pressed", String(garlandsOn && !unlitBulbs.has(id)));
  }
  if (save) {
    try {
      localStorage.setItem(garlandStorageKey, JSON.stringify({ on: garlandsOn, unlit: [...unlitBulbs] }));
    } catch {
      // The current page still keeps the selected setting.
    }
  }
}

garlandToggle.addEventListener("click", () => {
  garlandsOn = !garlandsOn;
  updateGarlands();
});

updateGarlands(false);
garlandToggle.hidden = false;
garlands.hidden = false;
