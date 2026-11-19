"use strict";

const { snapshots, replay, earlyCohort } = snapshotStudy;
const formatNumber = new Intl.NumberFormat("en");
const percent = new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 });
const buttons = document.getElementById("snapshots");
const chart = document.getElementById("soul-chart");
const svgNamespace = "http://www.w3.org/2000/svg";
let selectedTime = 900;

function clock(seconds) {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

function signed(value) {
  return value > 0 ? `+${formatNumber.format(value)}` : formatNumber.format(value);
}

function svg(tag, attributes, label = "") {
  const element = document.createElementNS(svgNamespace, tag);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (label) element.textContent = label;
  return element;
}

function drawChart() {
  const frames = replay.frames.filter(frame => frame.seconds <= selectedTime);
  const width = Math.max(210, Math.round(chart.clientWidth));
  const height = 190;
  const plotLeft = 49;
  const plotRight = width - 17;
  const plotBottom = 158;
  const plotTop = 12;
  const domain = Math.max(1000, Math.ceil(Math.max(...frames.map(frame => Math.abs(frame.teamA - frame.teamB))) / 1000) * 1000);
  const lastTime = Math.max(360, frames.at(-1).seconds);
  const x = time => plotLeft + (time - 180) / (lastTime - 180) * (plotRight - plotLeft);
  const y = gap => plotBottom - (gap + domain) / (2 * domain) * (plotBottom - plotTop);
  chart.setAttribute("viewBox", `0 0 ${width} ${height}`);
  chart.replaceChildren();
  chart.append(svg("title", {}, `Team A soul gap through ${clock(selectedTime)}`));

  for (const gap of [domain, 0, -domain]) {
    chart.append(svg("line", { x1: plotLeft, x2: plotRight, y1: y(gap), y2: y(gap), stroke: "currentColor", opacity: gap === 0 ? 0.42 : 0.17 }));
    chart.append(svg("text", { x: plotLeft - 7, y: y(gap) + 4, "text-anchor": "end", "font-size": 12, fill: "currentColor" },
      gap === 0 ? "0" : `${gap > 0 ? "+" : "−"}${Math.abs(gap) / 1000}k`));
  }

  const xLabels = frames.filter((frame, index) => index === 0 || index === frames.length - 1 || (width >= 480 && index % 2 === 0));
  for (const frame of xLabels) {
    chart.append(svg("text", { x: x(frame.seconds), y: 181, "text-anchor": "middle", "font-size": 12, fill: "currentColor" }, clock(frame.seconds)));
  }
  chart.append(svg("polyline", {
    points: frames.map(frame => `${x(frame.seconds)},${y(frame.teamA - frame.teamB)}`).join(" "),
    fill: "none", stroke: "var(--accent)", "stroke-width": 2.5,
  }));
  for (const frame of frames) {
    const gap = frame.teamA - frame.teamB;
    const dot = svg("circle", { cx: x(frame.seconds), cy: y(gap), r: frame.seconds === selectedTime ? 5 : 3, fill: "var(--accent)" });
    dot.append(svg("title", {}, `${clock(frame.seconds)} · ${signed(gap)} souls`));
    chart.append(dot);
  }
}

function selectTime(seconds) {
  selectedTime = seconds;
  const summary = snapshots.find(row => row.seconds === seconds);
  const frame = replay.frames.find(row => row.seconds === seconds);
  const nonTies = summary.matches - summary.ties;
  for (const button of buttons.children) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.seconds) === seconds));
  }
  document.getElementById("leader-rate").textContent = nonTies ? percent.format(summary.leaderWins / nonTies) : "—";
  document.getElementById("leader-count").textContent = `${summary.leaderWins} of ${nonTies} non-tied matches at ${clock(seconds)}`;
  document.getElementById("team-a").textContent = frame ? formatNumber.format(frame.teamA) : "—";
  document.getElementById("team-b").textContent = frame ? formatNumber.format(frame.teamB) : "—";
  document.getElementById("gap").textContent = frame ? signed(frame.teamA - frame.teamB) : "—";
  document.getElementById("frame-note").textContent = frame
    ? `Observed at ${clock(seconds)} · ${seconds <= 900 ? `${earlyCohort}-match timing comparison` : "later-match coverage"}`
    : `The example replay has no snapshot at ${clock(seconds)}.`;
  drawChart();
}

for (const row of snapshots) {
  const button = document.createElement("button");
  button.type = "button";
  button.dataset.seconds = String(row.seconds);
  button.textContent = clock(row.seconds);
  button.addEventListener("click", () => selectTime(row.seconds));
  buttons.append(button);
}

document.getElementById("replay-id").textContent = `Match ${replay.matchId}`;
selectTime(selectedTime);
new ResizeObserver(drawChart).observe(chart);
