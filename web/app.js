// ---------- Outils communs ----------
const dateFormat = new Intl.DateTimeFormat("fr", { dateStyle: "short", timeStyle: "short" });
const timeFormat = new Intl.DateTimeFormat("fr", { timeStyle: "medium" });
const numberFormat = new Intl.NumberFormat("fr", { maximumFractionDigits: 0 });
const percent = new Intl.NumberFormat("fr", { style: "percent", maximumFractionDigits: 0 });

const STEPS = [
  { label: "Détection", events: ["monitoring", "alert"] },
  { label: "Diagnostic", events: ["diagnosis"] },
  { label: "Plan", events: ["plan"] },
  { label: "Action", events: ["action"] },
  { label: "Vérification", events: ["verification"] },
  { label: "Verdict", events: ["resolved", "escalated", "healthy"] },
];
const EVENT_NAMES = {
  started: "Démarrage", alert: "Alerte", monitoring: "Mesures", diagnosis: "Diagnostic", plan: "Plan",
  action: "Action", verification: "Vérification", resolved: "Résolu", escalated: "Transmis à un humain", healthy: "Service sain",
};
const VERDICTS = {
  resolved: ["Résolu et vérifié", "L’agent a corrigé la panne puis vérifié que le service est revenu à la normale."],
  healthy: ["Aucun problème", "Le serveur répond normalement : l’agent n’a rien fait, c’est le comportement attendu."],
  escalated: ["Transmis à un humain", "L’agent a préféré ne pas conclure seul."],
};
const REASONS = {
  approval_required: "L’agent a trouvé quoi faire, mais attend ton autorisation pour agir.",
  security_signal: "Un signal de sécurité est présent : l’agent refuse d’agir seul.",
  unknown_cause: "La lenteur est réelle mais sa cause est inconnue : l’agent prévient un humain.",
  unconfirmed_slowdown: "La lenteur n’est pas confirmée sur trois mesures : pas d’intervention.",
  verification_failed: "L’action n’a pas suffi : la panne est toujours là, un humain doit prendre le relais.",
  action_precondition_failed: "La situation a changé avant l’action : l’agent s’arrête.",
  low_confidence: "Le modèle entraîné n’est pas assez sûr de la cause : aucune action n’est tentée.",
  protected_service: "Ce service stocke des données : l’action est réservée à un humain.",
};
// Mêmes noms que les pannes proposées sur la page de la mini-boutique.
const FAULTS = {
  cpu: "processeur saturé", mem: "mémoire saturée", disk: "disque saturé",
  delay: "réseau lent", loss: "paquets perdus", socket: "connexions épuisées",
};
const FAULT_EXPLANATIONS = {
  cpu: "un processus monopolise le processeur du service",
  mem: "le service consomme de plus en plus de mémoire",
  disk: "les écritures sur le disque du service sont saturées",
  delay: "le réseau du service ajoute du retard à chaque requête",
  loss: "le réseau du service perd une partie de ses paquets",
  socket: "le service n’arrive plus à ouvrir de connexions",
};
const capitalize = text => text.charAt(0).toUpperCase() + text.slice(1);

function renderFaultBox(diagnosis, minConfidence = 0.3) {
  const box = document.querySelector("#fault-box");
  box.hidden = !diagnosis;
  if (!diagnosis) return;
  const top = diagnosis.details.hypotheses[0];
  const uncertain = top.score < minConfidence;
  box.dataset.uncertain = String(uncertain);
  document.querySelector("#fault-type").textContent =
    `${capitalize(FAULTS[top.fault] ?? top.fault)} sur ${top.service}`;
  document.querySelector("#fault-detail").textContent =
    `${capitalize(FAULT_EXPLANATIONS[top.fault] ?? "")}. Confiance du modèle : ${percent.format(top.score)}`
    + (uncertain ? " (trop faible pour agir seul)." : ".");
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function request(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Le serveur ne répond pas. Vérifie que l’API est lancée (python -m uvicorn incident_api:app).");
  }
  if (response.ok) return response.json();
  const body = await response.json().catch(() => ({}));
  throw new Error(typeof body.detail === "string" ? body.detail : `Erreur HTTP ${response.status}`);
}

function showMessage(node, message = "", isError = false) {
  node.hidden = !message;
  node.textContent = message;
  node.classList.toggle("error", isError);
}

function renderVerdict(node, status, events) {
  const [title, text] = VERDICTS[status] ?? [status, ""];
  const reason = events.at(-1)?.details?.reason;
  node.dataset.status = status;
  node.replaceChildren(element("strong", title), element("span", REASONS[reason] ?? text));
}

function renderSteps(list, status, events) {
  const seen = new Set(events.map(event => event.event));
  const reachedSteps = STEPS.map(step => step.events.some(name => seen.has(name)));
  list.replaceChildren(...STEPS.map((step, index) => {
    const item = element("li", undefined, "step");
    const reached = reachedSteps[index];
    // Le trait qui relie deux étapes n'est coloré que si les deux ont été franchies.
    if (reached && index > 0 && reachedSteps[index - 1]) item.dataset.link = "on";
    let state = reached ? "done" : "idle";
    if (index === STEPS.length - 1 && reached) state = status === "escalated" ? "stop" : "good";
    item.dataset.state = state;
    const icon = state === "stop" ? "!" : state === "idle" ? String(index + 1) : "✓";
    item.append(element("span", icon, "step-icon"), element("span", step.label));
    return item;
  }));
}

function renderTimeline(list, events) {
  list.replaceChildren(...events.map(event => {
    const item = element("li");
    const time = event.at ? ` · ${timeFormat.format(new Date(event.at))}` : "";
    item.append(element("strong", `${EVENT_NAMES[event.event] ?? event.event}${time}`), element("p", event.message));
    if (Object.keys(event.details ?? {}).length) {
      item.append(element("pre", JSON.stringify(event.details, null, 2)));
    }
    return item;
  }));
}

function renderBars(container, rows, limit) {
  container.style.setProperty("--limit", `${100 * limit}%`);
  container.replaceChildren(...rows.map(({ label, ratio, value, good }) => {
    const row = element("div", undefined, "bar-row");
    const track = element("span", undefined, "bar-track");
    if (ratio !== null) {
      const fill = element("span", undefined, good ? "bar-fill normal" : "bar-fill");
      fill.style.width = `${Math.min(100, 100 * ratio)}%`;
      track.append(fill);
    }
    row.append(element("span", label), track, element("span", value, "bar-value"));
    return row;
  }));
}

// ---------- Onglets ----------
for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => {
    for (const other of document.querySelectorAll(".tab")) {
      const selected = other === tab;
      other.setAttribute("aria-selected", String(selected));
      document.getElementById(other.getAttribute("aria-controls")).hidden = !selected;
    }
  });
}

// ---------- Onglet 1 : laboratoire ----------
const labEndpoint = "/api/v1/incidents";
const form = document.querySelector("#simulation");
const launch = document.querySelector("#launch");
const refresh = document.querySelector("#refresh");
const notice = document.querySelector("#notice");
const list = document.querySelector("#history-list");
const historyEmpty = document.querySelector("#history-empty");
const scenarioNames = Object.fromEntries(Array.from(
  form.querySelectorAll("input[name=scenario]"), input => [input.value, input.closest("label").querySelector("strong").textContent]));
let activeId;
let selection = 0;
let historyRequest = 0;
let lastMonitoredIncident = null;
let lastLabDiagnosis = null; // diagnostic de l'incident en attente d'autorisation

function median(samples) {
  const times = (samples ?? []).filter(sample => sample.ok).map(sample => sample.ms).sort((a, b) => a - b);
  if (!times.length) return null;
  const middle = Math.floor(times.length / 2);
  return times.length % 2 ? times[middle] : (times[middle - 1] + times[middle]) / 2;
}

function renderIncident(incident) {
  document.querySelector("#truth").hidden = true;
  activeId = incident.id;
  document.querySelector("#current-empty").hidden = true;
  document.querySelector("#current").hidden = false;
  renderVerdict(document.querySelector("#verdict"), incident.status, incident.events);
  renderSteps(document.querySelector("#steps"), incident.status, incident.events);

  const before = incident.events.find(event => event.event === "monitoring");
  const after = incident.events.find(event => event.event === "verification");
  const threshold = before?.details.threshold_ms ?? 250;
  const points = [["Avant", median(before?.details.samples)], ["Après l’action", median(after?.details.samples)]];
  const max = Math.max(threshold * 1.3, ...points.map(([, value]) => value ?? 0));
  document.querySelector("#threshold").textContent = `· la barre verticale marque la limite de ${threshold} ms`;
  renderBars(document.querySelector("#latency"), points.map(([label, value]) => ({
    label, ratio: value === null ? null : value / max, good: value !== null && value <= threshold,
    value: value === null ? "pas de mesure" : `${numberFormat.format(value)} ms`,
  })), threshold / max);

  const diagnosis = incident.events.find(event => event.event === "diagnosis" && event.details.hypotheses);
  renderFaultBox(diagnosis);
  lastLabDiagnosis = diagnosis && incident.status === "escalated" ? diagnosis.details.hypotheses[0] : null;
  document.querySelector("#lab-diagnosis").hidden = !diagnosis;
  if (diagnosis) {
    renderBars(document.querySelector("#lab-hypotheses"), diagnosis.details.hypotheses.map(hypothesis => ({
      label: hypothesis.service, ratio: hypothesis.score, good: false,
      value: `${percent.format(hypothesis.score)} · ${FAULTS[hypothesis.fault] ?? hypothesis.fault}`,
    })), 0.3);
  }
  renderTimeline(document.querySelector("#timeline"), incident.events);
  for (const item of list.querySelectorAll("button")) {
    item.setAttribute("aria-current", String(item.dataset.id === activeId));
  }
}

async function openIncident(id) {
  const token = ++selection;
  try {
    const incident = await request(`${labEndpoint}/${encodeURIComponent(id)}`);
    if (token === selection) renderIncident(incident);
  } catch (error) {
    if (token === selection) showMessage(notice, `Impossible de lire cet incident. ${error.message}`, true);
  }
}

async function refreshHistory() {
  const token = ++historyRequest;
  refresh.disabled = true;
  try {
    const incidents = await request(labEndpoint);
    if (token !== historyRequest) return;
    historyEmpty.hidden = incidents.length > 0;
    historyEmpty.textContent = "Aucun incident pour l’instant.";
    list.replaceChildren(...incidents.map(incident => {
      const item = element("li");
      const button = element("button", undefined, "history-item");
      button.type = "button";
      button.dataset.id = incident.id;
      button.setAttribute("aria-current", String(incident.id === activeId));
      button.addEventListener("click", () => openIncident(incident.id));
      const title = incident.source === "monitoring" ? "Détecté automatiquement"
        : incident.source === "operator" ? "Réparation autorisée" : scenarioNames[incident.scenario];
      const text = element("span");
      const time = element("time", dateFormat.format(new Date(incident.started_at)));
      time.dateTime = incident.started_at;
      text.append(element("strong", title), time);
      const pill = element("span", VERDICTS[incident.status]?.[0] ?? incident.status, "pill");
      pill.dataset.status = incident.status;
      button.append(text, pill);
      item.append(button);
      return item;
    }));
  } catch (error) {
    if (token !== historyRequest) return;
    historyEmpty.hidden = false;
    historyEmpty.textContent = `Historique inaccessible. ${error.message}`;
  } finally {
    if (token === historyRequest) refresh.disabled = false;
  }
}

let repairing = false;
const repairPanel = document.querySelector("#repair-panel");
const repairButton = document.querySelector("#repair");
const repairNotice = document.querySelector("#repair-notice");

function renderRepairPanel(monitoring) {
  repairPanel.hidden = !monitoring.fault_active && !repairing;
  if (repairing) return;
  repairButton.disabled = !monitoring.fault_active;
  const found = lastLabDiagnosis
    ? ` Panne détectée : ${FAULTS[lastLabDiagnosis.fault] ?? lastLabDiagnosis.fault} sur ${lastLabDiagnosis.service}.`
    : "";
  document.querySelector("#repair-text").textContent = monitoring.awaiting_approval
    ? `La sonde a détecté la lenteur et l’agent a fait son diagnostic.${found} Il attend ton autorisation pour réparer.`
    : "La boutique vient d’être cassée : la sonde vérifie la lenteur (trois mesures). Tu peux déjà autoriser l’agent.";
}

function showTruth(incident) {
  const truth = incident.truth;
  const node = document.querySelector("#truth");
  const diagnosis = incident.events.find(event => event.event === "diagnosis" && event.details.hypotheses);
  if (!truth || !diagnosis) { node.hidden = true; return; }
  const top = diagnosis.details.hypotheses[0];
  const right = top.service === truth.service && top.fault === truth.fault;
  node.hidden = false;
  node.textContent = `${right ? "✓" : "✗"} La vraie panne était : ${FAULTS[truth.fault] ?? truth.fault} sur ${truth.service}. `
    + `L’agent a désigné : ${FAULTS[top.fault] ?? top.fault} sur ${top.service}.`;
}

repairButton.addEventListener("click", async () => {
  repairing = true;
  repairButton.disabled = true;
  showMessage(repairNotice, "L’agent analyse, répare et vérifie…");
  try {
    const incident = await request("/api/v1/monitoring/repair", { method: "POST" });
    selection += 1;
    renderIncident(incident);
    showTruth(incident);
    showMessage(repairNotice);
    await refreshHistory();
  } catch (error) {
    showMessage(repairNotice, `Réparation impossible. ${error.message}`, true);
  } finally {
    repairing = false;
  }
});

async function pollMonitoring() {
  const status = document.querySelector("#monitoring-status");
  const dot = document.querySelector("#live-dot");
  const messages = {
    waiting: "Surveillance : première mesure en cours…",
    healthy: "Serveur de test : en bonne santé",
    slow: "Serveur de test : lent",
    responding: "L’agent intervient…",
    checking_recovery: "Vérification du rétablissement…",
    unavailable: "Serveur de test indisponible",
    error: "Erreur de surveillance",
    disabled: "Surveillance désactivée",
  };
  try {
    const monitoring = await request("/api/v1/monitoring");
    dot.dataset.status = monitoring.status;
    renderRepairPanel(monitoring);
    const labLink = document.querySelector("#lab-link");
    labLink.hidden = !monitoring.lab_url;
    if (monitoring.lab_url) labLink.href = monitoring.lab_url;
    const latency = monitoring.last_sample?.ok ? ` · ${numberFormat.format(monitoring.last_sample.ms)} ms` : "";
    status.textContent = `${messages[monitoring.status] ?? monitoring.status}${latency}`;
    const id = monitoring.last_incident_id;
    if (id && id !== lastMonitoredIncident) {
      lastMonitoredIncident = id;
      await refreshHistory();
      // Un nouvel incident détecté par la sonde s'affiche aussitôt.
      if (!launch.disabled && !repairing) await openIncident(id);
    }
  } catch {
    status.textContent = "Surveillance inaccessible";
    delete dot.dataset.status;
  } finally {
    setTimeout(pollMonitoring, 1500);
  }
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (launch.disabled) return;
  launch.disabled = true;
  showMessage(notice, "L’agent travaille… (quelques secondes)");
  try {
    const incident = await request(labEndpoint, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        scenario: form.querySelector("input[name=scenario]:checked").value,
        allow_remediation: document.querySelector("#allow-remediation").checked,
      }),
    });
    selection += 1;
    renderIncident(incident);
    showMessage(notice);
    await refreshHistory();
  } catch (error) {
    showMessage(notice, `Impossible de lancer la situation. ${error.message}`, true);
  } finally {
    launch.disabled = false;
  }
});

refresh.addEventListener("click", refreshHistory);
refreshHistory();
pollMonitoring();

// ---------- Onglet 2 : agent entraîné ----------
const diagnosticApi = "/api/v1/diagnostic";
const diagnosticForm = document.querySelector("#diagnostic-form");
const diagnosticCase = document.querySelector("#diagnostic-case");
const diagnoseButton = document.querySelector("#diagnose");
const diagnosticNotice = document.querySelector("#diagnostic-notice");

function describe(cause) {
  return cause ? `${FAULTS[cause.fault] ?? cause.fault} sur ${cause.service}` : "inconnue";
}

function renderDiagnosis(result) {
  document.querySelector("#diagnostic-empty").hidden = true;
  document.querySelector("#diagnostic-result").hidden = false;
  renderVerdict(document.querySelector("#diagnostic-verdict"), result.status, result.events);
  const leader = result.hypotheses[0];
  const confident = leader.score >= result.min_confidence;
  document.querySelector("#agent-answer").textContent =
    `${confident ? "" : "Hypothèse incertaine : "}${describe(leader)}`;
  document.querySelector("#true-answer").textContent =
    `${result.correct ? "✓ " : "✗ "}${describe(result.expected)}`;
  renderSteps(document.querySelector("#diagnostic-steps"), result.status, result.events);
  renderBars(document.querySelector("#hypotheses"), result.hypotheses.map(hypothesis => ({
    label: hypothesis.service, ratio: hypothesis.score, good: false,
    value: `${percent.format(hypothesis.score)}`,
  })), result.min_confidence);
  renderTimeline(document.querySelector("#diagnostic-timeline"), [
    { event: "started", message: `Incident RCAEval ${result.case}`, details: {} }, ...result.events]);
}

async function loadDiagnostic() {
  const card = document.querySelector("#model-card");
  try {
    const [model, cases] = await Promise.all([request(`${diagnosticApi}/model`), request(`${diagnosticApi}/cases`)]);
    if (model.test) {
      document.querySelector("#stat-accuracy").textContent = percent.format(model.test.exact_rate);
      document.querySelector("#stat-rules").textContent = percent.format(model.test.rules_exact_rate);
    }
    document.querySelector("#stat-train").textContent = model.train_cases;
    card.textContent = `Modèle : ${model.model.replace("_", " ")} · version ${model.version}. ` +
      "En dessous de 30 % de probabilité, l’agent n’agit pas et prévient un humain.";
    // Seules les répétitions 1 et 2 appartiennent au jeu de test : l’agent ne les a jamais vues.
    const testCases = cases.filter(item => /_[12]$/.test(item.case));
    diagnosticCase.replaceChildren(...testCases.map((item, index) => {
      const fault = item.expected ? ` — ${FAULTS[item.expected.fault] ?? item.expected.fault}` : "";
      const option = element("option", `Panne n° ${index + 1}${fault}`);
      option.value = item.case;
      return option;
    }));
  } catch (error) {
    card.textContent = `Agent entraîné indisponible. ${error.message}`;
    diagnoseButton.disabled = true;
  }
}

diagnosticForm.addEventListener("submit", async event => {
  event.preventDefault();
  if (diagnoseButton.disabled || !diagnosticCase.value) return;
  diagnoseButton.disabled = true;
  showMessage(diagnosticNotice, "L’agent analyse les mesures…");
  try {
    renderDiagnosis(await request(diagnosticApi, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ case: diagnosticCase.value, allow_remediation: document.querySelector("#allow-action").checked }),
    }));
    showMessage(diagnosticNotice);
  } catch (error) {
    showMessage(diagnosticNotice, `Impossible de lancer l’agent. ${error.message}`, true);
  } finally {
    diagnoseButton.disabled = false;
  }
});

loadDiagnostic();
