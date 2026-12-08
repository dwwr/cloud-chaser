"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { animate } from "animejs";

const waveWidth = 360;
const waveHeight = 120;
const waveMid = waveHeight / 2;
const wavePoints = 140;

const paletteNames = [
  "--blush",
  "--title",
  "--title-shadow",
  "--legend",
  "--button-ink",
  "--danger",
  "--ok",
  "--file-link",
];

const bands = [
  { freq: 2.4, amp: 0.46, speed: 1 },
  { freq: 5.1, amp: 0.78, speed: 2 },
  { freq: 8.6, amp: 0.34, speed: 3 },
  { freq: 13.2, amp: 0.22, speed: 1 },
  { freq: 3.7, amp: 0.18, speed: 2 },
];

function wavePath(rise: number, phase: number) {
  let d = "";
  for (let i = 0; i <= wavePoints; i += 1) {
    const t = i / wavePoints;
    const x = t * waveWidth;
    const edge = Math.sin(t * Math.PI);
    let sample = 0;
    for (const band of bands) {
      sample +=
        Math.sin(t * band.freq * Math.PI * 2 + phase * band.speed) *
        band.amp;
    }
    const swell = 0.55 + 0.45 * Math.sin(t * 9.5 + phase);
    const y = waveMid + sample * 22 * rise * edge * swell;
    d += `${i === 0 ? "M" : "L"}${x.toFixed(2)} ${y.toFixed(2)}`;
  }
  return d;
}

function paletteColors() {
  const styles = getComputedStyle(document.documentElement);
  const colors: string[] = [];
  for (const name of paletteNames) {
    const color = styles.getPropertyValue(name).trim();
    if (color.startsWith("#") && !colors.includes(color)) {
      colors.push(color);
    }
  }
  return colors;
}

function channel(hex: string, offset: number) {
  return parseInt(hex.slice(offset, offset + 2), 16);
}

function mixStroke(colors: string[], progress: number) {
  const span = colors.length;
  const wrapped = ((progress % span) + span) % span;
  const index = Math.floor(wrapped);
  const next = (index + 1) % span;
  const amount = wrapped - index;
  const from = colors[index];
  const to = colors[next];
  const red = Math.round(
    channel(from, 1) + (channel(to, 1) - channel(from, 1)) * amount,
  );
  const green = Math.round(
    channel(from, 3) + (channel(to, 3) - channel(from, 3)) * amount,
  );
  const blue = Math.round(
    channel(from, 5) + (channel(to, 5) - channel(from, 5)) * amount,
  );
  return `rgb(${red}, ${green}, ${blue})`;
}

export function TitleMark() {
  const titleRef = useRef<HTMLHeadingElement>(null);
  const pathRef = useRef<SVGPathElement>(null);
  const [mainEl, setMainEl] = useState<HTMLElement | null>(null);

  useEffect(() => {
    setMainEl(titleRef.current?.closest("main") ?? null);
  }, []);

  useEffect(() => {
    const title = titleRef.current;
    const path = pathRef.current;
    if (!title || !path || !mainEl) {
      return;
    }
    const titleMove = animate(title, {
      translateX: ["80%", "0%"],
      duration: 450,
      ease: "outCubic",
    });
    const wave = { rise: 0 };
    const driftState = { phase: 0 };
    const colors = paletteColors();
    const color = { step: 0 };
    const draw = () => {
      path.setAttribute("d", wavePath(wave.rise, driftState.phase));
      if (colors.length > 0) {
        path.style.stroke = mixStroke(colors, color.step);
      }
    };
    draw();
    const place = () => {
      const button = document.getElementById("submit");
      if (!button) {
        return;
      }
      const shell = (button.closest(".control") as HTMLElement | null) ?? button;
      const mainBox = mainEl.getBoundingClientRect();
      const buttonBox = button.getBoundingClientRect();
      const shellBox = shell.getBoundingClientRect();
      const center =
        buttonBox.top +
        buttonBox.height / 2 -
        mainBox.top -
        mainEl.clientTop;
      const span = shell.offsetWidth;
      const edgeAtCenter =
        shellBox.left +
        (shellBox.width - span) / 2 -
        mainBox.left -
        mainEl.clientLeft;
      const right = shellBox.right - mainBox.left - mainEl.clientLeft;
      const end = Math.min(edgeAtCenter + span * 0.18, right);
      mainEl.style.setProperty("--wave-center", `${center}px`);
      mainEl.style.setProperty("--wave-left", "0px");
      mainEl.style.setProperty("--wave-width", `${Math.max(end, 0)}px`);
    };
    place();
    const observed = new ResizeObserver(place);
    observed.observe(mainEl);
    const form = document.getElementById("form");
    if (form) {
      observed.observe(form);
    }
    window.addEventListener("resize", place);
    document.fonts?.ready.then(place);
    const waveMove = animate(wave, {
      rise: 1,
      duration: 380,
      ease: "inOutSine",
      loop: true,
      alternate: true,
      onUpdate: draw,
    });
    const drift = animate(driftState, {
      phase: Math.PI * 2,
      duration: 2200,
      ease: "linear",
      loop: true,
      onUpdate: draw,
    });
    const colorMove = animate(color, {
      step: Math.max(colors.length, 1),
      duration: Math.max(colors.length, 1) * 900,
      ease: "linear",
      loop: true,
      onUpdate: draw,
    });
    return () => {
      titleMove.revert();
      waveMove.revert();
      drift.revert();
      colorMove.revert();
      observed.disconnect();
      window.removeEventListener("resize", place);
      mainEl.style.removeProperty("--wave-center");
      mainEl.style.removeProperty("--wave-left");
      mainEl.style.removeProperty("--wave-width");
    };
  }, [mainEl]);

  const wave = (
    <svg
      className="title-wave"
      viewBox={`0 0 ${waveWidth} ${waveHeight}`}
      preserveAspectRatio="none"
      aria-hidden="true"
    >
      <path ref={pathRef} d={`M0 ${waveMid} L${waveWidth} ${waveMid}`} />
    </svg>
  );

  return (
    <>
      <h1 ref={titleRef} style={{ transform: "translateX(80%)" }}>
        Cloud Chaser
      </h1>
      {mainEl ? createPortal(wave, mainEl) : null}
    </>
  );
}
