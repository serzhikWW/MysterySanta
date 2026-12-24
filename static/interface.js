"use strict";

for (const copyButton of document.querySelectorAll("[data-copy]")) {
  const field = copyButton.dataset.copy ? document.getElementById(copyButton.dataset.copy) : null;
  const status = copyButton.closest("[data-copy-region]").querySelector("[data-copy-status]");
  copyButton.hidden = false;

  copyButton.addEventListener("click", async () => {
    const text = field ? field.value : copyButton.textContent.trim();
    try {
      await navigator.clipboard.writeText(text);
      status.textContent = field ? "Ссылка скопирована." : "Адрес скопирован.";
    } catch {
      if (field) {
        field.focus();
        field.select();
        status.textContent = "Ссылка выделена. Скопируйте её вручную.";
      } else {
        const range = document.createRange();
        range.selectNodeContents(copyButton);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        status.textContent = "Адрес выделен. Скопируйте его вручную.";
      }
    }
  });
}

const chatLog = document.querySelector("[data-chat-log]");
if (chatLog) {
  const dateFormat = new Intl.DateTimeFormat("ru-RU", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  for (const timestamp of chatLog.querySelectorAll("[data-chat-time]")) {
    const date = new Date(timestamp.dateTime);
    if (!Number.isNaN(date.getTime())) {
      timestamp.textContent = dateFormat.format(date).replace(",", "");
    }
  }
  chatLog.scrollTop = chatLog.scrollHeight;
}

const fireworks = document.querySelector("[data-celebration]");

if (fireworks) {
  const bursts = [
    { x: 51, y: 25, delay: 30 },
    { x: 15, y: 44, delay: 180 },
    { x: 86, y: 51, delay: 260 },
    { x: 37, y: 72, delay: 390 },
    { x: 69, y: 81, delay: 570 },
    { x: 78, y: 15, delay: 730 },
    { x: 19, y: 88, delay: 870 },
  ];

  if (fireworks.dataset.celebration === "celebrate-registration") {
    bursts.push({ x: 46, y: 49, delay: 1060 });
  }

  for (const { x, y, delay } of bursts) {
    const burst = document.createElement("div");
    burst.className = "firework";
    burst.style.left = `${x}%`;
    burst.style.top = `${y}%`;
    burst.style.setProperty("--burst-delay", `${delay}ms`);

    for (let index = 0; index < 14; index++) {
      const spark = document.createElement("span");
      spark.className = "firework-spark";
      spark.style.setProperty("--angle", `${index * 360 / 14 + x}deg`);
      burst.append(spark);
    }

    fireworks.append(burst);
  }

  window.setTimeout(() => fireworks.remove(), 2700);
}

const tiltStage = document.querySelector("[data-tilt]");
const preciseMotion = window.matchMedia("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)");

if (tiltStage && preciseMotion.matches) {
  let bounds;

  tiltStage.addEventListener("pointerenter", () => {
    bounds = tiltStage.getBoundingClientRect();
  });

  tiltStage.addEventListener("pointermove", (event) => {
    if (!bounds || !preciseMotion.matches) return;
    const x = (event.clientX - bounds.left) / bounds.width - 0.5;
    const y = (event.clientY - bounds.top) / bounds.height - 0.5;
    tiltStage.style.setProperty("--tilt-x", `${-12 * y}deg`);
    tiltStage.style.setProperty("--tilt-y", `${16 * x}deg`);
  });

  tiltStage.addEventListener("pointerleave", () => {
    bounds = null;
    tiltStage.style.removeProperty("--tilt-x");
    tiltStage.style.removeProperty("--tilt-y");
  });
}
