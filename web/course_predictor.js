/**
 * ICT 336 Deadlock Course Predictor
 * Shared interactive prediction form logic for frozen 42-feature continuous model.
 * Complies with strict privacy mandate: zero user data storage (in-memory processing only).
 */
(function (global) {
  "use strict";

  function $(id) {
    return document.getElementById(id);
  }

  function initCoursePredictor() {
    const form = $("course-predictor-form");
    if (!form) return;
    // Idempotent: both the shared auto-init and web/app.js may call this; bind handlers once only.
    if (form.dataset.predictorInit === "1") return;
    form.dataset.predictorInit = "1";

    const presetBtns = document.querySelectorAll(".btn-preset");
    const elapsedInput = $("pred-elapsed");
    const elapsedHint = $("pred-elapsed-hint");
    const coachedSelect = $("pred-coached-team");
    const nwAInput = $("pred-nw-a");
    const nwBInput = $("pred-nw-b");
    const killsAInput = $("pred-kills-a");
    const killsBInput = $("pred-kills-b");
    const deathsAInput = $("pred-deaths-a");
    const deathsBInput = $("pred-deaths-b");
    const assistsAInput = $("pred-assists-a");
    const assistsBInput = $("pred-assists-b");
    const stdAInput = $("pred-std-a");
    const stdBInput = $("pred-std-b");
    const prevAvailCheckbox = $("pred-prev-avail");
    const deathAvailCheckbox = $("pred-death-avail");
    const growthFields = $("growth-lookback-fields");
    const deathFields = $("death-history-fields");
    const intervalInput = $("pred-interval");
    const growthAInput = $("pred-growth-a");
    const growthBInput = $("pred-growth-b");
    const dincAInput = $("pred-dinc-a");
    const dincBInput = $("pred-dinc-b");
    const guardAInput = $("pred-guard-a");
    const guardBInput = $("pred-guard-b");
    const walkAInput = $("pred-walk-a");
    const walkBInput = $("pred-walk-b");
    const baseAInput = $("pred-base-a");
    const baseBInput = $("pred-base-b");
    const shrineAInput = $("pred-shrine-a");
    const shrineBInput = $("pred-shrine-b");
    const patronAInput = $("pred-patron-a");
    const patronBInput = $("pred-patron-b");
    const errorBox = $("predictor-form-error");
    const submitBtn = $("predictor-submit-btn");
    const resetBtn = $("predictor-reset-btn");

    const diffNwChip = $("diff-nw-chip");
    const diffKillsChip = $("diff-kills-chip");
    const diffDeathsChip = $("diff-deaths-chip");

    const meterTeamA = $("meter-team-a");
    const meterTeamB = $("meter-team-b");
    const meterPctA = $("meter-pct-a");
    const meterPctB = $("meter-pct-b");
    const statusBadge = $("pred-status-badge");
    const verdictTitle = $("pred-verdict-title");
    const verdictDesc = $("pred-verdict-desc");
    const takeawayText = $("pred-takeaway-text");

    const chartBarModel = $("chart-bar-model");
    const chartBarSoul = $("chart-bar-soul");
    const chartBarDummy = $("chart-bar-dummy");

    // Model/test-score panel is populated from /api/model-info (saved evaluation receipt),
    // not from hand-typed numbers in the page.
    function loadModelInfo() {
      fetch("/api/model-info")
        .then((r) => (r.ok ? r.json() : null))
        .then((info) => {
          const ev = info && info.evaluation;
          if (!ev) return;
          const setText = (id, text) => {
            const el = $(id);
            if (el) el.textContent = text;
          };
          if (typeof ev.brier === "number") setText("metric-brier", ev.brier.toFixed(4));
          if (typeof ev.class_prior_brier === "number") setText("metric-prior-brier", ev.class_prior_brier.toFixed(4));
          if (typeof ev.auroc === "number") setText("metric-auroc", ev.auroc.toFixed(4));
          const acc = typeof ev.match_balanced_accuracy === "number"
            ? ev.match_balanced_accuracy
            : ev.frame_weighted_accuracy;
          if (typeof acc === "number") {
            setText("metric-accuracy", `${(acc * 100).toFixed(1)}%`);
          }
          if (ev.games) setText("metric-scope", `Final cohort: ${ev.games} games.`);
        })
        .catch(() => {});
    }

    let presetsCache = {};

    function updateElapsedHint() {
      if (!elapsedInput || !elapsedHint) return;
      const s = Number(elapsedInput.value) || 0;
      const m = Math.floor(s / 60);
      const sec = Math.floor(s % 60);
      elapsedHint.textContent = `${s}s = ${m}:${sec < 10 ? "0" : ""}${sec}`;
    }

    function updateDerivedChips() {
      if (!diffNwChip || !diffKillsChip || !diffDeathsChip) return;
      const nwDiff = (Number(nwAInput?.value) || 0) - (Number(nwBInput?.value) || 0);
      const kDiff = (Number(killsAInput?.value) || 0) - (Number(killsBInput?.value) || 0);
      const dDiff = (Number(deathsAInput?.value) || 0) - (Number(deathsBInput?.value) || 0);

      const nwLeadTeam = nwDiff > 0 ? "Hidden King lead" : nwDiff < 0 ? "Archmother lead" : "Even";
      diffNwChip.textContent = `Net Worth: ${nwDiff > 0 ? "+" : ""}${nwDiff.toLocaleString()} (${nwLeadTeam})`;
      diffKillsChip.textContent = `Kills: ${kDiff > 0 ? "+" : ""}${kDiff}`;
      diffDeathsChip.textContent = `Deaths: ${dDiff > 0 ? "+" : ""}${dDiff}`;
    }

    function toggleLookback() {
      if (growthFields && prevAvailCheckbox) {
        growthFields.hidden = !prevAvailCheckbox.checked;
      }
    }

    function toggleDeathHistory() {
      if (deathFields && deathAvailCheckbox) {
        deathFields.hidden = !deathAvailCheckbox.checked;
      }
    }

    function applyPresetData(data) {
      if (!data) return;
      if (data.elapsed_seconds !== undefined && elapsedInput) elapsedInput.value = data.elapsed_seconds;
      if (data.coached_team !== undefined && coachedSelect) coachedSelect.value = data.coached_team;
      if (data.net_worth_a !== undefined && nwAInput) nwAInput.value = data.net_worth_a;
      if (data.net_worth_b !== undefined && nwBInput) nwBInput.value = data.net_worth_b;
      if (data.kills_a !== undefined && killsAInput) killsAInput.value = data.kills_a;
      if (data.kills_b !== undefined && killsBInput) killsBInput.value = data.kills_b;
      if (data.deaths_a !== undefined && deathsAInput) deathsAInput.value = data.deaths_a;
      if (data.deaths_b !== undefined && deathsBInput) deathsBInput.value = data.deaths_b;
      if (data.assists_a !== undefined && assistsAInput) assistsAInput.value = data.assists_a;
      if (data.assists_b !== undefined && assistsBInput) assistsBInput.value = data.assists_b;
      if (data.souls_std_a !== undefined && stdAInput) stdAInput.value = data.souls_std_a;
      if (data.souls_std_b !== undefined && stdBInput) stdBInput.value = data.souls_std_b;

      if (data.previous_snapshot_available !== undefined && prevAvailCheckbox) {
        prevAvailCheckbox.checked = Boolean(data.previous_snapshot_available);
      }
      toggleLookback();

      if (deathAvailCheckbox) {
        const hasDeath = data.death_observation_interval_seconds !== undefined || data.death_increase_since_previous_a !== undefined;
        deathAvailCheckbox.checked = Boolean(hasDeath);
        toggleDeathHistory();
      }

      if (data.death_observation_interval_seconds !== undefined && intervalInput) intervalInput.value = data.death_observation_interval_seconds;
      if (data.souls_growth_a !== undefined && growthAInput) growthAInput.value = data.souls_growth_a;
      if (data.souls_growth_b !== undefined && growthBInput) growthBInput.value = data.souls_growth_b;
      if (data.death_increase_since_previous_a !== undefined && dincAInput) dincAInput.value = data.death_increase_since_previous_a;
      if (data.death_increase_since_previous_b !== undefined && dincBInput) dincBInput.value = data.death_increase_since_previous_b;

      if (data.guardian_lost_a !== undefined && guardAInput) guardAInput.value = data.guardian_lost_a;
      if (data.guardian_lost_b !== undefined && guardBInput) guardBInput.value = data.guardian_lost_b;
      if (data.walker_lost_a !== undefined && walkAInput) walkAInput.value = data.walker_lost_a;
      if (data.walker_lost_b !== undefined && walkBInput) walkBInput.value = data.walker_lost_b;
      if (data.base_lost_a !== undefined && baseAInput) baseAInput.value = data.base_lost_a;
      if (data.base_lost_b !== undefined && baseBInput) baseBInput.value = data.base_lost_b;
      if (data.shrine_lost_a !== undefined && shrineAInput) shrineAInput.value = data.shrine_lost_a;
      if (data.shrine_lost_b !== undefined && shrineBInput) shrineBInput.value = data.shrine_lost_b;
      if (data.patron_lost_a !== undefined && patronAInput) patronAInput.value = data.patron_lost_a;
      if (data.patron_lost_b !== undefined && patronBInput) patronBInput.value = data.patron_lost_b;

      updateElapsedHint();
      updateDerivedChips();
      void submitPrediction();
    }

    async function submitPrediction() {
      if (errorBox) {
        errorBox.hidden = true;
        errorBox.textContent = "";
      }

      function showError(message) {
        if (errorBox) {
          errorBox.textContent = message;
          errorBox.hidden = false;
        }
      }

      // Strict reading: an empty or non-numeric field is an error, never a silent 0.
      const missing = [];
      function readNumber(input, label) {
        const raw = input ? String(input.value).trim() : "";
        const value = raw === "" ? NaN : Number(raw);
        if (!Number.isFinite(value)) missing.push(label);
        return value;
      }
      function readCount(input, label) {
        const value = readNumber(input, label);
        if (Number.isFinite(value) && !Number.isInteger(value)) missing.push(label + " (whole number)");
        return value;
      }

      const elapsed = readNumber(elapsedInput, "Elapsed time");
      const nwA = readNumber(nwAInput, "Team A net worth");
      const nwB = readNumber(nwBInput, "Team B net worth");

      const payload = {
        elapsed_seconds: elapsed,
        coached_team: coachedSelect?.value || "team_a",
        net_worth_a: nwA,
        net_worth_b: nwB,
        kills_a: readCount(killsAInput, "Team A kills"),
        kills_b: readCount(killsBInput, "Team B kills"),
        deaths_a: readCount(deathsAInput, "Team A deaths"),
        deaths_b: readCount(deathsBInput, "Team B deaths"),
        assists_a: readCount(assistsAInput, "Team A assists"),
        assists_b: readCount(assistsBInput, "Team B assists"),
        souls_std_a: readNumber(stdAInput, "Team A souls spread"),
        souls_std_b: readNumber(stdBInput, "Team B souls spread"),
        previous_snapshot_available: Boolean(prevAvailCheckbox?.checked),
        guardian_lost_a: readCount(guardAInput, "Team A Guardians lost"),
        guardian_lost_b: readCount(guardBInput, "Team B Guardians lost"),
        walker_lost_a: readCount(walkAInput, "Team A Walkers lost"),
        walker_lost_b: readCount(walkBInput, "Team B Walkers lost"),
        base_lost_a: readCount(baseAInput, "Team A Base Guardians lost"),
        base_lost_b: readCount(baseBInput, "Team B Base Guardians lost"),
        shrine_lost_a: readCount(shrineAInput, "Team A Shrines lost"),
        shrine_lost_b: readCount(shrineBInput, "Team B Shrines lost"),
        patron_lost_a: readCount(patronAInput, "Team A Patron lost"),
        patron_lost_b: readCount(patronBInput, "Team B Patron lost"),
      };

      if (prevAvailCheckbox?.checked) {
        payload.souls_growth_a = readNumber(growthAInput, "Team A souls growth");
        payload.souls_growth_b = readNumber(growthBInput, "Team B souls growth");
      }

      if (deathAvailCheckbox && deathAvailCheckbox.checked) {
        payload.death_observation_interval_seconds = readNumber(intervalInput, "Death observation interval");
        payload.death_increase_since_previous_a = readCount(dincAInput, "Team A recent deaths");
        payload.death_increase_since_previous_b = readCount(dincBInput, "Team B recent deaths");
      }

      if (missing.length) {
        showError("Error: enter a valid value for: " + missing.join(", ") + ".");
        return;
      }
      if (nwA < 0 || nwB < 0) {
        showError("Error: Net worth cannot be negative.");
        return;
      }
      if (elapsed < 180 || elapsed > 4200) {
        showError("Error: Elapsed match time must be between 180 and 4200 seconds (the range covered by the saved model data).");
        return;
      }

      // Semantic hierarchy invariants
      if (payload.walker_lost_a > payload.guardian_lost_a) {
        if (errorBox) {
          errorBox.textContent = "Error: Team A cannot lose Walkers without losing at least that many Guardians.";
          errorBox.hidden = false;
        }
        return;
      }
      if (payload.walker_lost_b > payload.guardian_lost_b) {
        if (errorBox) {
          errorBox.textContent = "Error: Team B cannot lose Walkers without losing at least that many Guardians.";
          errorBox.hidden = false;
        }
        return;
      }
      if (payload.base_lost_a > payload.walker_lost_a) {
        if (errorBox) {
          errorBox.textContent = "Error: Team A base guardians cannot be lost without losing walkers.";
          errorBox.hidden = false;
        }
        return;
      }
      if (payload.base_lost_b > payload.walker_lost_b) {
        if (errorBox) {
          errorBox.textContent = "Error: Team B base guardians cannot be lost without losing walkers.";
          errorBox.hidden = false;
        }
        return;
      }
      if (payload.patron_lost_a > 0 && payload.shrine_lost_a === 0) {
        if (errorBox) {
          errorBox.textContent = "Error: Team A patron requires at least 1 shrine destroyed.";
          errorBox.hidden = false;
        }
        return;
      }
      if (payload.patron_lost_b > 0 && payload.shrine_lost_b === 0) {
        if (errorBox) {
          errorBox.textContent = "Error: Team B patron requires at least 1 shrine destroyed.";
          errorBox.hidden = false;
        }
        return;
      }

      if (submitBtn) submitBtn.disabled = true;
      if (statusBadge) statusBadge.textContent = "Computing...";

      try {
        const response = await fetch("/api/predict", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await response.json();
        if (!response.ok) {
          throw new Error(data.error || "Prediction request failed");
        }

        const pred = data.prediction;
        const probA = pred.prob_team_a;
        const probB = pred.prob_team_b;
        const pctA = (probA * 100).toFixed(1);
        const pctB = (probB * 100).toFixed(1);

        if (meterTeamA) meterTeamA.style.width = `${pctA}%`;
        if (meterTeamB) meterTeamB.style.width = `${pctB}%`;
        if (meterPctA) meterPctA.textContent = `${pctA}%`;
        if (meterPctB) meterPctB.textContent = `${pctB}%`;

        if (statusBadge) statusBadge.textContent = "Evaluated (Frozen Model)";

        const coached = payload.coached_team;
        const coachedProb = coached === "team_a" ? probA : probB;
        const teamName = coached === "team_a" ? "Hidden King" : "The Archmother";

        if (verdictTitle && verdictDesc && takeawayText) {
          // Probability-band wording only. These prompts are illustrative heuristics for coach
          // judgment; the manual form does not observe Urn, Mid Boss or neutral-objective state.
          const pctText = `${(coachedProb * 100).toFixed(1)}%`;
          if (coachedProb >= 0.70) {
            verdictTitle.textContent = `Strong estimated advantage · ${teamName} (${pctText})`;
            verdictDesc.textContent = "Historical rows like this were usually won by the focus team, but games with this estimate were still lost in a meaningful share of cases.";
            takeawayText.textContent = "Heuristic: protect the lead and avoid low-value deaths; confirm actual map state before committing to an objective.";
          } else if (coachedProb >= 0.55) {
            verdictTitle.textContent = `Moderate estimated lead · ${teamName} (${pctText})`;
            verdictDesc.textContent = "A modest edge. The estimate can change quickly as souls, deaths and objective losses change.";
            takeawayText.textContent = "Heuristic: consolidate economy and look for safe structure pressure; reassess after the next fight or objective change.";
          } else if (coachedProb >= 0.45) {
            verdictTitle.textContent = `Close estimate (${pctText})`;
            verdictDesc.textContent = "The model sees no clear favourite from these inputs.";
            takeawayText.textContent = "Heuristic: avoid uneven fights and staggered deaths; small swings in souls or structures matter most here.";
          } else if (coachedProb >= 0.30) {
            verdictTitle.textContent = `Trailing estimate · ${teamName} (${pctText})`;
            verdictDesc.textContent = "The focus team is behind on these inputs, but historical rows at this level still included comebacks.";
            takeawayText.textContent = "Heuristic: prioritise safe farm and defensive fights near your own structures; avoid trading deaths for little gain.";
          } else {
            verdictTitle.textContent = `Large estimated deficit · ${teamName} (${pctText})`;
            verdictDesc.textContent = "These inputs resemble historical rows that the focus team usually lost.";
            takeawayText.textContent = "Heuristic: stabilise first; any high-risk play is a coach decision, not a model recommendation.";
          }
        }

        function setBar(el, prob) {
          if (!el || typeof prob !== "number" || !Number.isFinite(prob)) return;
          const pct = (prob * 100).toFixed(1);
          el.style.width = `${pct}%`;
          el.textContent = `${pct}%`;
        }

        setBar(chartBarModel, probA);
        if (data.baselines) {
          setBar(chartBarSoul, data.baselines.soul_lead);
          setBar(chartBarDummy, data.baselines.class_prior);
        }
      } catch (err) {
        if (errorBox) {
          errorBox.textContent = `Prediction Error: ${err.message}`;
          errorBox.hidden = false;
        }
        if (statusBadge) statusBadge.textContent = "Error";
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    }

    presetBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        presetBtns.forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const presetId = btn.getAttribute("data-preset");
        if (presetsCache[presetId]) {
          applyPresetData(presetsCache[presetId].data);
        }
      });
    });

    [elapsedInput, nwAInput, nwBInput, killsAInput, killsBInput, deathsAInput, deathsBInput].forEach((el) => {
      if (el) {
        el.addEventListener("input", () => {
          updateElapsedHint();
          updateDerivedChips();
        });
      }
    });

    if (prevAvailCheckbox) {
      prevAvailCheckbox.addEventListener("change", toggleLookback);
    }
    if (deathAvailCheckbox) {
      deathAvailCheckbox.addEventListener("change", toggleDeathHistory);
    }

    form.addEventListener("submit", (e) => {
      e.preventDefault();
      void submitPrediction();
    });

    if (resetBtn) {
      resetBtn.addEventListener("click", () => {
        const defaultPreset = presetBtns[0];
        if (defaultPreset) {
          defaultPreset.click();
        }
      });
    }

    loadModelInfo();

    fetch("/api/presets")
      .then((r) => r.json())
      .then((presets) => {
        presetsCache = presets;
        const activePreset = document.querySelector(".btn-preset.active");
        if (activePreset) {
          const id = activePreset.getAttribute("data-preset");
          if (presets[id]) {
            applyPresetData(presets[id].data);
          }
        }
      })
      .catch(() => {});
  }

  // Export to global scope
  global.initCoursePredictor = initCoursePredictor;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initCoursePredictor);
  } else {
    initCoursePredictor();
  }
})(typeof window !== "undefined" ? window : this);
