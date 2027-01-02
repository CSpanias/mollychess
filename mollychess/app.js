"use strict";

const $ = (selector) => document.querySelector(selector);
const DAY = 86400000;
const GROUP_SIZE = 8;
const DEFAULT_EXPLORER_DEPTH = 16;
const MAX_EXPLORER_DEPTH = 30;
const INTERFACE_THEMES = ["light", "dark", "system"];
const systemDarkMode = window.matchMedia("(prefers-color-scheme: dark)");
const RECENT_GAME_LIMIT = 20;
const STARTING_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1";
const USERNAME = /^[A-Za-z0-9_-]{1,50}$/;
const JOURNAL_FIELDS = ["title", "source", "chapter", "sourceUrl", "notes", "cue"];
const STUDY_OUTCOMES = {applied: "Applied", missed: "Missed opportunity", unsure: "Not sure"};
const DEFAULT_MOTIFS = ["Advantage", "Fork", "Pin", "Skewer", "Discovered Attack",
  "Double Attack",
  "Double Check", "Deflection", "Decoy", "Removal of the Defender", "Overloading", "Interference",
  "Zwischenzug", "Trapped Piece", "Promotion", "M1", "M2", "M3", "M4", "M5"];
let state;
let cycleNo = 1;
let groupNo = 0;
let activeUser = "";
let loading = false;
let autoRefreshFailure = "";
let revision = null;
let timer = null;
let audioContext = null;
let selectedReviewId = "";
let selectedJournalId = "";
let pendingJournalLinkId = "";
let journalView = "list";
let reviewDraft = null;
let reviewOpeningDraft = null;
let reviewPositionIndex = 0;
let gameReplay = null;
let gameReplayIndex = 0;
let gameReplayController = null;
let gameVariation = null;
let replayEngineEnabled = false;
let analysing = false;
let explorer = null;
let puzzle = null;
let customDraft = null;
let customPractice = null;
let tacticsSection = "woodpecker";
let openingId = "";
let openingBoard = null;
let openingNoteTimer = null;
let openingReviewDay = "";
const legacyMotifCache = new WeakMap();
const markdownRequests = new WeakMap();

const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, (c) =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c]);
const today = () => new Date().toISOString().slice(0, 10);
const localToday = () => {
  const date = new Date();
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
};
const dateNumber = (date) => Date.parse(`${date}T00:00:00Z`);
function addDays(date, count) {
  const timestamp = dateNumber(date);
  return Number.isFinite(timestamp) ? new Date(timestamp + count * DAY).toISOString().slice(0, 10) : "";
}
const displayDate = (date) => date || "—";
const isInteger = (v, min = 0) => Number.isInteger(v) && v >= min;
function applyInterfaceTheme(theme) {
  document.documentElement.dataset.theme = theme === "system" ? (systemDarkMode.matches ? "dark" : "light") : theme;
}
function selectInterfaceTheme(theme) {
  $(`#interface-theme input[value="${theme}"]`).checked = true;
}
systemDarkMode.addEventListener("change", () => {
  if ((state?.interfaceTheme ?? "light") === "system") applyInterfaceTheme("system");
});
function validSourceUrl(value) {
  if (typeof value !== "string") return false;
  if (!value) return true;
  try { return ["http:", "https:"].includes(new URL(value).protocol); }
  catch { return false; }
}

function notify(message, error = false) {
  const el = $("#puzzle-dialog").open ? $("#puzzle-notice") : $("#notice");
  el.textContent = message;
  el.className = error ? "error" : "";
  el.hidden = false;
  window.scrollTo({top: 0, behavior: "smooth"});
}
function setBusy(button, busy, label) {
  button.disabled = busy;
  button.textContent = busy ? label : button.dataset.label;
}
async function request(path, data, signal) {
  const headers = {"Content-Type": "application/json", "X-Tracker-Request": "1"};
  if (path === "/api/data" && data !== undefined) headers["X-Tracker-Revision"] = revision;
  const response = await fetch(path, data === undefined ? {} : {
    method: "POST",
    headers,
    body: JSON.stringify(data),
    signal,
  });
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`;
    try { message = (await response.json()).error || message; } catch (error) { console.error(error); }
    throw new Error(message);
  }
  return response;
}
async function persist(next) {
  const response = await request("/api/data", next);
  revision = (await response.json()).revision;
  state = next;
}
function clone(value) { return structuredClone(value); }

function makeSet(name, first, last, start, targetDays) {
  const count = last - first + 1;
  const perDay = Math.ceil(count / targetDays);
  return {
    id: crypto.randomUUID(), name, first, last,
    cycles: Array.from({length: 7}, (_, i) => ({
      cycle: i + 1, start: i === 0 ? start : "", finish: "", targetDays: i === 0 ? targetDays : null,
    })),
    exercises: Array.from({length: 7 * count}, (_, i) => ({
      cycle: Math.floor(i / count) + 1,
      position: first + (i % count),
      date: i < count ? addDays(start, Math.floor(i / perDay)) : "",
      seconds: null, score: null, maximum: null, note: "",
    })),
  };
}
function emptyData() {
  const start = addDays(today(), 1);
  const set = makeSet("Easy (1–222)", 1, 222, start, 28);
  return {version: 2, sets: [set], activeSetId: set.id, profiles: {}};
}
function migrateData(data) {
  if (!data || data.version !== 1) return data;
  if (!Array.isArray(data.exercises) || !data.exercises.length || !Array.isArray(data.cycles)) {
    throw new Error("Unsupported or incomplete backup.");
  }
  const {cycles, exercises, ...rest} = data;
  const first = exercises.reduce((min, e) => Math.min(min, e.position), Infinity);
  const last = exercises.reduce((max, e) => Math.max(max, e.position), -Infinity);
  const name = first === 1 && last === 222 ? "Easy (1–222)" : `Exercises ${first}–${last}`;
  const set = {id: "original", name, first, last, cycles, exercises};
  return {
    ...rest, version: 2, sets: [set], activeSetId: set.id,
  };
}
// "Discovered Check" is stored as "Discovered Attack" in older data.
function mergeMotifs(motifs) {
  const merged = new Map();
  for (const motif of motifs) {
    const name = motif.trim().toLowerCase() === "discovered check" ? "Discovered Attack" : motif;
    if (!merged.has(name.trim().toLowerCase())) merged.set(name.trim().toLowerCase(), name);
  }
  return [...merged.values()];
}
function validStudyLines(lines) {
  return Array.isArray(lines) && lines.length > 0 && lines.length <= 100 && lines.every((line) =>
    Array.isArray(line) && line.length > 0 && line.length <= 300 && line.every((move) =>
      move && typeof move.uci === "string" && /^[a-h][1-8][a-h][1-8][qrbn]?$/.test(move.uci) &&
      typeof move.san === "string" && move.san.length > 0 && typeof move.marked === "boolean"));
}
function validateData(data) {
  if (!data || data.version !== 2 || !Array.isArray(data.sets) || !data.sets.length ||
      !data.profiles || typeof data.profiles !== "object" ||
      Array.isArray(data.profiles)) {
    throw new Error("Unsupported or incomplete backup.");
  }
  if (data.interfaceTheme !== undefined && !INTERFACE_THEMES.includes(data.interfaceTheme)) {
    throw new Error("Backup contains an invalid interface theme.");
  }
  if (data.customPuzzles !== undefined) {
    const ids = new Set();
    if (!Array.isArray(data.customPuzzles) || data.customPuzzles.some((item) => {
      if (!item || typeof item.id !== "string" || !item.id || ids.has(item.id) ||
          typeof item.name !== "string" || !item.name.trim() || item.name.length > 100 ||
          (item.category !== undefined && (typeof item.category !== "string" || item.category.length > 100)) ||
          (item.categories !== undefined && (!Array.isArray(item.categories) ||
            item.categories.some((category) => typeof category !== "string" || !category.trim() || category.length > 100) ||
            new Set(item.categories.map((category) => category.trim().toLowerCase())).size !== item.categories.length)) ||
          typeof item.fen !== "string" || !item.fen.trim() || item.fen.length > 120 ||
          typeof item.source !== "string" || item.source.length > 500 ||
          typeof item.text !== "string" || !item.text.trim() || item.text.length > 30000 ||
          (item.needsPractice !== undefined && typeof item.needsPractice !== "boolean") ||
          !validStudyLines(item.lines)) return true;
      ids.add(item.id); return false;
    })) throw new Error("Backup contains invalid custom puzzles.");
  }
  const setIds = new Set();
  for (const set of data.sets) {
    if (!set || typeof set.id !== "string" || !set.id || setIds.has(set.id) ||
        typeof set.name !== "string" || !set.name.trim() ||
        !isInteger(set.first, 1) || !isInteger(set.last, set.first) ||
        !Array.isArray(set.cycles) || set.cycles.length !== 7 ||
        !Array.isArray(set.exercises) || !set.exercises.length) {
      throw new Error("Backup contains an invalid set.");
    }
    if (set.motifs !== undefined && (!set.motifs || typeof set.motifs !== "object" || Array.isArray(set.motifs) ||
        Object.entries(set.motifs).some(([position, motifs]) => !/^[1-9]\d*$/.test(position) ||
          !Array.isArray(motifs) || motifs.some((motif) => typeof motif !== "string" || !motif.trim()) ||
          new Set(motifs.map((motif) => motif.toLowerCase())).size !== motifs.length))) {
      throw new Error("Backup contains invalid puzzle motifs.");
    }
    if (set.puzzles !== undefined && (!set.puzzles || typeof set.puzzles !== "object" || Array.isArray(set.puzzles) ||
        Object.entries(set.puzzles).some(([position, fen]) => !/^[1-9]\d*$/.test(position) ||
          Number(position) < set.first || Number(position) > set.last ||
          typeof fen !== "string" || !fen.trim() || fen.length > 120))) {
      throw new Error("Backup contains invalid puzzle positions.");
    }
    if (set.solutions !== undefined && (!set.solutions || typeof set.solutions !== "object" || Array.isArray(set.solutions) ||
        Object.entries(set.solutions).some(([position, solution]) =>
          !/^[1-9]\d*$/.test(position) || !solution || solution.fen !== set.puzzles?.[position] ||
          typeof solution.text !== "string" || solution.text.length > 30000 ||
          !isInteger(solution.checkmarks) || solution.checkmarks > 99 ||
          (solution.text.trim() ? !validStudyLines(solution.lines) :
            !Array.isArray(solution.lines) || solution.lines.length !== 0)))) {
      throw new Error("Backup contains invalid puzzle solutions.");
    }
    setIds.add(set.id);
    const cycleIds = new Set(set.cycles.map((c) => c.cycle));
    if (cycleIds.size !== 7 || [...cycleIds].some((c) => !isInteger(c, 1) || c > 7)) {
      throw new Error("Backup must contain cycles 1 through 7 for each set.");
    }
    const seen = new Set();
    for (const e of set.exercises) {
      if (!cycleIds.has(e.cycle) || !isInteger(e.position, 1) ||
          (e.seconds !== null && !isInteger(e.seconds)) ||
          (e.score !== null && !isInteger(e.score)) ||
          (e.maximum !== null && !isInteger(e.maximum, 1)) ||
          (e.score !== null && e.maximum !== null && e.score > e.maximum)) {
        throw new Error("Backup contains invalid exercise data.");
      }
      const key = `${e.cycle}:${e.position}`;
      if (seen.has(key)) throw new Error("Backup contains duplicate exercises.");
      seen.add(key);
    }
  }
  if (!setIds.has(data.activeSetId)) throw new Error("Backup has no selected set.");
  if (data.openings !== undefined && (!Array.isArray(data.openings) ||
      data.openings.some((opening) => !opening || typeof opening.id !== "string" || !opening.id ||
        typeof opening.name !== "string" || !opening.name.trim() || opening.name.length > 160 ||
        !["white", "black"].includes(opening.color) || !Array.isArray(opening.lines) ||
        opening.lines.some((line) => !line || typeof line.id !== "string" || !line.id ||
          typeof line.name !== "string" || !line.name.trim() || line.name.length > 160 ||
          typeof line.text !== "string" || line.text.length > 30000 ||
          typeof line.notes !== "string" || line.notes.length > 30000 ||
          (line.source !== undefined && line.source !== "game") ||
          (line.review !== undefined && (!line.review || typeof line.review !== "object" || Array.isArray(line.review) ||
            !Number.isSafeInteger(line.review.interval) || line.review.interval < 0 ||
            typeof line.review.due !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(line.review.due) ||
            !Number.isFinite(dateNumber(line.review.due)) || new Date(dateNumber(line.review.due)).toISOString().slice(0, 10) !== line.review.due ||
            typeof line.review.needsPractice !== "boolean")) ||
          !Array.isArray(line.moves) || (line.moves.length > 0 && (!line.text.trim() || !validStudyLines([line.moves]))) ||
          (line.moves.length === 0 && line.text.trim()) ||
          (line.moveNotes !== undefined && (!Array.isArray(line.moveNotes) ||
            line.moveNotes.length > line.moves.length || line.moveNotes.some((note) => typeof note !== "string") ||
            line.moveNotes.reduce((sum, note) => sum + note.length, 0) > 30000)))))) {
    throw new Error("Backup contains invalid openings.");
  }
  for (const [user, profile] of Object.entries(data.profiles)) {
    if (!USERNAME.test(user) || !Array.isArray(profile.games) || !Array.isArray(profile.ratings) ||
        (profile.autoRefresh !== undefined && typeof profile.autoRefresh !== "boolean") ||
        (profile.refreshRequested !== undefined && typeof profile.refreshRequested !== "boolean") ||
        (profile.refreshMilestones !== undefined && (!Array.isArray(profile.refreshMilestones) ||
          profile.refreshMilestones.some((milestone) => typeof milestone !== "string")))) {
      throw new Error("Backup contains invalid Chess.com profile data.");
    }
  }
  if (data.gameReviews !== undefined && (!Array.isArray(data.gameReviews) ||
      data.gameReviews.some((review) => !review || typeof review.id !== "string" ||
        typeof review.pgn !== "string" || !["white", "black"].includes(review.color) ||
        (review.assessmentDepth !== undefined && (!isInteger(review.assessmentDepth, 1) ||
          review.assessmentDepth > MAX_EXPLORER_DEPTH)) ||
        (review.assessmentEngine !== undefined && typeof review.assessmentEngine !== "string") ||
        (review.assessments !== undefined && (!Array.isArray(review.assessments) ||
          !review.assessments.length || review.assessments.length > 300 ||
          review.assessments.some((assessment) => !assessment || !isInteger(assessment.ply, 1) ||
            typeof assessment.fen !== "string" || typeof assessment.uci !== "string" ||
            !/^[a-h][1-8][a-h][1-8][qrbn]?$/.test(assessment.uci) ||
            ["played", "best", "line", "bestEvaluation", "playedEvaluation"].some((key) => typeof assessment[key] !== "string") ||
            !["best", "good", "inaccuracy", "mistake", "blunder", "allowed_mate", "missed_mate", "alternative"].includes(assessment.rating) ||
            (assessment.why !== undefined && typeof assessment.why !== "string") ||
            (assessment.loss !== null && !isInteger(assessment.loss))))) ||
        !Array.isArray(review.moves) || review.moves.some((move) =>
          !move || typeof move.fen !== "string" || typeof move.whyPlayed !== "string" ||
          typeof move.whyBetter !== "string" ||
          (move.takeaways !== undefined && typeof move.takeaways !== "string"))))) {
    throw new Error("Backup contains invalid game reviews.");
  }
  if (data.recentGames !== undefined && (!data.recentGames || typeof data.recentGames !== "object" ||
      Array.isArray(data.recentGames) || Object.entries(data.recentGames).some(([platform, cache]) =>
        !["chesscom", "lichess"].includes(platform) || !cache || !USERNAME.test(cache.username) ||
        !Array.isArray(cache.games) || cache.games.length > RECENT_GAME_LIMIT ||
        cache.games.some((game) => !game || typeof game.id !== "string" || !game.id ||
          typeof game.pgn !== "string" || !game.pgn.trim() || game.pgn.length > 30000 ||
          !["white", "black"].includes(game.color) ||
          ["date", "opponent", "result", "speed"].some((key) => typeof game[key] !== "string"))))) {
    throw new Error("Backup contains invalid recent games.");
  }
  if (data.analysisSettings !== undefined && (!data.analysisSettings ||
      typeof data.analysisSettings !== "object" || Array.isArray(data.analysisSettings) ||
      !isInteger(data.analysisSettings.explorerDepth, 1) ||
      data.analysisSettings.explorerDepth > MAX_EXPLORER_DEPTH)) {
    throw new Error("Backup contains invalid analysis settings.");
  }
  const journalIds = new Set();
  if (data.journalNotes !== undefined && (!Array.isArray(data.journalNotes) ||
      data.journalNotes.some((note) => {
        if (!note || typeof note.id !== "string" || !note.id || journalIds.has(note.id) ||
            JOURNAL_FIELDS.some((field) => field !== "sourceUrl" && typeof note[field] !== "string") ||
            (note.sourceUrl !== undefined && !validSourceUrl(note.sourceUrl)) ||
            !note.title.trim() || !note.notes.trim()) return true;
        journalIds.add(note.id);
        return false;
      }))) {
    throw new Error("Backup contains invalid journal notes.");
  }
  for (const set of data.sets) {
    for (const [position, motifs] of Object.entries(set.motifs || {})) set.motifs[position] = mergeMotifs(motifs);
  }
  for (const item of data.customPuzzles || []) {
    if (item.categories) item.categories = mergeMotifs(item.categories);
    if (item.category) item.category = mergeMotifs([item.category])[0];
  }
  for (const review of data.gameReviews || []) {
    if (review.openingLink !== undefined) {
      const link = review.openingLink;
      const opening = (data.openings || []).find((item) => item.id === link?.openingId);
      if (!link || typeof link !== "object" || Array.isArray(link) || !opening ||
          typeof link.lineId !== "string" ||
          (link.lineId && !opening.lines.some((line) => line.id === link.lineId))) {
        throw new Error("Backup contains invalid opening links.");
      }
    }
    for (const move of review.moves) {
      if (move.studyLinks === undefined) continue;
      const seen = new Set();
      if (!Array.isArray(move.studyLinks) || move.studyLinks.some((link) => {
        if (!link || typeof link.noteId !== "string" || !journalIds.has(link.noteId) ||
            seen.has(link.noteId) || !Object.hasOwn(STUDY_OUTCOMES, link.outcome) ||
            typeof link.observation !== "string") return true;
        seen.add(link.noteId);
        return false;
      })) throw new Error("Backup contains invalid journal links.");
    }
    if (review.positionLinks !== undefined) {
      const positions = new Set();
      if (!Array.isArray(review.positionLinks) || review.positionLinks.some((position) => {
        if (!position || !isInteger(position.index) || position.index > 300 ||
            positions.has(position.index) || typeof position.fen !== "string" || !position.fen ||
            typeof position.label !== "string" || !position.label ||
            !Array.isArray(position.links) || !position.links.length) return true;
        positions.add(position.index);
        const seen = new Set();
        return position.links.some((link) => {
          if (!link || typeof link.noteId !== "string" || !journalIds.has(link.noteId) ||
              seen.has(link.noteId) || !Object.hasOwn(STUDY_OUTCOMES, link.outcome) ||
              typeof link.observation !== "string") return true;
          seen.add(link.noteId);
          return false;
        });
      })) throw new Error("Backup contains invalid journal links.");
    }
  }
  if (data.weeklyPlans !== undefined && (!data.weeklyPlans || typeof data.weeklyPlans !== "object" ||
      Array.isArray(data.weeklyPlans) || Object.entries(data.weeklyPlans).some(([week, plan]) =>
        !/^\d{4}-\d{2}-\d{2}$/.test(week) || !plan || typeof plan !== "object" ||
        ["reviewsDone", "reviewsTarget", "studyDone", "studyTarget"].some((key) =>
          !isInteger(plan[key]) || plan[key] > 999) ||
        ["reviewsStretch", "studyStretch"].some((key) =>
          plan[key] != null && (!isInteger(plan[key]) || plan[key] > 999)) ||
        (plan.reviewsStretch != null && plan.reviewsStretch < plan.reviewsTarget) ||
        (plan.studyStretch != null && plan.studyStretch < plan.studyTarget)))) {
    throw new Error("Backup contains invalid weekly plans.");
  }
}
function selectedReview() { return (state.gameReviews || []).find((review) => review.id === selectedReviewId); }
function dirtyReview() {
  const review = selectedReview();
  if (!review || !reviewDraft) return false;
  return reviewOpeningDraft?.openingId !== review.openingLink?.openingId ||
    reviewOpeningDraft?.lineId !== review.openingLink?.lineId ||
    reviewDraft.some((move, index) =>
    ["whyPlayed", "whyBetter", "takeaways"].some((field) =>
      (move[field] ?? "") !== (review.moves[index][field] ?? "")) ||
    JSON.stringify(move.studyLinks || []) !== JSON.stringify(review.moves[index].studyLinks || []));
}
function canLeaveReview() {
  return (!dirtyReview() && !dirtyReplayLink()) || window.confirm("Discard unsaved game review changes?");
}
function dirtyReplayLink() {
  const observation = $("#replay-link-observation");
  return !!observation && observation.value !== observation.defaultValue;
}
function canLeaveReplayLink() {
  return !dirtyReplayLink() || window.confirm("Discard the unsaved journal link observation?");
}
function selectedJournal() { return (state.journalNotes || []).find((note) => note.id === selectedJournalId); }
function journalValues() {
  return Object.fromEntries(JOURNAL_FIELDS.map((field) => [field, $(`#journal-${field}`).value]));
}
function dirtyJournal() {
  const saved = selectedJournal(), values = journalValues();
  return JOURNAL_FIELDS.some((field) => values[field] !== (saved?.[field] ?? ""));
}
function canLeaveJournal() {
  return !dirtyJournal() || window.confirm("Discard unsaved journal changes?");
}
function openingNotes(line) {
  return line.moveNotes || line.notes.split("\n");
}
function dirtyOpeningNote() {
  return !!openingBoard && ["study", "edit"].includes(openingBoard.mode) && openingBoard.index > 0 &&
    $("#opening-move-note").value !== (openingNotes(openingBoard.line)[openingBoard.index - 1] || "");
}
function dirtyOpening() {
  return !!$("#opening-name").value.trim() || (!!openingId && !!$("#opening-line-name").value) ||
    !!openingBoard?.pendingReview || dirtyOpeningNote() || (!!openingBoard && openingBoard.mode === "edit" &&
      $("#opening-board-name").value !== openingBoard.line.name);
}
function canLeaveOpening() {
  if (openingBoard?.pendingReview) {
    notify("Save the opening review before leaving. Use Retry saving review.", true);
    return false;
  }
  if (dirtyOpeningNote()) {
    void saveOpeningNote();
    notify("Saving the move note. Try again when it has saved.");
    return false;
  }
  return !dirtyOpening() || window.confirm("Discard unsaved opening changes?");
}
function dirtyWeeklyPlan() {
  const form = $("#weekly-plan-form"), plan = state.weeklyPlans?.[form.dataset.week] ||
    {reviewsDone: 0, reviewsTarget: 0, studyDone: 0, studyTarget: 0};
  return [["reviews-done", "reviewsDone"], ["reviews-target", "reviewsTarget"], ["reviews-stretch", "reviewsStretch"],
    ["study-done", "studyDone"], ["study-target", "studyTarget"], ["study-stretch", "studyStretch"]]
    .some(([field, key]) => $(`#weekly-${field}`).value !== String(plan[key] ?? ""));
}
function closeExplorer() {
  if (explorer) {
    explorer.controller?.abort();
    explorer.gameController?.abort();
    explorer.continuationController?.abort();
    explorer = null;
  }
}
function explorerBoard(position, color, selected, preview, readOnly = false) {
  const symbols = {k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟"};
  const rows = position.fen.split(" ")[0].split("/").map((rank) => [...rank].flatMap((piece) =>
    /\d/.test(piece) ? Array(Number(piece)).fill("") : [piece]));
  const squares = [];
  for (let rank = 0; rank < 8; rank++) for (let file = 0; file < 8; file++) {
    const r = color === "black" ? 7 - rank : rank, f = color === "black" ? 7 - file : file;
    const square = `${"abcdefgh"[f]}${8 - r}`, piece = rows[r][f];
    const target = selected && position.moves.some((move) => move.slice(0, 4) === selected + square);
    const suggested = preview && (preview.slice(0, 2) === square || preview.slice(2, 4) === square);
    const label = `${square}${piece ? ` ${piece === piece.toUpperCase() ? "white" : "black"} ${{k:"king",q:"queen",r:"rook",b:"bishop",n:"knight",p:"pawn"}[piece.toLowerCase()]}` : " empty"}${suggested ? ", suggested move" : ""}`;
    const rankLabel = file === 0 ? `<span class="board-coordinate board-rank" aria-hidden="true">${8 - r}</span>` : "";
    const fileLabel = rank === 7 ? `<span class="board-coordinate board-file" aria-hidden="true">${"abcdefgh"[f]}</span>` : "";
    const pieceMarkup = piece ? `<span class="chess-piece ${piece === piece.toUpperCase() ? "white-piece" : "black-piece"}" aria-hidden="true">${symbols[piece.toLowerCase()]}</span>` : "";
    const classes = `${(rank + file) % 2 ? "dark" : "light"}${selected === square ? " selected" : ""}${target ? " target" : ""}${suggested ? " suggested" : ""}`;
    squares.push(readOnly
      ? `<span class="board-cell ${classes}" data-square="${square}" role="img" aria-label="${label}">${pieceMarkup}${rankLabel}${fileLabel}</span>`
      : `<button type="button" class="${classes}" data-square="${square}" aria-label="${label}" aria-pressed="${selected === square}">${pieceMarkup}${rankLabel}${fileLabel}</button>`);
  }
  return `<div class="explorer-board" role="group" aria-label="${readOnly ? "Game position" : "Interactive chessboard"}">${squares.join("")}</div>`;
}
function renderExplorerPosition() {
  const panel = $("#position-explorer"), position = explorer.position;
  panel.querySelector(".explorer-position").innerHTML = explorerBoard(position, selectedReview().color, explorer.selected, explorer.variation[0]);
  panel.querySelector(".explorer-turn").textContent = position.result
    ? `Game over: ${position.result}` : `${position.turn} to move`;
  panel.querySelector(".explorer-history").textContent = explorer.history.length > 1
    ? `Exploring: ${moveText(explorer.history[0].fen, explorer.history.slice(1))}`
    : "Starting position";
  panel.querySelector(".explorer-choice").textContent = explorer.choice ? `Following: ${explorer.choice}` : "";
  panel.querySelector('[data-explorer="back"]').disabled = explorer.history.length < 2;
  panel.querySelector('[data-explorer="reset"]').disabled = explorer.history.length < 2;
  panel.querySelector('[data-explorer="next"]').disabled = !explorer.variation.length;
}
function explorerStatus(message, error = false, active = false, depth = "") {
  const status = $("#position-explorer .explorer-status");
  status.textContent = message;
  status.classList.toggle("error-text", error);
  $("#position-explorer .explorer-depth").textContent = depth;
  $("#position-explorer .explorer-progress").hidden = !active;
}
function evaluationLabel(info, color) {
  const sign = color === "white" ? 1 : -1;
  if (info.mate !== null) {
    const winner = info.mateWinner ?? (info.mate > 0 ? "white" : "black");
    const forYou = winner === color, side = forYou ? "for you" : "against you";
    const description = info.mate === 0 ? `Checkmate ${side}` : `Mate ${side} in ${Math.abs(info.mate)}`;
    return `${description} (${forYou ? "+" : "-"}M${Math.abs(info.mate)})`;
  }
  const score = info.cp * sign / 100;
  const magnitude = Math.abs(score);
  const assessment = magnitude < 0.3 ? "Roughly equal" :
    `${magnitude < 1 ? "Slight advantage" : magnitude < 3 ? "Advantage" : "Large advantage"} ${score > 0 ? "for you" : "for your opponent"}`;
  return `${assessment} (${score >= 0 ? "+" : ""}${score.toFixed(2)})`;
}
function comparisonLabel(info, top, color) {
  if (!top) return "";
  if (info.depth !== top.depth) return "Comparison unavailable: different search levels.";
  if (info.mate === null && top.mate === null) {
    const difference = (info.cp - top.cp) * (color === "white" ? 1 : -1);
    if (difference === 0) return "Same evaluation as top choice.";
    return `${(Math.abs(difference) / 100).toFixed(2)} pawns ${difference > 0 ? "better" : "worse"} for you than top choice.`;
  }
  if (info.mate !== null && top.mate !== null) {
    const winner = info.mateWinner ?? (info.mate > 0 ? "white" : "black");
    const topWinner = top.mateWinner ?? (top.mate > 0 ? "white" : "black");
    if (winner === topWinner) {
      const difference = Math.abs(info.mate) - Math.abs(top.mate);
      if (difference === 0) return "Same mate estimate as top choice.";
      const timing = winner === color ? (difference > 0 ? "slower" : "faster") : (difference > 0 ? "later" : "sooner");
      return `Mate ${winner === color ? "for you" : "against you"} is ${Math.abs(difference)} ${Math.abs(difference) === 1 ? "move" : "moves"} ${timing} than top choice.`;
    }
  }
  return "Mate scores cannot be compared in pawns.";
}
function positionChangeLabel(before, after, color) {
  if (!before || !after) return "Analysing the evaluation after your move…";
  if (before.depth !== after.depth) return "Evaluation change unavailable: different search levels.";
  const score = (info) => {
    if (info.mate !== null) {
      const winner = info.mateWinner ?? (info.mate > 0 ? "white" : "black");
      return `${winner === color ? "+" : "-"}M${Math.abs(info.mate)}`;
    }
    const value = info.cp * (color === "white" ? 1 : -1) / 100;
    return `${value >= 0 ? "+" : ""}${value.toFixed(2)}`;
  };
  const values = `Evaluation before → after: ${score(before)} → ${score(after)}.`;
  if (before.mate !== null || after.mate !== null) return `${values} Mate scores are not pawn values.`;
  const difference = (after.cp - before.cp) * (color === "white" ? 1 : -1) / 100;
  return `${values} Change: ${difference >= 0 ? "+" : ""}${difference.toFixed(2)} pawns.`;
}
function renderVariation(element, line, moves, action = "explorer") {
  element.replaceChildren();
  const tokens = (line || "").split(/(\d+\.(?:\.\.)?|\s+)/).filter(Boolean);
  const notation = tokens.filter((token) => !/^\s+$/.test(token) && !/^\d+\.(?:\.\.)?$/.test(token));
  if (!moves?.length || notation.length !== moves.length) {
    element.textContent = line || "Stockfish did not return a continuation for your move.";
    return;
  }
  let index = 0;
  for (const token of tokens) {
    if (/^\s+$/.test(token) || /^\d+\.(?:\.\.)?$/.test(token)) {
      element.append(document.createTextNode(token));
      continue;
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "variation-move";
    button.dataset[action] = "jump-line";
    button.dataset.moves = JSON.stringify(moves.slice(0, index + 1).map((uci, i) => ({uci, san: notation[i]})));
    button.dataset.remaining = JSON.stringify(moves.slice(index + 1));
    button.textContent = token;
    button.setAttribute("aria-label", `Play through ${token}`);
    element.append(button);
    index++;
  }
}
async function readEngineStream(payload, signal, onRecord) {
  const stream = await request("/api/stream-position", payload, signal);
  const reader = stream.body.getReader(), decoder = new TextDecoder();
  let pending = "";
  while (true) {
    const {value, done} = await reader.read();
    pending += decoder.decode(value || new Uint8Array(), {stream: !done});
    const records = pending.split("\n");
    pending = records.pop();
    for (const record of records) {
      if (!record) continue;
      const info = JSON.parse(record);
      if (info.error) throw new Error(info.error);
      if (signal.aborted || onRecord(info) === false) return;
    }
    if (done) {
      if (pending.trim()) throw new Error("Engine analysis ended unexpectedly.");
      return;
    }
  }
}
async function loadExplorerPosition(move, history, variation = []) {
  const current = explorer;
  current.controller?.abort();
  current.gameController?.abort();
  const controller = new AbortController();
  current.controller = controller;
  const panel = $("#position-explorer");
  current.playedReady = false;
  current.positionReady = false;
  $("#snapshot-study").disabled = true;
  panel.querySelectorAll(".explorer-line").forEach((line) => { line.hidden = true; });
  panel.querySelector(".played-result").hidden = history.length !== 1 || !!move;
  panel.querySelector(".played-evaluation").textContent = "Analysing your move…";
  panel.querySelector(".played-comparison").textContent = "";
  panel.querySelector(".played-line").textContent = "Analysing…";
  panel.querySelector(".played-rank").hidden = true;
  panel.querySelector(".played-change").hidden = true;
  panel.querySelector('[data-explorer="played-line"]').disabled = true;
  panel.querySelector(".explorer-position").innerHTML = "";
  panel.querySelector('[data-explorer="back"]').disabled = true;
  panel.querySelector('[data-explorer="reset"]').disabled = true;
  panel.querySelector('[data-explorer="next"]').disabled = true;
  panel.querySelector('[data-explorer="stop"]').disabled = false;
  explorerStatus("Loading position…");
  try {
    const moves = history.slice(1).map((item) => item.uci);
    if (move) moves.push(move);
    const response = await request("/api/explore-position", {fen: history[0].fen, moves}, controller.signal);
    const position = await response.json();
    if (explorer !== current || controller.signal.aborted) return;
    current.position = position;
    current.positionReady = true;
    $("#snapshot-study").disabled = !!position.result;
    current.selected = "";
    current.history = move ? [...history, {fen: position.fen, san: position.san, uci: move}] : history;
    current.variation = variation;
    renderExplorerPosition();
    if (position.result) {
      explorerStatus("This position has ended.");
      panel.querySelector('[data-explorer="stop"]').disabled = true;
      return;
    }
    if (!current.revealed) {
      explorerStatus("Suggestions are hidden. Think about the position first.");
      panel.querySelector('[data-explorer="stop"]').disabled = true;
      return;
    }
    explorerStatus("Stockfish is analysing", false, true);
    const targetDepth = state.analysisSettings?.explorerDepth ?? DEFAULT_EXPLORER_DEPTH;
    const originalPosition = moves.length === 0;
    panel.querySelector(".played-result").hidden = !originalPosition;
    panel.querySelector(".played-change").hidden = !originalPosition;
    panel.querySelector(".played-change").textContent = "Analysing the evaluation after your move…";
    const payload = {fen: history[0].fen, moves, depth: targetDepth};
    if (originalPosition) payload.played = selectedReview().moves[current.index].played;
    let depth = 0, completed = false, playedInfo = null, afterInfo = null, playedVariation = "";
    const lines = new Map();
    function renderComparisons() {
      const top = lines.get(1), color = selectedReview().color;
      for (const [index, info] of lines) {
        panel.querySelector(`.explorer-line[data-line="${index}"] .line-comparison`).textContent =
          index === 1 ? "" : comparisonLabel(info, top, color);
      }
      if (playedInfo) {
        const rank = [...lines.entries()].find(([, info]) =>
          top && info.depth === top.depth && info.move === playedInfo.move)?.[0];
        const rankLabel = panel.querySelector(".played-rank");
        rankLabel.hidden = !rank;
        if (rank) rankLabel.textContent = `Stockfish's ${["", "1st", "2nd", "3rd"][rank]} choice`;
        panel.querySelector(".played-evaluation").textContent = evaluationLabel(playedInfo, color);
        panel.querySelector(".played-comparison").textContent = comparisonLabel(playedInfo, top, color);
        const playedLine = panel.querySelector(".played-line");
        const variation = JSON.stringify([playedInfo.line, playedInfo.moves]);
        if (variation !== playedVariation) {
          renderVariation(playedLine, playedInfo.line, playedInfo.moves);
          playedVariation = variation;
        }
        const follow = panel.querySelector('[data-explorer="played-line"]');
        follow.disabled = !playedInfo.moves?.length;
        follow.dataset.variation = JSON.stringify(playedInfo.moves || []);
      }
      if (originalPosition) panel.querySelector(".played-change").textContent = positionChangeLabel(top, afterInfo, color);
    }
    await readEngineStream(payload, controller.signal, (info) => {
      if (explorer !== current) return false;
      if (info.complete) { completed = true; depth = info.depth; return; }
      if (info.type === "phase" && info.phase === "played") {
        explorerStatus("Evaluating your move", false, true);
        return;
      }
      if (info.type === "phase" && info.phase === "after") {
        explorerStatus("Evaluating the position after your move", false, true);
        return;
      }
      if (info.type === "after") {
        afterInfo = info;
        renderComparisons();
        return;
      }
      if (info.type === "played") {
        playedInfo = info;
        current.playedReady = true;
        panel.querySelector(".explorer-depth").textContent = `(depth ${info.depth} / ${targetDepth})`;
        renderComparisons();
        return;
      }
      const line = panel.querySelector(`.explorer-line[data-line="${info.index}"]`);
      if (!line) return;
      lines.set(info.index, info);
      depth = Math.max(depth, info.depth);
      panel.querySelector(".explorer-depth").textContent = `(depth ${depth} / ${targetDepth})`;
      const button = line.querySelector("button");
      button.querySelector("strong").textContent = info.description;
      button.querySelector(".line-evaluation").textContent = evaluationLabel(info, selectedReview().color);
      button.dataset.variation = JSON.stringify(info.moves);
      renderVariation(line.querySelector(".line-notation"), info.line, info.moves);
      line.hidden = false;
      renderComparisons();
    });
    if (!controller.signal.aborted) {
      if (!completed) throw new Error("Engine analysis ended unexpectedly.");
      if (!lines.has(1)) throw new Error("No top-choice evaluation was returned.");
      if (originalPosition && !playedInfo) throw new Error("No evaluation was returned for your move.");
      if (originalPosition && !afterInfo) throw new Error("No evaluation was returned for the position after your move.");
      explorerStatus("Analysis complete", false, false, `(depth ${depth} / ${targetDepth})`);
    }
  } catch (error) {
    if (error.name !== "AbortError" && explorer === current && !controller.signal.aborted) {
      if (current.position) renderExplorerPosition();
      if (!current.playedReady) panel.querySelector(".played-evaluation").textContent = "Your move could not be evaluated.";
      if (!panel.querySelector(".played-change").hidden) panel.querySelector(".played-change").textContent = "Evaluation change unavailable.";
      explorerStatus(`Analysis failed: ${error.message}`, true);
    }
  } finally {
    if (explorer === current && current.controller === controller) {
      panel.querySelector('[data-explorer="stop"]').disabled = true;
    }
  }
}
function startExplorer(index) {
  closeExplorer();
  const review = selectedReview(), move = review.moves[index];
  explorer = {index, position: null, selected: "", revealed: false, variation: [], choice: "", lineAnchor: null,
    history: [{fen: move.fen, san: ""}], controller: null, gameController: null};
  loadExplorerPosition(null, explorer.history);
  if (Number.isInteger(move.ply)) loadGameContinuation(explorer, review, move);
}
async function loadGameContinuation(current, review, move) {
  const line = $("#position-explorer .game-continuation-line");
  const controller = new AbortController();
  current.continuationController = controller;
  try {
    const response = await request("/api/game-continuation", {
      pgn: review.pgn, ply: move.ply, fen: move.fen,
    }, controller.signal);
    const game = await response.json();
    if (explorer !== current || controller.signal.aborted) return;
    current.gameLine = game;
    line.textContent = game.line;
  } catch (error) {
    if (error.name !== "AbortError" && explorer === current) {
      line.textContent = `Unable to load game continuation: ${error.message}`;
      line.classList.add("error-text");
    }
  }
}
function resizeJournalField(textarea) {
  if (!textarea.getClientRects().length) return;
  const {scrollX, scrollY} = window;
  textarea.style.height = "0px";
  textarea.style.height = `${textarea.scrollHeight + textarea.offsetHeight - textarea.clientHeight}px`;
  // Collapsing the field shortens the page, which can move the scroll position.
  window.scrollTo({left: scrollX, top: scrollY, behavior: "instant"});
}
function resizeJournalFields() {
  for (const field of ["notes", "cue"]) resizeJournalField($(`#journal-${field}`));
}
async function renderMarkdown(element, text) {
  const marker = {};
  markdownRequests.set(element, marker);
  element.textContent = text ? "Rendering note…" : "";
  element.classList.remove("error-text");
  if (!text) return;
  try {
    const response = await request("/api/render-markdown", {text});
    const result = await response.json();
    if (typeof result.html !== "string") throw new Error("Invalid Markdown response.");
    if (element.isConnected && markdownRequests.get(element) === marker) element.innerHTML = result.html;
  } catch (error) {
    if (element.isConnected && markdownRequests.get(element) === marker) {
      element.classList.add("error-text");
      element.textContent = `Unable to render Markdown: ${error.message}\n\n${text}`;
    }
  }
}
function renderJournal() {
  const entries = state.journalNotes || [], note = selectedJournal();
  $("#journal-library").hidden = journalView !== "list";
  $("#journal-entry").hidden = journalView === "list";
  $("#journal-reading").hidden = journalView !== "read";
  $("#journal-editor").hidden = journalView !== "edit";
  $("#journal-edit").hidden = journalView !== "read";
  $("#journal-list").innerHTML = entries.length ? entries.map((item) =>
    `<button type="button" class="journal-card" data-journal-id="${escapeHTML(item.id)}">
      <span class="journal-card-label">STUDY NOTE</span><strong>${escapeHTML(item.title)}</strong>
      <span class="journal-card-preview">${escapeHTML(item.notes)}</span><span class="journal-card-open">Read note <span aria-hidden="true">→</span></span></button>`
  ).join("") : '<p class="journal-empty">Your notebook is empty. Add a note to start collecting your ideas.</p>';
  for (const field of JOURNAL_FIELDS) $(`#journal-${field}`).value = note?.[field] ?? "";
  $("#journal-reading-title").textContent = note?.title ?? "";
  void renderMarkdown($("#journal-reading-notes"), journalView === "read" ? note?.notes ?? "" : "");
  $("#journal-reading-cue").hidden = !note?.cue;
  $("#journal-reading-cue p").textContent = note?.cue ?? "";
  const source = $("#journal-reading-source"), sourceLink = source.querySelector("a");
  source.hidden = !(note?.source || note?.chapter || note?.sourceUrl);
  sourceLink.hidden = !note?.sourceUrl;
  sourceLink.textContent = note?.source || "View source";
  if (note?.sourceUrl) sourceLink.href = note.sourceUrl;
  else sourceLink.removeAttribute("href");
  source.querySelector("span").textContent = note?.sourceUrl
    ? (note.chapter ? ` · ${note.chapter}` : "")
    : [note?.source, note?.chapter].filter(Boolean).join(" · ");
  $("#journal-links-menu").hidden = journalView !== "read";
  $("#journal-links-menu").open = false;
  resizeJournalFields();
  $("#journal-delete").disabled = !note;
  const history = [];
  if (note) {
    for (const review of state.gameReviews || []) {
      review.moves.forEach((move, index) => {
        const link = (move.studyLinks || []).find((item) => item.noteId === note.id);
        if (!link) return;
        history.push(`<li><button type="button" class="journal-history-button" data-review-id="${escapeHTML(review.id)}" data-position-index="${index}">
          ${escapeHTML(review.white)} vs ${escapeHTML(review.black)} · Move ${escapeHTML(move.moveNumber)}${review.color === "black" ? "..." : "."} ${escapeHTML(move.played)}</button>
          <div>${escapeHTML(STUDY_OUTCOMES[link.outcome])}</div>${link.observation ? `<p>${escapeHTML(link.observation)}</p>` : ""}</li>`);
      });
      for (const position of review.positionLinks || []) {
        const link = position.links.find((item) => item.noteId === note.id);
        if (!link) continue;
        history.push(`<li><button type="button" class="journal-history-button" data-review-id="${escapeHTML(review.id)}" data-replay-index="${position.index}" data-replay-fen="${escapeHTML(position.fen)}">
          ${escapeHTML(review.white)} vs ${escapeHTML(review.black)} · ${escapeHTML(position.label)}</button>
          ${link.observation ? `<p>${escapeHTML(link.observation)}</p>` : ""}</li>`);
      }
    }
  }
  const reviews = state.gameReviews || [];
  $("#journal-history").innerHTML = `${history.length ? `<ul>${history.join("")}</ul>` :
    `<p class="subtle">${note ? "No linked positions yet." : "Save or select a note to see linked positions."}</p>`}
    ${note ? `${reviews.length ? `<label>Choose a saved game<select id="journal-link-review">${reviews.map((review) =>
      `<option value="${escapeHTML(review.id)}">${escapeHTML(review.white)} vs ${escapeHTML(review.black)}</option>`).join("")}</select></label>
      <button type="button" class="button secondary" data-journal-link-game>Choose position</button>` :
      `<p class="hint">Analyse a game first, then choose a position to link.</p>
      <button type="button" class="button secondary" data-journal-link-game>Open Game Analysis</button>`}` : ""}`;
}
function renderStudyLinks() {
  const panel = $("#review-study-links"), links = reviewDraft[reviewPositionIndex].studyLinks || [];
  const notes = state.journalNotes || [], available = notes.filter((note) => !links.some((link) => link.noteId === note.id));
  panel.innerHTML = `${links.map((link) => {
    const note = notes.find((item) => item.id === link.noteId);
    return `<fieldset class="study-link"><legend>${escapeHTML(note.title)}</legend>
      <details><summary>Read study note</summary>
      ${note.source || note.chapter ? `<p>${escapeHTML([note.source, note.chapter].filter(Boolean).join(" · "))}</p>` : ""}
      <div class="study-note-text markdown-body" data-study-markdown="${escapeHTML(note.id)}"></div>
      ${note.cue ? `<p><strong>Look for:</strong> <span class="study-note-text">${escapeHTML(note.cue)}</span></p>` : ""}</details>
      <label>In this position<select data-study-field="outcome" data-note-id="${escapeHTML(link.noteId)}">
      ${Object.entries(STUDY_OUTCOMES).map(([value, label]) => `<option value="${value}" ${link.outcome === value ? "selected" : ""}>${label}</option>`).join("")}</select></label>
      <label>What did I notice?<textarea data-study-field="observation" data-note-id="${escapeHTML(link.noteId)}" rows="3" maxlength="5000">${escapeHTML(link.observation)}</textarea></label>
      <button type="button" class="button secondary" data-study-remove="${escapeHTML(link.noteId)}">Remove link</button></fieldset>`;
  }).join("")}
    ${available.length ? `<label>Journal note<select id="review-study-select">${available.map((note) =>
      `<option value="${escapeHTML(note.id)}">${escapeHTML(note.title)}</option>`).join("")}</select></label>
      <button type="button" class="button secondary" data-study-add>Add journal note</button>` :
      `<p class="subtle">${notes.length ? "All journal notes are linked." : "Add a note in Chess Journal first."}</p>`}
    <p class="hint">Save review notes to keep these links and observations.</p>`;
  for (const element of panel.querySelectorAll("[data-study-markdown]")) {
    const note = notes.find((item) => item.id === element.dataset.studyMarkdown);
    if (note) void renderMarkdown(element, note.notes);
  }
}
function reviewForGame(platform, game) {
  return (state.gameReviews || []).find((review) => review.color === game.color &&
    ((review.sourceGame?.platform === platform && review.sourceGame.id === game.id) ||
     review.pgn.trim() === game.pgn.trim()));
}
function renderRecentGames() {
  const platform = $("#recent-platform").value, cache = state.recentGames?.[platform];
  $("#recent-cache").textContent = cache ? `Showing games for ${cache.username}.` : "";
  $("#recent-game-rows").innerHTML = cache?.games.length
    ? cache.games.map((game, index) => {
     const review = reviewForGame(platform, game);
     return `<tr><td>${escapeHTML(game.date)}</td><td>${escapeHTML(game.opponent)}</td>
       <td>${escapeHTML(game.result)}</td><td>${escapeHTML(game.color)}</td><td>${escapeHTML(game.speed)}</td>
       <td><button type="button" class="button secondary" data-recent-game="${index}">${review ? "Open review" : "Analyse"}</button></td></tr>`;
    }).join("")
    : '<tr><td colspan="6" class="muted">No recent games loaded for this platform.</td></tr>';
}
function completedPgn(pgn) {
  return typeof pgn === "string" && pgn.length <= 30000 &&
    /^\s*\[Result\s+"(?:1-0|0-1|1\/2-1\/2)"\s*\]\s*$/m.test(pgn);
}
function recentGame(platform, raw, user) {
  if (platform === "chesscom") {
    if (raw.rules !== "chess") return null;
    const color = ["white", "black"].find((side) => raw[side]?.username?.toLowerCase() === user);
    if (!color || !raw.url || !Number.isFinite(raw.end_time)) throw new Error("Chess.com returned a game with missing player or date data.");
    const opponent = raw[color === "white" ? "black" : "white"];
    const result = raw[color].result === "win" ? "Win" : DRAW_RESULTS.has(raw[color].result) ? "Draw" :
     LOSS_RESULTS.has(raw[color].result) ? "Loss" : null;
    if (!result || !opponent?.username) throw new Error("Chess.com returned a game with missing opponent or result data.");
    if (!completedPgn(raw.pgn)) return null;
    const date = new Date(raw.end_time * 1000);
    if (!Number.isFinite(date.getTime())) throw new Error("Chess.com returned an invalid game date.");
    return {id: raw.url, pgn: raw.pgn, color, date: date.toISOString().slice(0, 10),
     opponent: opponent.username, result, speed: raw.time_class || raw.time_control || "Unknown"};
  }
  if (raw.variant !== "standard" || ["created", "started", "aborted", "noStart", "unknownFinish"].includes(raw.status)) return null;
  const color = ["white", "black"].find((side) => raw.players?.[side]?.user?.name?.toLowerCase() === user);
  if (!color || typeof raw.id !== "string" || !raw.id || !Number.isFinite(raw.lastMoveAt)) {
    throw new Error("Lichess returned a game with missing player or date data.");
  }
  if (!completedPgn(raw.pgn)) return null;
  const date = new Date(raw.lastMoveAt);
  if (!Number.isFinite(date.getTime())) throw new Error("Lichess returned an invalid game date.");
  const opponent = raw.players[color === "white" ? "black" : "white"];
  if (!opponent) throw new Error("Lichess returned a game with missing opponent data.");
  if (raw.winner && !["white", "black"].includes(raw.winner)) throw new Error("Lichess returned an invalid game result.");
  const result = raw.winner ? (raw.winner === color ? "Win" : "Loss") : "Draw";
  return {id: raw.id, pgn: raw.pgn, color, date: date.toISOString().slice(0, 10),
    opponent: opponent.user?.name || (opponent.aiLevel ? `Computer level ${opponent.aiLevel}` : "Anonymous"),
    result, speed: raw.speed || "Unknown"};
}
async function fetchRecentGames(platform, user, progress) {
  const games = [];
  let skipped = 0;
  if (platform === "chesscom") {
    const prefix = `https://api.chess.com/pub/player/${encodeURIComponent(user)}`;
    const archives = await chessRequest(`${prefix}/games/archives`);
    if (!Array.isArray(archives.archives)) throw new Error("Invalid Chess.com archive list.");
    const months = archives.archives.map((archive) => {
     if (typeof archive !== "string") throw new Error("Invalid Chess.com archive URL.");
     const match = archive.match(/\/(\d{4})\/(0[1-9]|1[0-2])$/);
     if (!match) throw new Error("Invalid Chess.com archive URL.");
     return `${match[1]}/${match[2]}`;
    }).sort().reverse();
    for (const month of months) {
     progress(`Loading Chess.com games from ${month}…`);
     const archive = await chessRequest(`${prefix}/games/${month}`);
     if (!Array.isArray(archive.games)) throw new Error(`Invalid Chess.com archive for ${month}.`);
     const ordered = [...archive.games].sort((a, b) => b.end_time - a.end_time);
     for (const raw of ordered) {
       const game = recentGame(platform, raw, user);
       if (game) games.push(game); else skipped++;
       if (games.length === RECENT_GAME_LIMIT) break;
     }
     if (games.length === RECENT_GAME_LIMIT) break;
    }
  } else {
    progress("Loading Lichess games…");
    const response = await fetch(`https://lichess.org/api/games/user/${encodeURIComponent(user)}?max=50&finished=true&ongoing=false&pgnInJson=true`, {
     headers: {Accept: "application/x-ndjson"},
    });
    if (!response.ok) throw new Error(`Lichess request failed (${response.status}).`);
    const text = await response.text();
    for (const line of text.split("\n")) {
     if (!line.trim()) continue;
     const game = recentGame(platform, JSON.parse(line), user);
     if (game) games.push(game); else skipped++;
     if (games.length === RECENT_GAME_LIMIT) break;
    }
  }
  return {games, skipped};
}
function stopGameReplay() {
  gameReplayController?.abort();
  gameReplayController = null;
  gameVariation?.controller?.abort();
  gameVariation?.analysisController?.abort();
  gameVariation = null;
}
const assessmentLabel = (rating) => ({
  best: "Best", good: "Good", inaccuracy: "Inaccuracy", mistake: "Mistake", blunder: "Blunder",
  allowed_mate: "Allowed mate", missed_mate: "Missed mate", alternative: "Alternative",
})[rating];
function replayScore(value) {
  if (/^[+-]?\d+$/.test(value)) {
    const pawns = Number(value) / 100;
    return `${pawns >= 0 ? "+" : ""}${pawns.toFixed(2)}`;
  }
  return value.replace("#", "M");
}
function replayAssessment(move) {
  return selectedReview().assessments?.find((item) =>
    item.ply === move.ply && item.fen === move.before && item.uci === move.uci);
}
function shortLine(line) {
  let moves = 0;
  return line.split(" ").filter((token) => /^\d+\.+$/.test(token) ? moves < 10 : ++moves <= 10).join(" ");
}
function applyReplayEngine() {
  $("#game-replay")?.classList.toggle("engine-off", !replayEngineEnabled);
  for (const button of $("#game-replay-moves")?.querySelectorAll("[data-engine-label]") || []) {
    button.setAttribute("aria-label", button.dataset[replayEngineEnabled ? "engineLabel" : "moveLabel"]);
  }
}
function replayOpeningStatus() {
  const opening = (state.openings || []).find((item) => item.id === selectedReview().openingLink?.openingId);
  if (!opening) return "";
  if (gameReplay.initialFen !== STARTING_FEN) return "Opening matching is unavailable for games with a custom starting position.";
  const label = (move) => `${move.moveNumber}${move.color === "black" ? "..." : "."} ${move.san}`;
  const lines = opening.lines.filter((line) => line.source !== "game" && line.moves.length);
  const comparisons = lines.map((line) => {
    let matched = 0;
    while (matched < line.moves.length && matched < gameReplay.moves.length &&
        line.moves[matched].uci === gameReplay.moves[matched].uci) matched++;
    return {line, matched};
  });
  const longest = Math.max(0, ...comparisons.map((item) => item.matched));
  const matching = comparisons.filter((item) => item.matched === longest && longest > 0);
  const matchText = matching.length ? matching.map(({line, matched}) => {
    const ending = matched === line.moves.length && matched < gameReplay.moves.length
      ? "line ends there" : matched < gameReplay.moves.length ? `game differs at ${label(gameReplay.moves[matched])}` : "game ends there";
    return `${escapeHTML(line.name)}: through ${escapeHTML(label(gameReplay.moves[matched - 1]))}, ${escapeHTML(ending)}`;
  }).join("<br>") : lines.length ? "No repertoire line matches the game's first move." : "This opening has no repertoire lines with moves yet.";
  const played = gameReplay.moves.slice(0, gameReplayIndex);
  const duplicate = gameReplayIndex > 0 && opening.lines.some((line) => line.moves.length === played.length &&
    played.every((move, index) => line.moves[index].uci === move.uci));
  return `<p><strong>${escapeHTML(opening.name)}</strong><br>${matching.length ? "Best match: " : ""}${matchText}</p>
    <label>Save game through
      <select id="game-line-cutoff" aria-label="Final move of game line">
        <option value="0">Select a final move</option>
        ${gameReplay.moves.map((move, index) => `<option value="${index + 1}"${gameReplayIndex === index + 1 ? " selected" : ""}>${escapeHTML(label(move))}</option>`).join("")}
      </select>
    </label>
    <button type="button" class="button secondary" data-save-game-line${!gameReplayIndex || duplicate ? " disabled" : ""}>Save game line</button>
    <p class="hint">${duplicate ? "This exact line is already saved." : "Saved separately under From games. You can also select a move in the game list."}</p>`;
}
async function loadReplayPosition(history = []) {
  const previous = gameVariation;
  previous?.controller?.abort();
  previous?.analysisController?.abort();
  const rootFen = gameReplayIndex ? gameReplay.moves[gameReplayIndex - 1].fen : gameReplay.initialFen;
  const current = {rootFen, history, selected: "", position: null, loading: true, controller: new AbortController(), analysisController: null};
  gameVariation = current;
  const board = $("#game-replay-board"), status = $("#game-replay-explore-status");
  board.innerHTML = explorerBoard({fen: history.at(-1)?.fen || history.at(-2)?.fen || rootFen, moves: []}, selectedReview().color, "", "", true);
  status.textContent = "Loading position…";
  $("#game-replay-live").hidden = !replayEngineEnabled;
  $("#game-replay-live").textContent = replayEngineEnabled ? "Loading position…" : "";
  $("#snapshot-replay").disabled = true;
  $("#game-replay-variation-controls").hidden = !history.length;
  $("#game-replay-journal").hidden = !!history.length;
  $("#game-replay-journal-variation").hidden = !history.length;
  const showVariation = () => {
    $("#game-replay-variation").textContent = history.length
      ? `Trying: ${moveText(rootFen, history.filter((item) => item.san))}` : "";
  };
  showVariation();
  try {
    const response = await request("/api/explore-position", {fen: rootFen, moves: history.map((item) => item.uci)}, current.controller.signal);
    const position = await response.json();
    if (gameVariation !== current || current.controller.signal.aborted) return;
    current.position = position;
    current.loading = false;
    $("#snapshot-replay").disabled = !!position.result;
    if (history.length) {
      if (!history.at(-1).san) history.at(-1).san = position.san;
      history.at(-1).fen = position.fen;
    }
    showVariation();
    board.innerHTML = explorerBoard(position, selectedReview().color, "", "");
    status.textContent = position.result ? `Game over: ${position.result}` : `${position.turn} to move. Select a piece to try a move.`;
    if (replayEngineEnabled) {
      if (position.result) $("#game-replay-live").textContent = "The game has ended; there is no position to analyse.";
      else void analyseReplayPosition();
    }
  } catch (error) {
    if (error.name !== "AbortError" && gameVariation === current) {
      current.loading = false;
      status.textContent = `Could not load position: ${error.message}`;
      $("#game-replay-live").hidden = true;
    }
  }
}
async function analyseReplayPosition() {
  const current = gameVariation;
  if (!replayEngineEnabled || !current?.position || current.position.result) return;
  current.analysisController?.abort();
  const controller = new AbortController();
  current.analysisController = controller;
  const output = $("#game-replay-live");
  output.hidden = false;
  output.textContent = "Stockfish is analysing…";
  let complete = false, top = null;
  try {
    await readEngineStream({fen: current.rootFen, moves: current.history.map((item) => item.uci),
      depth: state.analysisSettings?.explorerDepth ?? DEFAULT_EXPLORER_DEPTH}, controller.signal, (info) => {
      if (gameVariation !== current || !replayEngineEnabled || current.analysisController !== controller) return false;
      if (info.complete) { complete = true; return; }
      if (info.index === 1) {
        top = info;
        output.innerHTML = `<strong>Live engine</strong><p>${escapeHTML(evaluationLabel(info, selectedReview().color))} · depth ${escapeHTML(info.depth)}</p>
          <p><strong>Suggested line:</strong> ${escapeHTML(shortLine(info.line))}</p>`;
      }
    });
    if (!controller.signal.aborted && (!complete || !top)) throw new Error("Engine analysis ended without a top choice.");
  } catch (error) {
    if (error.name !== "AbortError" && gameVariation === current && replayEngineEnabled &&
        current.analysisController === controller && !controller.signal.aborted) {
      output.textContent = `Analysis failed: ${error.message}. Turn the engine off and on to retry.`;
    }
  }
}
function replayStudyIndexes() {
  if (!gameReplay) return [];
  return reviewDraft.map((study) => gameReplay.moves.findIndex((move) =>
    move.ply === study.ply && move.before === study.fen && move.san === study.played));
}
function renderReplayJournalLinks() {
  const review = selectedReview(), move = gameReplay.moves[gameReplayIndex - 1];
  const fen = move ? move.fen : gameReplay.initialFen;
  const position = (review.positionLinks || []).find((item) => item.index === gameReplayIndex);
  const panel = $("#replay-journal-links");
  panel.dataset.index = String(gameReplayIndex);
  if (position && position.fen !== fen) {
    panel.innerHTML = '<p class="error-text">A saved journal link does not match this game position.</p>';
    return;
  }
  const links = position?.links || [], notes = state.journalNotes || [];
  const available = notes.filter((note) => !links.some((link) => link.noteId === note.id));
  const pendingAlreadyLinked = pendingJournalLinkId && links.some((link) => link.noteId === pendingJournalLinkId);
  panel.innerHTML = `${links.map((link) => {
    const note = notes.find((item) => item.id === link.noteId);
    return `<div class="replay-journal-link"><strong>${escapeHTML(note.title)}</strong>
      ${link.observation ? `<p>${escapeHTML(link.observation)}</p>` : ""}
      <button type="button" class="button secondary" data-replay-link-remove="${escapeHTML(link.noteId)}">Remove link</button></div>`;
  }).join("")}
    ${pendingAlreadyLinked ? '<p class="hint">The selected journal note is already linked to this position. Choose another position or note.</p>' : ""}
    ${available.length ? `<label>Journal note<select id="replay-link-note">${pendingAlreadyLinked ? '<option value="" selected disabled>Choose a journal note</option>' : ""}${available.map((note) =>
      `<option value="${escapeHTML(note.id)}"${note.id === pendingJournalLinkId ? " selected" : ""}>${escapeHTML(note.title)}</option>`).join("")}</select></label>
      <label>Observation (optional)<textarea id="replay-link-observation" rows="2" maxlength="5000"></textarea></label>
      <button type="button" class="button secondary" data-replay-link-add${pendingAlreadyLinked ? " disabled" : ""}>Save link</button>` :
      `<p class="subtle">${notes.length ? "All journal notes are linked to this position." : "Create a journal note first."}</p>`}`;
}
function renderGameReplaySelection() {
  const review = selectedReview(), move = gameReplay.moves[gameReplayIndex - 1];
  $("#game-replay-current").textContent = move
    ? `After ${move.moveNumber}${move.color === "black" ? "..." : "."} ${move.san}${gameReplayIndex === gameReplay.moves.length ? ` · ${review.result}` : ""}`
    : "Starting position";
  const studyIndex = replayStudyIndexes().indexOf(gameReplayIndex - 1);
  $("#game-replay-selected-study").innerHTML = move && studyIndex >= 0
    ? `<button type="button" class="button secondary" data-open-study="${studyIndex}">Study this position</button>` : "";
  if ($("#replay-journal-links").dataset.index !== String(gameReplayIndex)) renderReplayJournalLinks();
  const assessment = move && replayAssessment(move);
  const assessmentPanel = $("#game-replay-assessment");
  assessmentPanel.hidden = !assessment && !(move && review.assessments);
  assessmentPanel.innerHTML = assessment
    ? `<div class="replay-assessment-heading"><strong>Move assessment</strong><span class="replay-assessment-rating rating-${escapeHTML(assessment.rating)}">${escapeHTML(assessmentLabel(assessment.rating))}</span></div>
      ${assessment.why ? `<p class="replay-assessment-why">${escapeHTML(assessment.why)}</p>` : '<p class="hint">Reanalyse all moves to add explanations.</p>'}
      <div class="replay-assessment-row"><span>Played</span><strong>${escapeHTML(assessment.played)}</strong><span>${escapeHTML(replayScore(assessment.playedEvaluation))}</span></div>
      ${["best", "good"].includes(assessment.rating) ? "" : `<div class="replay-assessment-row"><span>Engine suggests</span><strong>${escapeHTML(assessment.best)}</strong><span>${escapeHTML(replayScore(assessment.bestEvaluation))}</span></div>
      <details><summary>Engine continuation</summary><p>${escapeHTML(shortLine(assessment.line))}</p></details>`}
      <p class="hint">Scores are from the moving side's perspective.</p>`
    : move && review.assessments ? "Assessment unavailable for this move." : "";
  $("#game-replay-opening").innerHTML = replayOpeningStatus();
  $(".game-replay-opening").hidden = !$("#game-replay-opening").innerHTML;
  const moveList = $("#game-replay-moves");
  let selectedMove = null;
  for (const button of moveList.querySelectorAll("[data-game-index]")) {
    const active = Number(button.dataset.gameIndex) === gameReplayIndex;
    button.classList.toggle("active", active);
    if (active) { button.setAttribute("aria-current", "step"); selectedMove = button; }
    else button.removeAttribute("aria-current");
  }
  if (selectedMove) {
    const listTop = moveList.getBoundingClientRect().top + moveList.clientTop;
    const listBottom = listTop + moveList.clientHeight;
    const selected = selectedMove.getBoundingClientRect();
    if (selected.top < listTop) moveList.scrollTop += selected.top - listTop;
    else if (selected.bottom > listBottom) moveList.scrollTop += selected.bottom - listBottom;
  }
  $("#game-replay-first").disabled = gameReplayIndex === 0;
  $("#game-replay-previous").disabled = gameReplayIndex === 0;
  $("#game-replay-next").disabled = gameReplayIndex === gameReplay.moves.length;
  $("#game-replay-last").disabled = gameReplayIndex === gameReplay.moves.length;
  loadReplayPosition();
}
function renderGameReplayContent() {
  const review = selectedReview(), indexes = replayStudyIndexes();
  const flags = new Map(indexes.flatMap((index, study) => index < 0 ? [] : [[index, study]]));
  const rows = [];
  for (const [index, move] of gameReplay.moves.entries()) {
    let row = rows.at(-1);
    if (!row || row.number !== move.moveNumber) {
      row = {number: move.moveNumber, white: "", black: ""};
      rows.push(row);
    }
    const study = flags.get(index);
    const assessment = replayAssessment(move);
    const label = `${move.moveNumber}${move.color === "black" ? "..." : "."} ${move.san}`;
    row[move.color] = `<button type="button" class="game-move${study === undefined ? "" : " key-move"}" data-game-index="${index + 1}" data-move-label="${escapeHTML(label)}" data-engine-label="${escapeHTML(label)}${assessment ? `, ${assessmentLabel(assessment.rating)}` : ""}${study === undefined ? "" : `, study position ${study + 1}`}">${escapeHTML(move.san)}${assessment ? `<small class="move-rating rating-${assessment.rating}">${assessmentLabel(assessment.rating)}</small>` : ""}${study === undefined ? "" : `<span class="game-move-flag">${study + 1}</span>`}</button>`;
  }
  const highlights = reviewDraft.map((study, index) =>
    `<button type="button" class="study-position-button" data-open-study="${index}"><span>${index + 1}</span> ${escapeHTML(study.moveNumber)}${review.color === "black" ? "..." : "."} ${escapeHTML(study.played)}</button>`).join("");
  const top = review.color === "white" ? review.black : review.white;
  const bottom = review.color === "white" ? review.white : review.black;
  $("#game-replay-content").innerHTML = `<div class="game-replay-layout">
    <div class="game-replay-main"><p class="game-player">${escapeHTML(top)}</p>
      <div id="game-replay-board"></div><p class="game-player">${escapeHTML(bottom)} <span class="muted">(you)</span></p>
      <div class="game-replay-navigation">
        <button type="button" class="button secondary" id="game-replay-first" data-game-navigation="first" aria-label="First position">|◀</button>
        <button type="button" class="button secondary" id="game-replay-previous" data-game-navigation="previous" aria-label="Previous move">◀</button>
        <span id="game-replay-current" role="status"></span>
        <button type="button" class="button secondary" id="game-replay-next" data-game-navigation="next" aria-label="Next move">▶</button>
        <button type="button" class="button secondary" id="game-replay-last" data-game-navigation="last" aria-label="Final position">▶|</button>
      </div><div id="game-replay-selected-study"></div>
      <p id="game-replay-journal-variation" class="hint" hidden>Return to the game to link a position.</p>
      <p id="game-replay-variation"></p><div id="game-replay-variation-controls" class="explorer-controls" hidden>
        <button type="button" class="button secondary" data-replay-variation="back">Back in variation</button>
        <button type="button" class="button secondary" data-replay-variation="reset">Return to game</button></div>
      <p id="game-replay-explore-status" role="status"></p>
      <div id="game-replay-live" role="status" hidden></div></div>
    <div class="game-replay-panel"><div class="game-replay-panel-heading"><h4>Game moves</h4><div class="game-replay-analysis-actions">
      <span class="subtle">${escapeHTML(review.result)}</span>
      <button type="button" class="button secondary" data-assess-game>${review.assessments ? "Reanalyse" : "Analyse"} all moves</button>
      <details class="analysis-info"><summary aria-label="About game analysis">i</summary><p>Stockfish analyses every move for both players. Ratings are MollyChess estimates, not Chess.com classifications. Reanalysis updates move assessments and keeps your existing study positions, notes and links.</p></details>
      </div></div>
      ${review.assessments ? `<p class="hint">${escapeHTML(review.assessmentEngine || review.engine)}, depth ${escapeHTML(review.assessmentDepth ?? review.depth)}.</p>` : ""}
      <section class="game-replay-opening"><h4>Opening match</h4><div id="game-replay-opening"></div></section>
      <div class="game-replay-moves" id="game-replay-moves" role="region" aria-label="Game moves" tabindex="0">
        ${rows.map((row) => `<div class="game-move-row"><span>${row.number}.</span><div>${row.white}</div><div>${row.black}</div></div>`).join("")}
      </div>
      <div id="game-replay-assessment" role="status" hidden></div>
      <div class="game-review-highlights"><h4>Study positions</h4>
        ${highlights ? `<p class="hint">Up to three engine-estimated evaluation drops, ranked for review.</p><div class="study-position-list">${highlights}</div>` :
          `<p class="subtle">No significant evaluation drops found at depth ${escapeHTML(review.depth)}. This is an estimate, not proof of perfect play.</p>`}
        ${indexes.some((index) => index < 0) ? '<p class="error-text">Some study positions could not be matched to the game moves.</p>' : ""}
      </div></div></div>`;
  $("#replay-engine-toggle").checked = replayEngineEnabled;
  $("#replay-engine-toggle").parentElement.hidden = false;
  applyReplayEngine();
  renderGameReplaySelection();
}
function renderGameReplay(studyIndex = null, replayTarget = null) {
  stopGameReplay();
  closeExplorer();
  const review = selectedReview();
  $("#review-opening-anchor").append($("#review-opening"));
  $("#analysis-review").innerHTML = `<article id="game-replay">
    <div class="review-heading"><div class="review-title"><div><p class="eyebrow">YOUR GAME</p><h3>${escapeHTML(review.white)} vs ${escapeHTML(review.black)}</h3></div>
        <label class="replay-engine-switch" hidden><input type="checkbox" id="replay-engine-toggle" role="switch"><span>Engine</span></label></div>
      <div class="review-heading-actions">${copyPgnControl("replay")}<button type="button" class="button secondary" id="snapshot-replay" data-snapshot-puzzle disabled>Save as puzzle</button><div id="replay-opening-control"></div>
        <details id="game-replay-journal" hidden${pendingJournalLinkId ? " open" : ""}><summary class="button secondary">Link journal notes</summary>
          <div class="replay-journal-panel"><p class="hint">Links refer to the current position in the game.</p><div id="replay-journal-links"></div></div></details>
      </div></div>
    <div id="game-replay-content"><p class="subtle" role="status">Loading game…</p>
      ${reviewDraft.length ? '<button type="button" class="button secondary" data-open-study="0">Open study positions</button>' : ""}</div></article>`;
  $("#replay-opening-control").append($("#review-opening"));
  const showReplay = () => {
    if (studyIndex !== null) {
      const index = replayStudyIndexes()[studyIndex];
      if (index >= 0) gameReplayIndex = index + 1;
    }
    if (replayTarget) {
      const fen = replayTarget.index === 0 ? gameReplay.initialFen : gameReplay.moves[replayTarget.index - 1]?.fen;
      if (fen === replayTarget.fen) gameReplayIndex = replayTarget.index;
      else notify("Could not find the linked position in this game.", true);
    }
    renderGameReplayContent();
  };
  if (gameReplay) { showReplay(); return; }
  const controller = new AbortController();
  gameReplayController = controller;
  request("/api/game-replay", {pgn: review.pgn}, controller.signal).then((response) => response.json()).then((replay) => {
    if (controller.signal.aborted || gameReplayController !== controller || !$("#game-replay")) return;
    gameReplay = replay;
    showReplay();
  }).catch((error) => {
    if (error.name === "AbortError" || controller.signal.aborted || gameReplayController !== controller) return;
    $("#game-replay-content").innerHTML = `<p class="error-text" role="alert">Could not load game: ${escapeHTML(error.message)}</p>
      <button type="button" class="button secondary" data-retry-game>Retry</button>
      ${reviewDraft.length ? '<button type="button" class="button secondary" data-open-study="0">Open study positions</button>' : ""}`;
  });
}
function renderReviews(position = null, replayTarget = null) {
  stopGameReplay();
  replayEngineEnabled = false;
  gameReplay = null;
  gameReplayIndex = 0;
  closeExplorer();
  renderRecentGames();
  const reviews = state.gameReviews || [];
  $("#analysis-select").innerHTML = '<option value="" disabled>Select a saved review</option>' +
    reviews.map((review) => `<option value="${escapeHTML(review.id)}">${escapeHTML(review.white)} vs ${escapeHTML(review.black)} · ${escapeHTML(review.result)} · ${escapeHTML(review.color)}</option>`).join("");
  $("#analysis-select").value = selectedReviewId;
  const review = selectedReview();
  $("#analysis-empty").hidden = !!review;
  $("#analysis-focus").hidden = !review;
  $("#delete-review").disabled = analysing || !review;
  if (review) $("#analysis-import").open = false;
  if (!review) {
    reviewDraft = null;
    reviewOpeningDraft = null;
    $("#review-opening-anchor").append($("#review-opening"));
    $("#analysis-review").textContent = "No review selected.";
    return;
  }
  reviewDraft = clone(review.moves);
  reviewOpeningDraft = review.openingLink ? clone(review.openingLink) : null;
  $("#review-opening").open = false;
  renderReviewOpening();
  if (Number.isInteger(position) && review.moves.length) {
    reviewPositionIndex = Math.min(Math.max(0, position), review.moves.length - 1);
    renderReviewPosition();
  } else renderGameReplay(null, replayTarget);
}
function renderReviewOpening() {
  const openings = state.openings || [];
  $("#review-opening-select").innerHTML = '<option value="">Not linked</option>' +
    openings.map((item) => `<option value="${escapeHTML(item.id)}">${escapeHTML(item.name)} · ${escapeHTML(item.color)}</option>`).join("");
  $("#review-opening-select").value = reviewOpeningDraft?.openingId || "";
  const opening = openings.find((item) => item.id === reviewOpeningDraft?.openingId);
  $("#review-opening-line").innerHTML = '<option value="">No specific line</option>' +
    (opening?.lines || []).map((line) => `<option value="${escapeHTML(line.id)}">${escapeHTML(line.name)}</option>`).join("");
  $("#review-opening-line").value = reviewOpeningDraft?.lineId || "";
  $("#review-opening-line").disabled = !opening;
  $("#review-opening-hint").textContent = openings.length
    ? "Save the link to find this review from the opening card." : "Create an opening in Openings first.";
}
function focusAnalysisReview() {
  if ($("#game-analysis").hidden || !selectedReview()) return;
  $("#analysis-menu").open = false;
  $("#analysis-status").textContent = "";
  window.scrollTo({top: 0, behavior: "auto"});
  $("#analysis-focus-title").focus({preventScroll: true});
}
function fitAnalysisMenu() {
  const menu = $("#analysis-menu");
  if (!menu.open || $("#game-analysis").hidden) return;
  const available = window.innerHeight - menu.getBoundingClientRect().bottom - 24;
  menu.querySelector(".analysis-menu-panel").style.maxHeight =
    `${Math.min(window.innerHeight * 0.75, Math.max(100, available))}px`;
}
function renderReviewPosition() {
  stopGameReplay();
  const review = selectedReview(), index = reviewPositionIndex, move = reviewDraft[index];
  $("#review-opening-anchor").append($("#review-opening"));
  $("#analysis-review").innerHTML = `<article class="review-move" data-index="${index}">
    <div class="review-heading"><div><p class="eyebrow">POSITION ${index + 1} OF ${review.moves.length}</p>
    <h3>Move ${escapeHTML(move.moveNumber)}${review.color === "black" ? "..." : "."}</h3></div>
    <div class="position-navigation">${copyPgnControl("study")}<button type="button" class="button secondary" id="snapshot-study" data-snapshot-puzzle disabled>Save as puzzle</button><div id="study-opening-control"></div><button type="button" class="button secondary" data-return-game>Full game</button>
    <button type="button" class="button secondary" data-position="previous" ${index === 0 ? "disabled" : ""}>Previous position</button>
    <button type="button" class="button secondary" data-position="next" ${index === review.moves.length - 1 ? "disabled" : ""}>Next position</button></div></div>
    <section id="position-explorer" class="position-explorer">
    <div class="explorer-layout"><div><div class="explorer-position"></div><p class="explorer-turn"></p>
    <div class="explorer-controls"><button type="button" class="button secondary" data-explorer="back">Back</button>
    <button type="button" class="button secondary" data-explorer="next" disabled>Next move</button>
    <button type="button" class="button secondary" data-explorer="reset">Reset board</button></div>
    <p class="explorer-history"></p><p class="explorer-choice" role="status"></p>
    <div class="review-notes"><strong>Review notes</strong><p class="review-question-count">Question 1 of 3</p>
    <label data-question-index="0">Why did I play this move?<textarea data-index="${index}" data-field="whyPlayed" rows="4">${escapeHTML(move.whyPlayed)}</textarea></label>
    <label data-question-index="1" hidden>What can I learn from the engine's suggestions?<textarea data-index="${index}" data-field="whyBetter" rows="4">${escapeHTML(move.whyBetter)}</textarea></label>
    <label data-question-index="2" hidden>Takeaways: How can I prevent this in the future?<textarea data-index="${index}" data-field="takeaways" rows="4">${escapeHTML(move.takeaways ?? "")}</textarea></label>
    <div class="review-question-controls"><button type="button" class="button secondary" data-question="previous" disabled>Previous question</button>
    <button type="button" class="button secondary" data-question="next">Next question</button></div>
    <details class="review-study"><summary>Link journal notes</summary><div id="review-study-links"></div></details>
    <button id="save-review" class="button primary" type="button">Save review notes</button></div></div><div>
    <p>You played: <strong>${escapeHTML(move.played)}</strong> <span class="played-rank" hidden></span></p>
    <p class="played-change" hidden></p>
    <div class="game-continuation"><strong>Game continuation</strong><p class="game-continuation-line">${Number.isInteger(move.ply) ? "Loading…" : "Unavailable for this saved review."}</p></div>
    <button type="button" class="button secondary" data-explorer="game" ${Number.isInteger(move.ply) ? "" : "disabled"}>See what happened</button>
    <p class="hint">Play the game continuation, try your own moves, or explore Stockfish's suggestions. Use the left and right arrow keys to follow a selected line.</p>
    <button type="button" class="button primary" data-explorer="reveal">Reveal suggestions</button>
    <div class="explorer-activity"><span class="explorer-status" role="status"></span>
    <span class="explorer-depth" aria-live="off"></span><progress class="explorer-progress" aria-label="Stockfish analysis in progress" hidden></progress></div>
    <div class="explorer-suggestions" hidden><div class="played-result"><strong>Your move: ${escapeHTML(move.played)}</strong>
    <div class="played-evaluation"></div><div class="played-comparison"></div>
    <details><summary>Stockfish continuation for your move</summary><p class="played-line">Analysing…</p>
    <button type="button" class="button secondary" data-explorer="played-line" disabled>Follow this line</button></details></div>
    <div class="explorer-lines">${[1, 2, 3].map((n) => `<div class="explorer-line" data-line="${n}" hidden>
      <button type="button" data-explorer-line><span>${n === 1 ? "Stockfish's top choice" : "Another option"}</span><strong></strong><span class="line-evaluation"></span><span class="line-comparison"></span></button>
      <details><summary>Full line</summary><p class="line-notation"></p></details></div>`).join("")}</div>
    <p class="hint">Evaluations and differences are estimates from your perspective; a positive score favours you. M5 means mate in five moves, not a pawn score. Comparisons use matching search depths.</p>
    <div class="explorer-controls"><button type="button" class="button secondary" data-explorer="restart">Restart engine</button>
    <button type="button" class="button secondary" data-explorer="stop">Stop engine</button></div></div></div></div></section></article>`;
  $("#study-opening-control").append($("#review-opening"));
  renderStudyLinks();
  startExplorer(index);
}
function renderHome() {
  const set = selectedSet(), items = exercisesFor(cycleNo);
  const completed = items.filter((item) => item.score !== null).length;
  const reviews = (state.gameReviews || []).length;
  const notes = (state.journalNotes || []).length;
  $("#home-training-status").textContent = `${set.name} · Cycle ${cycleNo} · ${completed} / ${items.length} scored`;
  $("#home-analysis-status").textContent = `${reviews} saved ${reviews === 1 ? "review" : "reviews"}`;
  $("#home-journal-status").textContent = `${notes} saved ${notes === 1 ? "note" : "notes"}`;
  const custom = (state.customPuzzles || []).filter((item) => item.needsPractice).length;
  const due = openingReviewQueue().length;
  $("#home-custom-status").textContent = `${custom} need practice`;
  $("#home-openings-status").textContent = `${due} ${due === 1 ? "line" : "lines"} ready for review`;
  updateReviewButtons();
  const date = today(), day = new Date(`${date}T00:00:00Z`).getUTCDay();
  const week = addDays(date, -((day + 6) % 7)), end = addDays(week, 6);
  const plan = state.weeklyPlans?.[week] || {reviewsDone: 0, reviewsTarget: 0, studyDone: 0, studyTarget: 0};
  $("#weekly-plan-form").dataset.week = week;
  $("#weekly-plan-dates").textContent = `${week} to ${end}`;
  for (const [field, key] of [["reviews-done", "reviewsDone"], ["reviews-target", "reviewsTarget"], ["reviews-stretch", "reviewsStretch"],
    ["study-done", "studyDone"], ["study-target", "studyTarget"], ["study-stretch", "studyStretch"]]) $(`#weekly-${field}`).value = plan[key] ?? "";
  const scheduled = items.filter((item) => item.date && item.date >= week && item.date <= end);
  $("#weekly-training").textContent = `${set.name}, cycle ${cycleNo}: ${scheduled.filter((item) => item.score !== null).length} of ${scheduled.length} exercises dated this week scored. Dates can be planned or actual.`;
}
function resetOpeningLineForm() {
  $("#opening-line-name").value = "";
}
function openingLineGroups(lines) {
  const entered = lines.filter((line) => line.moves.length);
  let common = 0, split = false;
  while (entered.length > 1) {
    const moves = entered.flatMap((line) => line.moves[common] ? [line.moves[common].uci] : []);
    if (moves.length < 2) break;
    if (new Set(moves).size > 1) { split = true; break; }
    common++;
  }
  const groups = new Map();
  for (const line of lines) {
    const move = line.moves[common];
    const key = !line.moves.length ? "empty" : !split ? "all" : move?.uci || "ended";
    const title = key === "empty" ? "No moves yet" : key === "all" ? "Lines" : key === "ended"
      ? "Ends before this move" : `${Math.floor(common / 2) + 1}${common % 2 ? "..." : "."} ${move.san}`;
    if (!groups.has(key)) groups.set(key, {title, lines: []});
    groups.get(key).lines.push(line);
  }
  return [...groups.values()];
}
function openingLinePlayable(line, color) {
  return line.moves.length > (color === "white" ? 0 : 1);
}
function openingReviewQueue() {
  return (state.openings || []).flatMap((opening) => opening.lines
    .filter((line) => openingLinePlayable(line, opening.color) && (!line.review || line.review.due <= localToday()))
    .map((line) => ({openingId: opening.id, lineId: line.id})));
}
function updateReviewButtons() {
  for (const button of document.querySelectorAll("[data-start-review]")) {
    button.disabled = button.dataset.startReview === "custom"
      ? !(state.customPuzzles || []).some((item) => item.needsPractice) : !openingReviewQueue().length;
  }
}
function openOpeningReview(queue, index) {
  const entry = queue[index];
  const opening = state.openings.find((item) => item.id === entry.openingId);
  const line = opening.lines.find((item) => item.id === entry.lineId);
  openingId = opening.id;
  startOpeningBoard(line, "practice", opening.color, queue, index);
  renderOpenings();
  $("#opening-board").scrollIntoView({behavior: "smooth", block: "center"});
  $("#opening-board-close").focus({preventScroll: true});
}
function openingReviewLabel(line, color) {
  if (!openingLinePlayable(line, color)) return "";
  const review = line.review, due = !review || review.due <= localToday();
  return `${review?.needsPractice ? "Needs practice · " : ""}${due ? "Ready for review" : `Review ${review.due}`}`;
}
function renderOpeningLines(lines, color) {
  if (!lines.length) return '<p class="subtle">No repertoire lines yet.</p>';
  return `<div class="opening-groups">${openingLineGroups(lines).map((group) =>
    `<section class="opening-group"><h4>${escapeHTML(group.title)}</h4>${group.lines.map((line) =>
      `<div class="opening-line-row"><strong>${escapeHTML(line.name)}</strong><span class="opening-review-status">${escapeHTML(openingReviewLabel(line, color))}</span>
        <details class="opening-actions"><summary class="button secondary" aria-label="Options for ${escapeHTML(line.name)}">⋯</summary>
          <div class="opening-actions-panel">
            <button type="button" data-opening-action="study" data-line-id="${escapeHTML(line.id)}"${line.moves.length ? "" : " disabled"}>Study</button>
            <button type="button" data-opening-action="practice" data-line-id="${escapeHTML(line.id)}"${openingLinePlayable(line, color) ? "" : ' disabled title="Add a move for your colour to practise."'}>Practice</button>
            <button type="button" data-opening-action="edit" data-line-id="${escapeHTML(line.id)}">Edit</button>
            <button type="button" data-opening-action="delete" data-line-id="${escapeHTML(line.id)}">Delete</button>
          </div></details></div>`).join("")}</section>`).join("")}</div>`;
}
function renderOpenings() {
  updateReviewButtons();
  openingReviewDay = localToday();
  const openings = state.openings || [];
  const opening = openings.find((item) => item.id === openingId);
  const practising = openingBoard?.mode === "practice";
  if (!opening) openingId = "";
  const editing = !!opening && (!$("#opening-line-form").hidden || !$("#opening-board-section").hidden);
  $("#opening-heading").hidden = !!opening || practising;
  $("#opening-list").hidden = !!opening || practising;
  $("#opening-view").hidden = !opening || editing;
  $("#opening-detail-heading").hidden = practising;
  $("#opening-list").innerHTML = openings.map((item) => {
    const reviews = (state.gameReviews || []).filter((review) => review.openingLink?.openingId === item.id);
    const due = item.lines.filter((line) => openingLinePlayable(line, item.color) && (!line.review || line.review.due <= localToday())).length;
    const needsPractice = item.lines.filter((line) => openingLinePlayable(line, item.color) && line.review?.needsPractice).length;
    return `<article class="card opening-card" data-opening-id="${escapeHTML(item.id)}">
      <div class="card-heading"><button type="button" class="opening-card-open" data-opening-action="open-opening">
        <strong>${escapeHTML(item.name)}</strong><span>Play as ${escapeHTML(item.color)}</span>
        <span>${item.lines.length} ${item.lines.length === 1 ? "line" : "lines"} · ${reviews.length} linked ${reviews.length === 1 ? "game" : "games"}</span>
        ${due ? `<span>${due} ready for review</span>` : ""}${needsPractice ? `<span>${needsPractice} need practice</span>` : ""}</button>
        <details class="opening-actions"><summary class="button secondary" aria-label="Options for ${escapeHTML(item.name)}">⋯</summary>
          <div class="opening-actions-panel"><button type="button" data-opening-action="delete-opening">Delete opening</button></div></details></div>
    </article>`;
  }).join("") ||
    '<p class="subtle">No openings yet. Add one to start your repertoire.</p>';
  $("#opening-detail").hidden = !editing;
  if (!opening) {
    $("#opening-view").replaceChildren();
    delete $("#opening-view").dataset.openingId;
    return;
  }
  const reviews = (state.gameReviews || []).filter((review) => review.openingLink?.openingId === opening.id);
  const repertoire = opening.lines.filter((line) => line.source !== "game");
  const gameLines = opening.lines.filter((line) => line.source === "game");
  $("#opening-view").dataset.openingId = opening.id;
  $("#opening-view").innerHTML = `<div class="opening-view-heading">
    <div><button type="button" class="button secondary" data-opening-action="back-to-openings">← Openings</button>
      <h2 tabindex="-1">${escapeHTML(opening.name)}</h2><p class="subtle">Play as ${escapeHTML(opening.color)}</p></div>
    <div class="opening-view-actions">${reviews.length ? `<select class="opening-linked-reviews" aria-label="Linked games (${reviews.length})">
        <option value="">Linked games (${reviews.length})</option>
        ${reviews.map((review) => {
          const line = opening.lines.find((entry) => entry.id === review.openingLink.lineId);
          return `<option value="${escapeHTML(review.id)}">${escapeHTML(review.white)} vs ${escapeHTML(review.black)}${line ? ` · ${escapeHTML(line.name)}` : ""}</option>`;
        }).join("")}</select>` : ""}<button type="button" class="button primary" data-opening-action="add-line">Add line</button></div></div>
    <section class="card opening-lines"><h3>Repertoire</h3>${renderOpeningLines(repertoire, opening.color)}
      ${gameLines.length ? `<h3>From games</h3>${renderOpeningLines(gameLines, opening.color)}` : ""}</section>`;
  $("#opening-title").textContent = `${opening.name} · ${opening.color}`;
}
function renderOpeningBoard() {
  if (!openingBoard?.position) return;
  const current = openingBoard, index = current.index;
  $("#opening-board").innerHTML = explorerBoard(current.position, current.color, current.selected, "");
  $("#opening-board-title").textContent = `${current.line.name} · ${{study: "Study", practice: "Practice", edit: "Edit"}[current.mode]}`;
  $("#opening-board-progress").hidden = current.mode !== "practice";
  const countMoves = current.color === "white" ? Math.ceil : Math.floor;
  const completed = countMoves((current.mode === "practice" ? current.frontier : index) / 2), total = countMoves(current.line.moves.length / 2);
  $("#opening-board-count").textContent = `${completed}/${total}`;
  $("#opening-board-bar").max = Math.max(1, total);
  $("#opening-board-bar").value = completed;
  $("#opening-board-history").textContent = current.line.moves.slice(0, index).map((move, ply) =>
    `${ply % 2 === 0 ? `${Math.floor(ply / 2) + 1}. ` : ""}${move.san}`).join(" ") || "Starting position";
  const note = current.mode === "study" && index && !current.editingNote
    ? (openingNotes(current.line)[index - 1] || "") : "";
  $("#opening-board-note").hidden = current.mode !== "study" || current.editingNote || !note;
  if (current.renderedNote !== note) {
    current.renderedNote = note;
    void renderMarkdown($("#opening-board-note"), note);
  }
  $("#opening-board-back").disabled = current.loading || !!current.pendingReview || index === 0;
  $("#opening-board-next").disabled = current.loading || !!current.pendingReview ||
    index >= (current.mode === "practice" ? current.frontier : current.line.moves.length);
  $("#opening-board-reset").disabled = current.loading || !!current.pendingReview;
  $("#opening-review-next").disabled = current.loading || !!current.pendingReview ||
    !current.reviewQueue || current.reviewIndex >= current.reviewQueue.length - 1;
  $("#opening-board-reset").textContent = current.mode === "edit" ? "Start of line" : "Restart";
  $("#opening-board-editor").hidden = current.mode !== "edit";
  $("#opening-board-name").disabled = current.mode !== "edit" || current.loading;
  $("#opening-board-rename").disabled = current.mode !== "edit" || current.loading;
  const canEditNote = current.mode !== "practice" && index > 0;
  $("#opening-note-editor").hidden = !canEditNote || !current.editingNote;
  $("#opening-note-edit").hidden = !canEditNote || current.editingNote;
  $("#opening-note-edit").textContent = openingNotes(current.line)[index - 1] ? "Edit note" : "Add note";
  $("#opening-note-edit").disabled = current.loading;
  $("#opening-note-done").disabled = current.loading;
  $("#opening-move-note").disabled = current.mode === "practice" || !index || current.loading;
  $("#opening-board-remove").disabled = !index || current.loading;
}
async function loadOpeningBoard(index, navigating = false) {
  const current = openingBoard;
  if (!current || current.loading) return;
  current.loading = true;
  renderOpeningBoard();
  $("#opening-board-status").textContent = "Loading position…";
  try {
    const response = await request("/api/explore-position", {
      fen: STARTING_FEN, moves: current.line.moves.slice(0, index).map((move) => move.uci),
    });
    const position = await response.json();
    if (openingBoard !== current) return;
    if (index !== current.index) current.editingNote = current.mode === "edit";
    current.position = position; current.index = index; current.selected = "";
    if (current.mode === "practice" && !navigating) current.frontier = Math.max(current.frontier, index);
    if (current.mode !== "practice") {
      $("#opening-move-note").value = index ? (openingNotes(current.line)[index - 1] || "") : "";
      $("#opening-note-status").textContent = "";
      $("#opening-note-retry").hidden = true;
    }
    $("#opening-board-status").classList.remove("error-text");
    $("#opening-board-status").textContent = current.mode === "edit" ? (position.result ? `Game over: ${position.result}` : `${position.turn} to move. Moves save automatically.`) :
      index === current.line.moves.length ? "End of line." : current.mode === "practice"
        ? index < current.frontier ? "Reviewing played moves. Use Next move to return to practice." : "Your move."
        : `${position.turn} to move.`;
  } catch (error) {
    if (openingBoard === current) {
      $("#opening-board-status").textContent = `Unable to load position: ${error.message}`;
      $("#opening-board-status").classList.add("error-text");
    }
    return;
  } finally {
    current.loading = false;
    if (openingBoard === current) renderOpeningBoard();
  }
  if (!navigating && openingBoard === current && current.mode === "practice" &&
      current.index < current.line.moves.length &&
      (current.index % 2 === 0 ? "white" : "black") !== current.color) {
    current.loading = true;
    $("#opening-board-status").textContent = "Opponent is thinking…";
    renderOpeningBoard();
    await new Promise((resolve) => setTimeout(resolve, 1000));
    if (openingBoard !== current) return;
    current.loading = false;
    await loadOpeningBoard(current.index + 1);
  } else if (!navigating && openingBoard === current && current.mode === "practice" &&
      current.index === current.line.moves.length && current.played && !current.failed && !current.completed) {
    current.completed = true;
    await saveOpeningReview(current, false);
  }
}
async function saveOpeningReview(current, failed) {
  if (!current.pendingReview) {
    const interval = failed ? 0 : (current.line.review?.interval || 0) + 1;
    current.pendingReview = {interval, day: localToday(), needsPractice: failed};
  }
  current.loading = true; analysing = true;
  $("#opening-review-retry").hidden = true;
  $("#opening-board-status").classList.remove("error-text");
  $("#opening-board-status").textContent = "Saving review…";
  renderOpeningBoard();
  try {
    const next = clone(state);
    const line = next.openings.find((opening) => opening.id === openingId)?.lines.find((entry) => entry.id === current.line.id);
    if (!line) throw new Error("This opening line no longer exists.");
    const {interval, day, needsPractice} = current.pendingReview;
    const due = addDays(day, needsPractice ? 1 : interval);
    if (!Number.isSafeInteger(interval) || !/^\d{4}-\d{2}-\d{2}$/.test(due)) throw new Error("The next review date is out of range.");
    line.review = {interval, due, needsPractice};
    await persist(next);
    current.line = line; current.pendingReview = null;
    $("#opening-board-status").textContent = failed
      ? "Not in this saved line. Marked for practice tomorrow; try again."
      : `End of line. Next review: ${line.review.due}.`;
    renderOpenings();
  } catch (error) {
    $("#opening-board-status").textContent = `Could not save review: ${error.message}`;
    $("#opening-board-status").classList.add("error-text");
    $("#opening-review-retry").hidden = false;
  } finally {
    current.loading = false; analysing = false;
    if (openingBoard === current) renderOpeningBoard();
  }
}
function startOpeningBoard(line, mode, color, reviewQueue = null, reviewIndex = 0) {
  clearTimeout(openingNoteTimer);
  openingBoard = {line, mode, color, index: 0, selected: "", position: null, loading: false,
    failed: false, played: false, completed: false, pendingReview: null, frontier: 0, reviewQueue, reviewIndex,
    editingNote: mode === "edit"};
  $("#opening-review-next").hidden = !reviewQueue;
  $("#opening-review-next").disabled = true;
  $("#opening-detail").hidden = false;
  $("#opening-board-section").hidden = false;
  $("#opening-board-title").textContent = `${line.name} · ${{study: "Study", practice: "Practice", edit: "Edit"}[mode]}`;
  $("#opening-board-close").textContent = "Back to lines";
  $("#opening-board").replaceChildren();
  $("#opening-board-progress").hidden = mode !== "practice";
  $("#opening-board-count").textContent = "";
  $("#opening-board-bar").value = 0;
  $("#opening-board-history").textContent = "";
  void renderMarkdown($("#opening-board-note"), "");
  $("#opening-note-editor").hidden = true;
  $("#opening-note-edit").hidden = true;
  $("#opening-board-status").classList.remove("error-text");
  $("#opening-review-retry").hidden = true;
  $("#opening-board-name").value = line.name;
  $("#opening-move-note").value = "";
  $("#opening-note-status").textContent = "";
  $("#opening-note-retry").hidden = true;
  void loadOpeningBoard(mode === "edit" ? line.moves.length : 0);
}
async function saveOpeningNote() {
  const current = openingBoard;
  clearTimeout(openingNoteTimer);
  if (!current || !dirtyOpeningNote()) return true;
  if (current.loading || analysing) {
    $("#opening-note-status").textContent = "Wait for the current operation to finish, then retry saving the note.";
    $("#opening-note-retry").hidden = false;
    return false;
  }
  const value = $("#opening-move-note").value, index = current.index - 1;
  const notes = Array.from({length: current.line.moves.length}, (_, i) => openingNotes(current.line)[i] || "");
  notes[index] = value;
  if (notes.reduce((sum, note) => sum + note.length, 0) > 30000) {
    $("#opening-note-status").textContent = "Notes in a line cannot exceed 30,000 characters in total.";
    $("#opening-note-retry").hidden = false;
    return false;
  }
  current.loading = true; analysing = true;
  $("#opening-move-note").readOnly = true;
  $("#opening-note-status").textContent = "Saving note…";
  $("#opening-note-retry").hidden = true;
  try {
    const next = clone(state), line = next.openings.find((item) => item.id === openingId).lines.find((item) => item.id === current.line.id);
    line.moveNotes = notes;
    line.notes = notes.map((note) => note.replace(/[\r\n]+/g, " ")).join("\n");
    if (line.notes.length > 30000) throw new Error("Notes in a line cannot exceed 30,000 characters in total.");
    await persist(next);
    current.line = line;
    $("#opening-note-status").textContent = "Note saved.";
    return true;
  } catch (error) {
    $("#opening-note-status").textContent = `Could not save note: ${error.message}`;
    $("#opening-note-retry").hidden = false;
    return false;
  } finally {
    current.loading = false; analysing = false;
    $("#opening-move-note").readOnly = false;
    if (openingBoard === current) renderOpeningBoard();
  }
}
function customPuzzleCategories(item) {
  return item.categories ? item.categories.map((category) => category.trim()) : (item.category?.trim() ? [item.category.trim()] : []);
}
function customDraftValues() {
  return JSON.stringify([$("#custom-puzzle-name").value, customDraft.categories, $("#custom-puzzle-category").value, $("#custom-puzzle-lines").value]);
}
function dirtyCustomDraft() { return !!customDraft && customDraftValues() !== customDraft.initial; }
function renderCustomCategories() {
  $("#custom-category-selected").innerHTML = customDraft.categories.map((category, index) =>
    `<button type="button" class="button secondary" data-remove-custom-category="${index}" aria-label="Remove ${escapeHTML(category)}">${escapeHTML(category)} ×</button>`).join("");
}
function addCustomCategory() {
  const input = $("#custom-puzzle-category"), category = input.value.trim();
  if (!category) { $("#custom-dialog-status").textContent = "Enter a category to add."; return false; }
  if (customDraft.categories.some((existing) => existing.toLowerCase() === category.toLowerCase())) {
    $("#custom-dialog-status").textContent = "This category is already added."; return false;
  }
  customDraft.categories.push(category);
  input.value = "";
  $("#custom-dialog-status").textContent = "";
  renderCustomCategories();
  return true;
}
function closeCustomEditor() {
  if (analysing || (dirtyCustomDraft() && !window.confirm("Discard unsaved puzzle changes?"))) return;
  $("#custom-puzzle-dialog").close();
  customDraft = null;
}
function openCustomEditor(item) {
  customDraft = {...item, categories: [...customPuzzleCategories(item)]};
  $("#custom-dialog-title").textContent = item.id ? "Edit custom puzzle" : "Save custom puzzle";
  $("#custom-puzzle-source").textContent = `${item.source} · ${item.fen.split(" ")[1] === "b" ? "Black" : "White"} to move`;
  $("#custom-puzzle-name").value = item.name;
  $("#custom-puzzle-category").value = "";
  const categories = [...DEFAULT_MOTIFS];
  for (const puzzle of state.customPuzzles || []) {
    for (const category of customPuzzleCategories(puzzle)) {
      if (!categories.some((option) => option.toLowerCase() === category.toLowerCase())) categories.push(category);
    }
  }
  $("#custom-puzzle-categories").innerHTML = categories.map((category) => `<option value="${escapeHTML(category)}"></option>`).join("");
  renderCustomCategories();
  $("#custom-puzzle-lines").value = item.text || "";
  $("#custom-dialog-status").textContent = "";
  customDraft.initial = customDraftValues();
  $("#custom-puzzle-dialog").showModal();
  $("#custom-puzzle-name").focus();
}
function closeCustomPractice() {
  if (customPractice?.saving) return;
  customPractice?.controller?.abort();
  customPractice = null;
  if ($("#custom-practice").open) $("#custom-practice").close();
}
function orderedCustomPuzzles() {
  const items = state.customPuzzles || [];
  return [...items.filter((item) => item.needsPractice), ...items.filter((item) => !item.needsPractice)];
}
function renderCustomPuzzles() {
  updateReviewButtons();
  const items = orderedCustomPuzzles();
  $("#custom-puzzle-list").innerHTML = items.length ? items.map((item) =>
    `<div class="custom-puzzle-row"><div><strong>${escapeHTML(item.name)}</strong>${item.needsPractice ? ' <span class="error-text">Needs practice</span>' : ""}<p class="subtle">${escapeHTML(item.source)}</p></div>
      <div class="explorer-controls"><button type="button" class="button primary" data-custom-open="${escapeHTML(item.id)}">Practice</button>
      <button type="button" class="button secondary" data-custom-edit="${escapeHTML(item.id)}">Edit</button>
      <button type="button" class="button secondary" data-custom-delete="${escapeHTML(item.id)}">Delete</button></div></div>`).join("")
    : '<p class="subtle">Save a position from Game Analysis to create your first puzzle.</p>';
}
async function saveCustomPracticeStatus(current, needsPractice) {
  const item = (state.customPuzzles || []).find((entry) => entry.id === current.item.id);
  if (!item || !!item.needsPractice === needsPractice) return;
  current.saving = true; analysing = true;
  $("#custom-practice").inert = true;
  $("#custom-practice-save-status").textContent = "";
  try {
    const next = clone(state);
    next.customPuzzles.find((entry) => entry.id === item.id).needsPractice = needsPractice;
    await persist(next);
    renderCustomPuzzles();
  } catch (error) {
    $("#custom-practice-save-status").textContent = `Could not save practice status: ${error.message}. Try checking again.`;
  } finally {
    current.saving = false; analysing = false;
    $("#custom-practice").inert = false;
  }
}
function renderCustomPractice() {
  const current = customPractice;
  if (!current?.position) return;
  const position = current.position;
  $("#custom-practice-board").innerHTML = explorerBoard(position, current.color, current.selected, "");
  $("#custom-practice-turn").textContent = position.result ? `Game over: ${position.result}` : `${position.turn} to move`;
  $("#custom-practice-history").textContent = current.history.length > 1
    ? `Moves: ${moveText(numberedFen(current.item.fen, current.item.text), current.history.slice(1))}` : "";
  $('[data-custom-action="back"]').disabled = current.history.length < 2;
  $('[data-custom-action="reset"]').disabled = current.history.length < 2;
}
async function loadCustomPosition(history, move = null, autoplay = !!move) {
  const current = customPractice;
  current.controller?.abort();
  const controller = new AbortController();
  current.controller = controller; current.loading = true;
  $("#custom-practice-status").classList.remove("correct", "wrong");
  $("#custom-practice-status").textContent = "Loading position…";
  try {
    const moves = history.slice(1).map((item) => item.uci);
    if (move) moves.push(move);
    const response = await request("/api/explore-position", {fen: current.item.fen, moves}, controller.signal);
    const position = await response.json();
    if (customPractice !== current || controller.signal.aborted) return;
    current.position = position; current.selected = "";
    current.history = move ? [...history, {uci: move, san: position.san, fen: position.fen}] : history;
    renderCustomPractice();
    $("#custom-practice-status").textContent = "";
    if (autoplay && !position.result && position.turn.toLowerCase() !== current.playerColor) {
      const played = current.history.slice(1).map((entry) => entry.uci);
      const line = current.item.lines.find((entry) => played.every((uci, index) => entry[index]?.uci === uci));
      const reply = line?.[played.length]?.uci;
      if (reply) {
        $("#custom-practice-status").textContent = "Opponent is thinking…";
        await new Promise((resolve) => setTimeout(resolve, 1000));
        if (customPractice !== current || controller.signal.aborted) return;
        current.loading = false;
        await loadCustomPosition(current.history, reply, false);
      }
    }
  } catch (error) {
    if (error.name !== "AbortError" && customPractice === current && current.controller === controller && !controller.signal.aborted) {
      $("#custom-practice-status").textContent = `Unable to load position: ${error.message}`;
    }
  } finally {
    if (customPractice === current && current.controller === controller) current.loading = false;
  }
}
function openCustomPractice(item, queue = orderedCustomPuzzles().map((puzzle) => puzzle.id)) {
  closeCustomPractice();
  customPractice = {item, color: item.fen.split(" ")[1] === "b" ? "black" : "white",
    playerColor: item.fen.split(" ")[1] === "b" ? "black" : "white",
    queue, failed: false, solved: false, saving: false,
    history: [{fen: item.fen}], position: null, selected: "", controller: null, loading: false};
  $("#custom-practice-title").textContent = item.name;
  $("#custom-practice-next").disabled = queue.indexOf(item.id) >= queue.length - 1;
  $("#custom-practice-board").replaceChildren();
  $("#custom-practice-turn").textContent = "";
  $("#custom-practice-history").textContent = "";
  $("#custom-practice-save-status").textContent = "";
  $("#custom-practice-solution").hidden = true;
  $("#custom-practice-solution").textContent = item.text;
  $("#custom-practice").showModal();
  void loadCustomPosition(customPractice.history);
}
function setTacticsSection(section) {
  if (analysing || section === tacticsSection) return;
  if (tacticsSection === "woodpecker" && (!canLeaveGroup() || !canLeaveCycle())) return;
  if (tacticsSection === "woodpecker") renderTraining();
  else closeCustomPractice();
  tacticsSection = section;
  $("#woodpecker-content").hidden = section !== "woodpecker";
  $("#custom-puzzles").hidden = section !== "custom";
  $(".woodpecker-subnav").hidden = section !== "woodpecker" || $("#tracker-workspace").hidden;
  for (const name of ["woodpecker", "custom"]) {
    const button = $(`#tactics-${name}`);
    button.classList.toggle("active", name === section);
    button.setAttribute("aria-selected", name === section ? "true" : "false");
  }
  if (section === "custom") renderCustomPuzzles();
}
function openWorkspace(id, position = null, replayTarget = null) {
  if (analysing || $(`#${id}-workspace-button`).getAttribute("aria-current") === "page") return false;
  if (!$("#home-workspace").hidden && dirtyWeeklyPlan() &&
      !window.confirm("Discard unsaved weekly plan changes?")) return false;
  if (!$("#tracker-workspace").hidden) {
    if (!canLeaveGroup() || !canLeaveCycle()) return false;
    renderTraining();
    closeCustomPractice();
  }
  if (!$("#game-analysis").hidden) {
    if (!canLeaveReview()) return false;
    $("#analysis-menu").open = false;
    stopGameReplay();
    closeExplorer();
    reviewDraft = null;
    pendingJournalLinkId = "";
  }
  if (!$("#journal-workspace").hidden) {
    if (!canLeaveJournal()) return false;
    renderJournal();
  }
  if (!$("#openings-workspace").hidden) {
    if (!canLeaveOpening()) return false;
    openingId = "";
    openingBoard = null;
    $("#opening-board-section").hidden = true;
    $("#opening-line-form").hidden = true;
    $("#opening-create-menu").open = false;
    $("#opening-name").value = "";
    resetOpeningLineForm();
  }
  if (id === "home") renderHome();
  if (id === "analysis") renderReviews(position, replayTarget);
  if (id === "journal") { selectedJournalId = ""; journalView = "list"; renderJournal(); }
  if (id === "openings") renderOpenings();
  if (id === "settings") {
    $("#explorer-depth-setting").value = state.analysisSettings?.explorerDepth ?? DEFAULT_EXPLORER_DEPTH;
    selectInterfaceTheme(state.interfaceTheme ?? "light");
  }
  $("#home-workspace").hidden = id !== "home";
  $("#tracker-workspace").hidden = id !== "tracker";
  $("#tactics-nav").hidden = id !== "tracker";
  $(".woodpecker-subnav").hidden = id !== "tracker" || tacticsSection !== "woodpecker";
  $("#game-analysis").hidden = id !== "analysis";
  $("#journal-workspace").hidden = id !== "journal";
  $("#openings-workspace").hidden = id !== "openings";
  $("#settings-workspace").hidden = id !== "settings";
  if (id === "analysis") focusAnalysisReview();
  if (id === "tracker" && tacticsSection === "custom") renderCustomPuzzles();
  if (id === "journal") resizeJournalFields();
  for (const name of ["home", "tracker", "analysis", "journal", "openings", "settings"]) {
    const button = $(`#${name}-workspace-button`);
    button.classList.toggle("active", name === id);
    if (name === id) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  sessionStorage.setItem("workspace", id);
  return true;
}
function selectedSet(data = state) { return data.sets.find((set) => set.id === data.activeSetId); }
function chosenCycle() { return selectedSet().cycles.find((c) => c.cycle === cycleNo); }
function exercisesFor(cycle) {
  return selectedSet().exercises.filter((e) => e.cycle === cycle).sort((a, b) => a.position - b.position);
}
function motifsFor(set, position) {
  if (set.motifs && Object.hasOwn(set.motifs, position)) return set.motifs[position];
  if (!legacyMotifCache.has(set)) {
    const earliest = new Map();
    for (const item of set.exercises) {
      if (typeof item.note !== "string" || !item.note.trim()) continue;
      const previous = earliest.get(item.position);
      if (!previous || item.cycle < previous.cycle) earliest.set(item.position, item);
    }
    legacyMotifCache.set(set, earliest);
  }
  const legacy = legacyMotifCache.get(set).get(position);
  return legacy ? mergeMotifs([legacy.note.trim()]) : [];
}
function motifOptions(set, selected) {
  const options = [...DEFAULT_MOTIFS];
  for (const motif of [...Object.values(set.motifs || {}).flat(), ...selected]) {
    if (!options.some((option) => option.toLowerCase() === motif.toLowerCase())) options.push(motif);
  }
  return options;
}
function selectedMotifs(row) {
  return [...row.querySelectorAll(".motif-options input:checked")].map((input) => input.value);
}
function sameMotifs(a, b) {
  return a.length === b.length && a.every((value) => b.some((other) => other.toLowerCase() === value.toLowerCase()));
}
function positionMotifMenu(menu) {
  const trigger = menu.closest(".motif-picker").querySelector(".motif-trigger");
  const rect = trigger.getBoundingClientRect(), margin = 12, gap = 6;
  const width = Math.min(300, window.innerWidth - margin * 2);
  const above = rect.top - margin, below = window.innerHeight - rect.bottom - margin;
  const openAbove = above > below;
  menu.style.width = `${width}px`;
  menu.style.left = `${Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin))}px`;
  menu.style.maxHeight = `${Math.max(0, (openAbove ? above : below) - gap)}px`;
  menu.style.top = openAbove ? "auto" : `${rect.bottom + gap}px`;
  menu.style.bottom = openAbove ? `${window.innerHeight - rect.top + gap}px` : "auto";
}
function renderMotifAnalysis() {
  const set = selectedSet(), rows = new Map();
  for (const item of set.exercises) {
    if (item.score === null) continue;
    for (const motif of motifsFor(set, item.position)) {
      const key = `${item.cycle}\0${motif.toLowerCase()}`;
      if (!rows.has(key)) rows.set(key, {motif, cycle: item.cycle, attempts: 0, solved: 0});
      const row = rows.get(key);
      row.attempts++;
      if (isSolved(item)) row.solved++;
    }
  }
  const search = $("#motif-search").value.trim().toLowerCase(), cycle = $("#motif-cycle").value;
  const sort = $("#motif-sort").value;
  const visible = [...rows.values()].filter((row) =>
    row.motif.toLowerCase().includes(search) && (cycle === "all" || row.cycle === Number(cycle)));
  visible.sort((a, b) => {
    if (sort === "attempts" && a.attempts !== b.attempts) return b.attempts - a.attempts;
    if (sort === "score-low" || sort === "score-high") {
      const difference = a.solved / a.attempts - b.solved / b.attempts;
      if (difference) return sort === "score-low" ? difference : -difference;
    }
    return a.motif.localeCompare(b.motif) || a.cycle - b.cycle;
  });
  $("#motif-analysis-rows").innerHTML = visible.map((row) => {
    const percentage = 100 * row.solved / row.attempts;
    const rate = `<div class="motif-score"><progress max="100" value="${percentage}" aria-label="${escapeHTML(row.motif)} cycle ${row.cycle} solved rate"></progress><span>${percentage.toFixed(1)}%</span></div>`;
    return `<tr><td>${escapeHTML(row.motif)}</td><td>${row.cycle}</td><td>${row.attempts}</td><td>${row.solved}</td><td>${rate}</td></tr>`;
  }).join("") || `<tr><td colspan="5" class="muted">${rows.size ? "No motifs match these filters." : "No scored exercises with motifs yet."}</td></tr>`;
}
function elapsedDays(c) {
  if (!c.start || !c.finish) return null;
  const days = Math.round((dateNumber(c.finish) - dateNumber(c.start)) / DAY) + 1;
  return days >= 1 ? days : null;
}
function targetFor(cycle) {
  if (cycle.targetDays != null) return cycle.targetDays;
  const previous = selectedSet().cycles.find((c) => c.cycle === cycle.cycle - 1);
  const previousDays = previous && elapsedDays(previous);
  return previousDays ? Math.ceil(previousDays / 2) : null;
}
function plannedFinish(cycle) {
  const target = targetFor(cycle);
  return cycle.start && target ? addDays(cycle.start, target - 1) : "";
}
function renderPlannedFinish() {
  const start = $("#cycle-start"), target = $("#cycle-target");
  const cycle = {...chosenCycle(), start: start.value, targetDays: target.value === "" ? null : Number(target.value)};
  $("#planned-finish").textContent = start.validity.valid && target.validity.valid ? displayDate(plannedFinish(cycle)) : "—";
}
function stat(label, value, detail, compact = false) {
  return `<div class="stat"${compact ? ` title="${escapeHTML(detail)}"` : ""}><span>${escapeHTML(label)}</span><strong>${escapeHTML(value)}</strong><small>${escapeHTML(detail)}</small></div>`;
}
// Older results were scored in points; only full marks count as solved, and the stored points are kept.
function isSolved(item) {
  return item.score > 0 && (item.maximum === null || item.score >= item.maximum);
}
function resultValue(item) {
  return item.score === null ? "" : isSolved(item) ? "1" : "0";
}
function setResult(item, value) {
  if (value === resultValue(item)) return;
  item.score = value === "" ? null : Number(value);
  item.maximum = value === "" ? null : 1;
}
function trainingStats(items) {
  const scored = items.filter((e) => e.score !== null);
  const timed = items.filter((e) => e.seconds !== null);
  const solved = scored.filter(isSolved).length;
  return {scored, timed, solved, seconds: timed.reduce((s, e) => s + e.seconds, 0)};
}
function renderTraining({keepPuzzle = false} = {}) {
  if (!keepPuzzle) closePuzzle();
  $("#set-select").innerHTML = state.sets.map((set) => {
    const start = set.cycles.find((c) => c.cycle === 1)?.start || "not scheduled";
    const scored = set.exercises.filter((e) => e.score !== null).length;
    return `<option value="${escapeHTML(set.id)}">${escapeHTML(set.name)} · Cycle 1: ${escapeHTML(start)} · ${scored} scored</option>`;
  }).join("");
  $("#set-select").value = state.activeSetId;
  $("#delete-set").disabled = state.sets.length === 1;
  const cycle = chosenCycle();
  const items = exercisesFor(cycleNo);
  const stats = trainingStats(items);
  const percentage = stats.scored.length ? `${(100 * stats.solved / stats.scored.length).toFixed(1)}%` : "—";
  $("#cycle-stats").innerHTML =
    stat("Completed", `${stats.scored.length} / ${items.length}`, `Cycle ${cycleNo}: scored exercises`, true) +
    stat("Time", `${(stats.seconds / 60).toFixed(1)} min`, `${stats.timed.length} timed exercises`, true) +
    stat("Solved", percentage, `${stats.solved} / ${stats.scored.length} solved`, true) +
    stat("Finish", displayDate(plannedFinish(cycle)), cycle.finish ? `Finished ${cycle.finish}` : "not yet completed", true);
  $("#cycle-status").textContent = cycle.finish ? "Completed" : cycle.start ? "In progress / planned" : "Not scheduled";
  $("#cycle-start").value = cycle.start;
  $("#cycle-target").value = cycle.targetDays ?? "";
  $("#cycle-target").placeholder = targetFor(cycle) ? `Suggested: ${targetFor(cycle)}` : "Set a target";
  $("#cycle-finish").value = cycle.finish;
  renderPlannedFinish();
  renderExercises(items);
  renderMotifAnalysis();
}
function resultOptions(selected) {
  return [["", "–"], ["1", "Solved"], ["0", "Not solved"]].map(([value, label]) =>
    `<option value="${value}"${value === selected ? " selected" : ""}>${label}</option>`).join("");
}
function renderExercises(items) {
  const groups = Math.ceil(items.length / GROUP_SIZE);
  groupNo = Math.max(0, Math.min(groupNo, groups - 1));
  const subset = items.slice(groupNo * GROUP_SIZE, groupNo * GROUP_SIZE + GROUP_SIZE);
  $("#group-label").textContent = groups ? `Group ${groupNo + 1} of ${groups}` : "No exercises";
  $("#group-select").innerHTML = Array.from({length: groups}, (_, index) => {
    const first = items[index * GROUP_SIZE].position;
    const last = items[Math.min((index + 1) * GROUP_SIZE, items.length) - 1].position;
    return `<option value="${index}">Group ${index + 1} of ${groups} · #${first}–${last}</option>`;
  }).join("");
  $("#group-select").value = String(groupNo);
  $("#group-select").disabled = !groups;
  $("#prev-group").disabled = groupNo === 0;
  $("#next-group").disabled = groupNo >= groups - 1;
  $("#exercise-rows").innerHTML = subset.map((e) => {
    const selected = motifsFor(selectedSet(), e.position);
    const options = motifOptions(selectedSet(), selected);
    const hasPosition = !!selectedSet().puzzles?.[e.position];
    const action = hasPosition ? "Open" : "Add";
    return `<tr data-position="${e.position}">
    <td class="exercise-number">#${e.position}</td>
    <td><div class="position-actions"><button type="button" class="button secondary open-puzzle" aria-label="${action} puzzle ${e.position}">${action}</button><button type="button" class="button secondary edit-puzzle" aria-label="Edit position for exercise ${e.position}"${hasPosition ? "" : " hidden"}>Edit</button></div></td>
    <td><input data-field="date" type="date" aria-label="Exercise ${e.position} date" value="${escapeHTML(e.date)}"></td>
    <td><input data-field="seconds" type="number" min="0" step="1" aria-label="Exercise ${e.position} solve seconds" value="${escapeHTML(e.seconds ?? "")}"></td>
    <td><select data-field="result" aria-label="Exercise ${e.position} result">${resultOptions(resultValue(e))}</select></td>
    <td><div class="motif-picker"><button type="button" class="button secondary motif-trigger" popovertarget="motif-menu-${e.position}" aria-label="Select motifs for exercise ${e.position}" aria-expanded="false">Select motifs ▾</button><div class="motif-menu" id="motif-menu-${e.position}" popover="auto" role="group" aria-label="Motifs for exercise ${e.position}"><div class="motif-options">${options.map((motif) => `<label><input type="checkbox" value="${escapeHTML(motif)}"${selected.some((value) => value.toLowerCase() === motif.toLowerCase()) ? " checked" : ""}>${escapeHTML(motif)}</label>`).join("")}</div><label>Custom motif<input class="custom-motif" maxlength="100" aria-label="Custom motif for exercise ${e.position}"></label><button class="button secondary add-motif" type="button">Add motif</button><p class="motif-save-status" role="status"></p><button class="button secondary retry-motifs" type="button" hidden>Retry saving motifs</button></div></div></td><td><button class="button secondary timer-button" type="button" aria-label="Start timer for exercise ${e.position}">Start</button><span class="timer-remaining" role="timer" aria-label="Exercise ${e.position} time remaining"></span></td></tr>`;
  }).join("");
  for (const menu of $("#exercise-rows").querySelectorAll(".motif-menu")) {
    menu.addEventListener("beforetoggle", (event) => {
      menu.closest(".motif-picker").querySelector(".motif-trigger").setAttribute("aria-expanded", String(event.newState === "open"));
      if (event.newState === "open") positionMotifMenu(menu);
    });
  }
}
function updatePuzzleTimer() {
  const elapsed = Math.max(0, performance.now() - timer.started);
  const total = timer.startValue + elapsed / 1000;
  timer.input.value = Math.min(timer.limit, Math.round(total));
  const remaining = Math.max(0, Math.ceil(timer.limit - total));
  timer.display.textContent = `${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")} left`;
  if (puzzle && puzzle.number === Number(timer.button.closest("tr").dataset.position)) {
    $("#puzzle-remaining").textContent = timer.display.textContent;
  }
  if (total >= timer.limit) stopPuzzleTimer(true);
}
function schedulePuzzleAlarm(activeTimer) {
  try {
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio) throw new Error("Audio is not supported by this browser.");
    if (!audioContext || audioContext.state === "closed") audioContext = new Audio();
    const ready = audioContext.state === "running" ? Promise.resolve() : audioContext.resume();
    ready.then(() => {
      if (timer !== activeTimer) return;
      if (audioContext.state !== "running") throw new Error("Audio could not be started.");
      const delay = Math.max(0, activeTimer.limit - activeTimer.startValue -
        (performance.now() - activeTimer.started) / 1000);
      const oscillator = audioContext.createOscillator(), gain = audioContext.createGain();
      const start = audioContext.currentTime + delay;
      oscillator.type = "sine";
      oscillator.frequency.value = 880;
      oscillator.connect(gain); gain.connect(audioContext.destination);
      for (let i = 0; i < 3; i++) {
        const time = start + i * 0.35;
        gain.gain.setValueAtTime(0.0001, time);
        gain.gain.exponentialRampToValueAtTime(0.25, time + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, time + 0.3);
      }
      oscillator.onended = () => { oscillator.disconnect(); gain.disconnect(); };
      oscillator.start(start); oscillator.stop(start + 1);
      activeTimer.alarm = oscillator;
    }).catch((error) => {
      console.error("Could not schedule puzzle alarm:", error);
      if (timer === activeTimer) notify("Sound alert unavailable. The visual timer is still running; check browser audio settings.", true);
    });
  } catch (error) {
    console.error("Could not start puzzle alarm:", error);
    notify("Sound alert unavailable. The visual timer is still running; check browser audio settings.", true);
  }
}
function stopPuzzleTimer(expired = false) {
  const {button, input, display, interval, alarm} = timer;
  clearInterval(interval);
  if (!expired && alarm) alarm.stop();
  timer = null;
  input.readOnly = false;
  $("#puzzle-limit").disabled = false;
  button.textContent = "Start";
  button.setAttribute("aria-label", `Start timer for exercise ${button.closest("tr").dataset.position}`);
  if (expired) {
    display.textContent = "0:00 - Time up";
    notify(`Time is up for exercise ${button.closest("tr").dataset.position}. Check the solution, choose your result, and save exercises.`);
  } else {
    display.textContent = "";
    $("#puzzle-notice").hidden = true;
  }
  if (puzzle && puzzle.number === Number(button.closest("tr").dataset.position)) {
    $("#puzzle-timer").textContent = "Start";
    $("#puzzle-remaining").textContent = display.textContent;
  }
}
function dirtyPuzzleInput() { return !!puzzle && !!$("#puzzle-text").value.trim(); }
function dirtySolutionInput() {
  return !!puzzle && $("#puzzle-lines").value !== puzzle.solutionDraft;
}
function dirtyPuzzleScore() {
  return !!puzzle && $("#puzzle-result").value !== puzzle.scoreDraft;
}
function dirtyExerciseRow(row) {
    const item = selectedSet().exercises.find((e) => e.cycle === cycleNo && e.position === Number(row.dataset.position));
    return !!row.querySelector(".custom-motif").value.trim() ||
      !sameMotifs(selectedMotifs(row), motifsFor(selectedSet(), item.position)) ||
      [...row.querySelectorAll("[data-field]")].some((input) => {
      const field = input.dataset.field;
      return input.value !== (field === "result" ? resultValue(item) : String(item[field] ?? ""));
    });
}
function dirtyExerciseRows() {
  return [...$("#exercise-rows").querySelectorAll("tr")].some(dirtyExerciseRow);
}
function canLeaveGroup() {
  if (timer) { notify("Stop the exercise timer before leaving this group.", true); return false; }
  if (dirtyPuzzleInput() && !window.confirm("Discard the unsaved puzzle import?")) return false;
  if ((dirtySolutionInput() || dirtyPuzzleScore()) && !window.confirm("Discard unsaved puzzle changes?")) return false;
  return !dirtyExerciseRows() || window.confirm("Discard unsaved exercise edits? Save exercises first to keep them.");
}
function closePuzzle() {
  puzzle?.controller?.abort();
  puzzle?.analysisController?.abort();
  puzzle = null;
  if ($("#puzzle-dialog").open) {
    $("#puzzle-dialog").close();
    $("#puzzle-panel-anchor").after($("#puzzle-panel"));
  }
  $("#puzzle-panel").hidden = true;
  $("#puzzle-text").value = "";
  $("#puzzle-notice").hidden = true;
}
// Set-up positions often carry a placeholder move number of 1, so prefer the one written in the solution.
function numberedFen(fen, solutionText) {
  const number = solutionText?.match(/^\s*([1-9]\d{0,2})\s*\./)?.[1];
  return number ? [...fen.split(" ").slice(0, 5), number].join(" ") : fen;
}
function moveText(fen, moves) {
  const [, turn, , , , fullmove] = fen.split(" ");
  const startingPly = (Number(fullmove || 1) - 1) * 2 + (turn === "b" ? 1 : 0);
  return moves.map((move, index) => {
    const ply = startingPly + index, number = Math.floor(ply / 2) + 1;
    return `${ply % 2 === 0 ? `${number}. ` : index === 0 ? `${number}... ` : ""}${move.san}`;
  }).join(" ");
}
function copyPgnControl(board) {
  return `<span class="pgn-copy-control"><button type="button" class="button pgn-copy-button" data-copy-pgn="${board}">Copy PGN</button><span class="pgn-copy-status" role="status"></span></span>`;
}
function displayedPgnPosition(board) {
  if (board === "puzzle" && puzzle?.position && !puzzle.loading) {
    return {fen: numberedFen(puzzle.history[0].fen, selectedSet().solutions?.[puzzle.number]?.text),
      moves: puzzle.history.slice(1).map((move) => move.uci)};
  }
  if (board === "custom" && customPractice?.position && !customPractice.loading) {
    return {fen: numberedFen(customPractice.item.fen, customPractice.item.text),
      moves: customPractice.history.slice(1).map((move) => move.uci)};
  }
  if (board === "opening" && openingBoard?.position && !openingBoard.loading) {
    return {fen: STARTING_FEN, moves: openingBoard.line.moves.slice(0, openingBoard.index).map((move) => move.uci)};
  }
  if (board === "replay" && gameReplay && gameVariation?.position && !gameVariation.loading) {
    return {fen: gameVariation.rootFen, moves: gameVariation.history.map((move) => move.uci), pgn: selectedReview().pgn};
  }
  if (board === "study" && explorer?.position && explorer.positionReady) {
    return {fen: explorer.history[0].fen, moves: explorer.history.slice(1).map((move) => move.uci), pgn: selectedReview().pgn};
  }
  throw new Error("Wait for the position to finish loading before copying.");
}
function renderPuzzle() {
  if (!puzzle) return;
  const position = puzzle.position;
  $("#puzzle-panel").classList.toggle("no-position", !puzzle.history.length);
  $("#puzzle-board").innerHTML = position ? explorerBoard(position, puzzle.color, puzzle.selected, "") : "";
  $("#puzzle-turn").textContent = position ? (position.result ? `Game over: ${position.result}` : `${position.turn} to move`) : "No position saved.";
  $("#puzzle-turn").hidden = puzzle.history.length > 1 && !position?.result;
  $("#puzzle-history").textContent = puzzle.history.length > 1
    ? `Moves: ${moveText(numberedFen(puzzle.history[0].fen, selectedSet().solutions?.[puzzle.number]?.text),
      puzzle.history.slice(1))}` : "";
  $("#puzzle-panel").querySelector('[data-puzzle-action="back"]').disabled = !position || puzzle.history.length < 2;
  $("#puzzle-panel").querySelector('[data-puzzle-action="reset"]').disabled = !position || puzzle.history.length < 2;
  $("#puzzle-panel").querySelector('[data-puzzle-action="flip"]').disabled = !position;
  $("#puzzle-analyse").disabled = !position || (!puzzle.analysisActive && !!position.result);
  $("#puzzle-analyse").textContent = puzzle.analysisActive ? "Hide analysis" : "Analyse position";
  $("#puzzle-analysis").hidden = !puzzle.analysisActive;
  $("#puzzle-remove").hidden = !selectedSet().puzzles?.[puzzle.number];
  $("#puzzle-solutions").hidden = !position || $("#puzzle-import").hidden;
  $("#puzzle-session").hidden = !position || !$("#puzzle-import").hidden;
  $("#puzzle-remove-solutions").hidden = !selectedSet().solutions?.[puzzle.number];
  const items = exercisesFor(cycleNo);
  $("#puzzle-session-progress").textContent = `Cycle ${cycleNo}: ${items.filter((item) => item.score !== null).length} of ${items.length} saved`;
}
function updatePuzzleScore() {
  if (!puzzle || puzzle.analysisActive || puzzle.revealed) return;
  const solution = selectedSet().solutions?.[puzzle.number];
  const moves = puzzle.history.slice(1).map((item) => item.uci);
  if (!solution?.lines.length || !moves.length) return;
  const matches = solution.lines.filter((line) => line[0].uci === moves[0]);
  const complete = matches.some((line) => line.every((move, i) => move.uci === moves[i]));
  const onLine = matches.some((line) => moves.every((move, i) => line[i]?.uci === move));
  $("#puzzle-result").value = !matches.length ? "0" : complete ? "1" : puzzle.scoreDraft;
  $("#puzzle-score-feedback").textContent = !matches.length
    ? "The first move is not in your saved lines. Change the result if yours also wins."
    : complete ? "You followed a saved line to the end."
    : onLine ? "Your moves match a saved line so far."
    : "This differs from your saved lines. Choose the result yourself.";
}
function hidePuzzleAnalysis() {
  if (!puzzle) return;
  puzzle.analysisActive = false;
  puzzle.analysisController?.abort();
  $("#puzzle-analysis-lines").replaceChildren();
  $("#puzzle-analysis-status").textContent = "";
  $("#puzzle-analysis-retry").hidden = true;
  renderPuzzle();
}
async function analysePuzzlePosition() {
  const current = puzzle;
  current.analysisController?.abort();
  const controller = new AbortController();
  current.analysisController = controller;
  const status = $("#puzzle-analysis-status"), lines = $("#puzzle-analysis-lines");
  lines.replaceChildren();
  $("#puzzle-analysis-retry").hidden = true;
  status.classList.remove("error-text");
  if (current.position.result) { status.textContent = "This position has ended."; return; }
  status.textContent = "Stockfish is analysing…";
  const depth = state.analysisSettings?.explorerDepth ?? DEFAULT_EXPLORER_DEPTH;
  const payload = {fen: numberedFen(current.history[0].fen, selectedSet().solutions?.[current.number]?.text),
    moves: current.history.slice(1).map((item) => item.uci), depth};
  let completed = false, top = false, analysedDepth = 0;
  try {
    await readEngineStream(payload, controller.signal, (info) => {
      if (puzzle !== current || !current.analysisActive) return false;
      if (info.complete) { completed = true; return; }
      if (![1, 2, 3].includes(info.index)) return;
      if (info.index === 1) top = true;
      let line = lines.querySelector(`[data-puzzle-line="${info.index}"]`);
      if (!line) {
        line = document.createElement("div");
        line.className = "explorer-line";
        line.dataset.puzzleLine = info.index;
        line.innerHTML = '<button type="button" data-puzzle-action="line"><span></span><strong></strong><span class="line-evaluation"></span></button><details><summary>Full line</summary><p class="line-notation"></p></details>';
        const later = [...lines.children].find((item) => Number(item.dataset.puzzleLine) > info.index);
        lines.insertBefore(line, later || null);
      }
      const button = line.querySelector("button");
      button.querySelector("span").textContent = info.index === 1 ? "Stockfish's top choice" : "Another option";
      button.querySelector("strong").textContent = info.description;
      button.querySelector(".line-evaluation").textContent = evaluationLabel(info, current.solverColor);
      button.dataset.move = info.moves?.[0] || "";
      button.disabled = !button.dataset.move;
      renderVariation(line.querySelector(".line-notation"), info.line, info.moves, "puzzleAction");
      analysedDepth = Math.max(analysedDepth, info.depth);
      status.textContent = `Stockfish is analysing… (depth ${analysedDepth} / ${depth})`;
    });
    if (!controller.signal.aborted) {
      if (!completed || !top) throw new Error("Engine analysis ended unexpectedly.");
      status.textContent = "Analysis complete.";
    }
  } catch (error) {
    if (error.name !== "AbortError" && puzzle === current && !controller.signal.aborted) {
      status.textContent = `Analysis failed: ${error.message}`;
      status.classList.add("error-text");
      $("#puzzle-analysis-retry").hidden = false;
    }
  }
}
async function loadPuzzle(history, move = null) {
  const current = puzzle;
  current.controller?.abort();
  current.analysisController?.abort();
  if (current.analysisActive) {
    $("#puzzle-analysis-lines").replaceChildren();
    $("#puzzle-analysis-status").textContent = "Loading position…";
    $("#puzzle-analysis-retry").hidden = true;
  }
  const controller = new AbortController();
  current.controller = controller;
  current.loading = true;
  $("#puzzle-status").textContent = "Loading position…";
  $("#puzzle-status").classList.remove("error-text");
  try {
    const moves = history.slice(1).map((item) => item.uci);
    if (Array.isArray(move)) moves.push(...move.map((item) => item.uci));
    else if (move) moves.push(move);
    const response = await request("/api/explore-position", {fen: history[0].fen, moves}, controller.signal);
    const position = await response.json();
    if (puzzle !== current || controller.signal.aborted) return;
    current.position = position;
    current.selected = "";
    current.history = Array.isArray(move) ? [...history, ...move] :
      move ? [...history, {fen: position.fen, san: position.san, uci: move}] : history;
    renderPuzzle();
    if (move && !Array.isArray(move)) updatePuzzleScore();
    $("#puzzle-status").textContent = "";
    if (current.analysisActive) void analysePuzzlePosition();
  } catch (error) {
    if (error.name !== "AbortError" && puzzle === current) {
      $("#puzzle-status").textContent = `Unable to load position: ${error.message}`;
      $("#puzzle-status").classList.add("error-text");
      if (current.analysisActive) {
        $("#puzzle-analysis-status").textContent = "Position unchanged. Retry analysis for the current board.";
        $("#puzzle-analysis-retry").hidden = false;
      }
    }
  } finally {
    if (puzzle === current && current.controller === controller) current.loading = false;
  }
}
function openPuzzle(number, editing = false) {
  if (timer && Number(timer.button.closest("tr").dataset.position) !== number) {
    notify("Stop the current exercise timer before opening another puzzle.", true); return;
  }
  if (dirtyPuzzleInput() && !window.confirm("Discard the unsaved puzzle import?")) return;
  closePuzzle();
  const fen = selectedSet().puzzles?.[number];
  const solverColor = fen?.split(" ")[1] === "b" ? "black" : "white";
  puzzle = {number, color: solverColor, solverColor, analysisActive: false, analysisController: null,
    position: null, selected: "", history: fen ? [{fen, san: ""}] : [], controller: null, revealed: false};
  $("#puzzle-title").textContent = editing ? `${fen ? "Edit" : "Add"} position · Exercise ${number}` : `Exercise ${number}`;
  $("#puzzle-panel").hidden = false;
  $("#puzzle-panel").classList.toggle("editing", editing);
  $("#puzzle-import").hidden = !editing;
  $("#puzzle-pgn-position").value = "start";
  $("#puzzle-status").textContent = "";
  $("#puzzle-status").classList.remove("error-text");
  const row = $(`#exercise-rows tr[data-position="${number}"]`);
  const solution = selectedSet().solutions?.[number];
  $("#puzzle-lines").value = solution?.text ?? "";
  puzzle.solutionDraft = $("#puzzle-lines").value;
  $("#puzzle-result").value = row.querySelector('[data-field="result"]').value;
  puzzle.scoreDraft = $("#puzzle-result").value;
  $("#puzzle-score-feedback").textContent = "";
  $("#puzzle-score-feedback").className = "subtle";
  $("#puzzle-solution-reveal").textContent = "";
  $("#puzzle-solution-reveal").hidden = true;
  $("#puzzle-timer").textContent = timer ? "Stop" : "Start";
  $("#puzzle-remaining").textContent = row.querySelector(".timer-remaining").textContent;
  renderPuzzle();
  $("#puzzle-dialog").append($("#puzzle-panel"));
  $("#puzzle-dialog").showModal();
  if (editing) $("#puzzle-text").focus({preventScroll: true});
  if (fen) loadPuzzle(puzzle.history);
}
function dirtyCycle() {
  const cycle = chosenCycle();
  return $("#cycle-start").value !== cycle.start || $("#cycle-finish").value !== cycle.finish ||
    $("#cycle-target").value !== String(cycle.targetDays ?? "");
}
function canLeaveCycle() {
  return !dirtyCycle() || window.confirm("Discard unsaved cycle edits? Save the cycle first to keep them.");
}
function updateAutomaticFinish(set, cycle) {
  const items = set.exercises.filter((e) => e.cycle === cycle.cycle);
  if (!items.length || items.some((e) => e.score === null)) {
    if (cycle.finishAuto) { cycle.finish = ""; cycle.finishAuto = false; }
    return "";
  }
  if (cycle.finish && !cycle.finishAuto) return "";
  if (items.some((e) => !e.date)) {
    cycle.finish = ""; cycle.finishAuto = false;
    return "Add an actual date for every scored exercise to calculate the finish.";
  }
  const finish = items.reduce((latest, e) => e.date > latest ? e.date : latest, "");
  if (!cycle.start || finish < cycle.start) {
    cycle.finish = ""; cycle.finishAuto = false;
    return "Set a cycle start on or before the last exercise date to calculate the finish.";
  }
  cycle.finish = finish; cycle.finishAuto = true;
  return "";
}
function readNumber(input, minimum) {
  if (input.value === "") return null;
  const value = Number(input.value);
  if (!isInteger(value, minimum)) throw new Error(`Enter a whole number of at least ${minimum}.`);
  return value;
}

function profileFor(user) { return state.profiles[user.toLowerCase()]; }
function gameScore(games) {
  if (!games.length) return "—";
  return `${(100 * games.reduce((sum, g) => sum + (g.result === "Win" ? 1 : g.result === "Draw" ? 0.5 : 0), 0) / games.length).toFixed(1)}%`;
}
function results(games) {
  return ["Win", "Draw", "Loss"].map((r) => games.filter((g) => g.result === r).length);
}
function renderChess() {
  const profile = profileFor(activeUser);
  const games = profile?.games || [];
  const [wins, draws, losses] = results(games);
  const rating = profile?.currentRating ?? profile?.ratings?.at(-1)?.rating ?? "—";
  const ratingLabel = profile?.currentRating != null ? "current API Rapid rating" : "saved baseline rating";
  $("#chess-stats").innerHTML = stat("Rapid rating", rating, ratingLabel) +
    stat("Rapid games", games.length, "cached completed games") +
    stat("Game score", gameScore(games), "wins + half of draws") +
    stat("W / D / L", `${wins} / ${draws} / ${losses}`, "cached period");
  $("#refresh-status").textContent = profile?.refreshedAt
    ? `Last refreshed: ${profile.refreshedAt}. ${profile.allHistory ? "All available history" : `Continuous coverage from ${profile.coverageFrom}`} through ${profile.coverageThrough} (UTC).`
    : "Connect a username to see games.";
  renderComparison(profile);
  renderRatingHistory(profile);
}
function renderRatingHistory(profile) {
  const games = [...(profile?.games || [])].filter((g) => Number.isFinite(g.rating))
    .sort((a, b) => (a.endTime || a.date).localeCompare(b.endTime || b.date));
  const snapshots = [...(profile?.ratings || [])].sort((a, b) => a.date.localeCompare(b.date));
  const notes = snapshots.length
    ? `<div class="snapshots"><strong>Refresh snapshots:</strong> ${snapshots.map((s) => `${escapeHTML(s.date)}: ${escapeHTML(s.rating)}`).join(" · ")}</div>` : "";
  if (!games.length) { $("#rating-history").innerHTML = `<p class="subtle">No archived ratings loaded yet.</p>${notes}`; return; }
  const values = games.map((g) => g.rating), min = Math.min(...values), max = Math.max(...values);
  const range = Math.max(1, max - min);
  const points = values.map((value, i) => `${(10 + i * 780 / Math.max(1, values.length - 1)).toFixed(1)},${(140 - (value - min) * 120 / range).toFixed(1)}`).join(" ");
  $("#rating-history").innerHTML = `<svg class="rating-chart" viewBox="0 0 800 160" preserveAspectRatio="none" role="img" aria-label="Rapid rating history: ${min} to ${max}"><polyline points="${points}" fill="none" stroke="#438d69" stroke-width="2" vector-effect="non-scaling-stroke"/></svg>
    <div class="rating-legend"><span>${escapeHTML(games[0].date)}</span><span>${min}–${max} rating</span><span>${escapeHTML(games[games.length - 1].date)}</span></div>${notes}`;
}
function renderComparison(profile) {
  const cycle = chosenCycle();
  if (!cycle.start) {
    $("#comparison").innerHTML = '<p class="subtle">Add a start date for the selected cycle.</p>';
    return;
  }
  const now = today();
  const games = (profile?.games || []).filter((g) => g.date <= now);
  const before = games.filter((g) => g.date < cycle.start);
  const during = games.filter((g) => g.date >= cycle.start && (!cycle.finish || g.date <= cycle.finish));
  const after = cycle.finish && cycle.finish <= now ? games.filter((g) => g.date > cycle.finish) : [];
  const description = (list) => {
    const opponents = list.filter((g) => Number.isFinite(g.opponentRating));
    const average = opponents.length ? Math.round(opponents.reduce((sum, g) => sum + g.opponentRating, 0) / opponents.length) : null;
    const ratings = list.filter((g) => Number.isFinite(g.rating)).sort((a, b) => (a.endTime || a.date).localeCompare(b.endTime || b.date));
    const rating = ratings.length === 1 ? ` · archived rating ${ratings[0].rating}`
      : ratings.length ? ` · archived ratings ${ratings[0].rating} → ${ratings.at(-1).rating}` : "";
    return `${list.length} ${list.length === 1 ? "game" : "games"} · ${gameScore(list)} · ${results(list).join(" / ")} W/D/L${average === null ? "" : ` · avg opponent ${average}`}${rating}`;
  };
  const duringDates = cycle.start > now ? "Not started yet"
    : `${cycle.start} to ${cycle.finish && cycle.finish < now ? cycle.finish : now}${!cycle.finish || cycle.finish > now ? " (ongoing)" : ""}`;
  const afterDates = cycle.finish && cycle.finish < now ? `${addDays(cycle.finish, 1)} to ${now}`
    : cycle.finish === now ? "No days have elapsed since the finish" : "Available after actual finish";
  const coverage = profile?.allHistory && profile.coverageThrough >= now
    ? "All available history refreshed through today."
    : "Only cached games are included. Results update automatically at training milestones.";
  $("#comparison").innerHTML = `<p class="subtle">${escapeHTML(selectedSet().name)} · Cycle ${cycle.cycle}</p>
    <div class="comparison-row"><span>Before<br><small class="muted">Through ${escapeHTML(addDays(cycle.start, -1))}</small></span><strong>${escapeHTML(description(before))}</strong></div>
    <div class="comparison-row"><span>During<br><small class="muted">${escapeHTML(duringDates)}</small></span><strong>${cycle.start > now ? "—" : escapeHTML(description(during))}</strong></div>
    <div class="comparison-row"><span>After<br><small class="muted">${escapeHTML(afterDates)}</small></span><strong>${!cycle.finish || cycle.finish > now ? "—" : escapeHTML(description(after))}</strong></div>
    <p class="hint">${escapeHTML(coverage)} Archived game ratings are as reported by Chess.com, not necessarily pre-game ratings.</p>`;
}

const DRAW_RESULTS = new Set(["agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"]);
const LOSS_RESULTS = new Set(["checkmated", "resigned", "timeout", "abandoned", "lose"]);
function mapGame(game, username) {
  if (game.time_class !== "rapid" || game.rules !== "chess") return null;
  const color = ["white", "black"].find((side) => game[side]?.username?.toLowerCase() === username);
  if (!color || !game.url || !Number.isFinite(game.end_time)) throw new Error("Chess.com returned a game with missing player or date data.");
  const player = game[color], opponent = game[color === "white" ? "black" : "white"];
  const result = player.result === "win" ? "Win" : DRAW_RESULTS.has(player.result) ? "Draw" : LOSS_RESULTS.has(player.result) ? "Loss" : null;
  if (!result) throw new Error(`Unrecognised Chess.com game result: ${player.result}`);
  const endTime = new Date(game.end_time * 1000).toISOString();
  return {date: endTime.slice(0, 10), endTime, url: game.url, result,
    color: color === "white" ? "White" : "Black", rating: player.rating ?? null,
    opponentRating: opponent?.rating ?? null, control: game.time_control || "",
    rated: !!game.rated, note: ""};
}
async function chessRequest(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Chess.com request failed (${response.status}): ${url}`);
  return response.json();
}
async function fetchChess(user, start, progress) {
  const now = today();
  if (start && start > now) throw new Error("Choose a start date no later than today.");
  const prefix = `https://api.chess.com/pub/player/${encodeURIComponent(user)}`;
  const months = [];
  if (!start) {
    progress("Finding available archives…");
    const archives = await chessRequest(`${prefix}/games/archives`);
    if (!Array.isArray(archives.archives)) throw new Error("Invalid Chess.com archive list.");
    for (const archive of archives.archives) {
      if (typeof archive !== "string") throw new Error("Invalid Chess.com archive URL.");
      const match = archive.match(/\/(\d{4})\/(0[1-9]|1[0-2])$/);
      if (!match) throw new Error("Invalid Chess.com archive URL.");
      const month = `${match[1]}/${match[2]}`;
      if (month.replace("/", "-") <= now.slice(0, 7)) months.push(month);
    }
    months.sort();
    start = months.length ? `${months[0].replace("/", "-")}-01` : "0001-01-01";
  } else {
    let year = Number(start.slice(0, 4)), month = Number(start.slice(5, 7));
    const lastYear = Number(now.slice(0, 4)), lastMonth = Number(now.slice(5, 7));
    while (year < lastYear || (year === lastYear && month <= lastMonth)) {
      months.push(`${year}/${String(month).padStart(2, "0")}`);
      month++;
      if (month === 13) { month = 1; year++; }
      if (months.length > 120) throw new Error("Choose a date within the last 10 years, or select all available history.");
    }
  }
  const stats = await chessRequest(`${prefix}/stats`);
  const games = [];
  for (const [index, monthPath] of months.entries()) {
    progress(`Fetching ${monthPath} (${index + 1} of ${months.length})…`);
    const archive = await chessRequest(`${prefix}/games/${monthPath}`);
    if (!Array.isArray(archive.games)) throw new Error(`Invalid Chess.com archive for ${monthPath}.`);
    for (const raw of archive.games) {
      const game = mapGame(raw, user);
      if (game && game.date >= start && game.date <= now) games.push(game);
    }
  }
  return {games, currentRating: stats.chess_rapid?.last?.rating ?? null, from: start, through: now};
}
function mergeGames(existing, fresh) {
  const byUrl = new Map(existing.map((g) => [g.url, g]));
  for (const game of fresh) {
    const old = byUrl.get(game.url);
    byUrl.set(game.url, {...old, ...game, note: old?.note || game.note});
  }
  return [...byUrl.values()];
}
function dueChessMilestones(data, now = today()) {
  const milestones = [];
  for (const set of data.sets) {
    const first = set.cycles.find((cycle) => cycle.cycle === 1);
    if (first?.start && addDays(first.start, -1) <= now) {
      milestones.push(JSON.stringify([set.id, "before", first.start]));
    }
    for (const cycle of set.cycles) {
      if (!cycle.finish || cycle.finish > now) continue;
      milestones.push(JSON.stringify([set.id, "cycle", cycle.cycle, cycle.finish]));
      if (cycle.cycle === 7 && addDays(cycle.finish, 30) <= now) {
        milestones.push(JSON.stringify([set.id, "follow-up", cycle.finish]));
      }
    }
  }
  return milestones;
}
function updateChessProfile(next, user, fetched, allHistory, milestones) {
  const old = next.profiles[user] || {games: [], ratings: []};
  const from = fetched.from;
  const overlaps = old.coverageFrom && old.coverageThrough && from <= addDays(old.coverageThrough, 1) && fetched.through >= old.coverageFrom;
  const ratings = [...old.ratings];
  if (fetched.currentRating !== null) {
    const snapshot = {date: fetched.through, rating: fetched.currentRating, phase: "Refresh", note: "Current Rapid rating at refresh"};
    const index = ratings.findIndex((r) => r.date === snapshot.date && r.phase === "Refresh");
    if (index >= 0) ratings[index] = snapshot; else ratings.push(snapshot);
  }
  next.profiles[user] = {...old, ratings, games: mergeGames(old.games, fetched.games), currentRating: fetched.currentRating,
    coverageFrom: overlaps ? [from, old.coverageFrom].sort()[0] : from,
    coverageThrough: fetched.through, allHistory: allHistory || !!(overlaps && old.allHistory),
    refreshedAt: new Date().toISOString(), refreshRequested: false,
    refreshMilestones: [...new Set([...(old.refreshMilestones || []), ...milestones])]};
}
async function automaticChessRefresh(force = false) {
  const user = state.activeUser || Object.keys(state.profiles)[0], profile = user && state.profiles[user];
  if (!profile || !(profile.autoRefresh || (profile.autoRefresh === undefined && profile.refreshedAt)) || loading) return;
  const pending = dueChessMilestones(state).filter((milestone) => !(profile.refreshMilestones || []).includes(milestone));
  if (!force && ((!pending.length && !profile.refreshRequested) || autoRefreshFailure === `${user}:${today()}`)) return;
  loading = true;
  $("#chess-connect-form button").disabled = true;
  $("#retry-refresh").disabled = true;
  $("#auto-refresh-status").textContent = "Refreshing Chess.com games in the background…";
  try {
    const coverage = profile.coverageThrough;
    const start = profile.allHistory && coverage && dateNumber(today()) - dateNumber(coverage) < 3650 * DAY ? coverage : "";
    const fetched = await fetchChess(user, start, () => {});
    if ((state.activeUser || Object.keys(state.profiles)[0]) !== user || !state.profiles[user]) return;
    const next = clone(state);
    next.activeUser = user;
    const stillDue = new Set(dueChessMilestones(next, fetched.through));
    updateChessProfile(next, user, fetched, !start, pending.filter((milestone) => stillDue.has(milestone)));
    await persist(next);
    autoRefreshFailure = "";
    renderChess();
    $("#auto-refresh-status").textContent = "Automatic refresh complete.";
    $("#retry-refresh").hidden = true;
  } catch (error) {
    autoRefreshFailure = `${user}:${today()}`;
    $("#auto-refresh-status").textContent = `Automatic refresh failed: ${error.message}. Retry or reopen the app.`;
    $("#retry-refresh").hidden = false;
    notify(`Chess.com automatic refresh failed: ${error.message}`, true);
  } finally {
    loading = false;
    $("#chess-connect-form button").disabled = false;
    $("#retry-refresh").disabled = false;
  }
}
function download(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url; link.download = filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function exportFilename(kind, extension) {
  const date = new Date();
  const twoDigits = (number) => String(number).padStart(2, "0");
  const stamp = `${twoDigits(date.getDate())}${twoDigits(date.getMonth() + 1)}${twoDigits(date.getFullYear() % 100)}`;
  const difficulty = (position) => position <= 222 ? "E" : position <= 984 ? "I" : position <= 1128 ? "A" : "X";
  const ranges = [];
  for (const item of exercisesFor(cycleNo).filter((e) => e.score !== null)) {
    const level = difficulty(item.position), previous = ranges[ranges.length - 1];
    if (previous && previous.level === level && previous.last + 1 === item.position) previous.last = item.position;
    else ranges.push({level, first: item.position, last: item.position});
  }
  const parts = [];
  for (const range of ranges) {
    const part = `${range.level}${String(range.first).padStart(4, "0")}${String(range.last).padStart(4, "0")}`;
    if ([...parts, part].join("-").length > 160) { parts.push("more"); break; }
    parts.push(part);
  }
  return `mollychess-${kind}-${stamp}-${parts.join("-") || "no-scored"}-C${cycleNo}.${extension}`;
}

async function analyseSelectedGame(pgn, color, button, sourceGame = null, existingReviewId = "") {
  if (analysing || !canLeaveReview()) return;
  closeExplorer();
  gameVariation?.analysisController?.abort();
  replayEngineEnabled = false;
  if ($("#replay-engine-toggle")) $("#replay-engine-toggle").checked = false;
  applyReplayEngine();
  if ($("#game-replay-live")) $("#game-replay-live").hidden = true;
  analysing = true;
  $("#delete-review").disabled = true;
  $("#analysis-status").textContent = "Analysing both players locally. This may take several minutes. Please keep this page open.";
  $("#home-workspace-button").disabled = true; $("#analysis-workspace-button").disabled = true; $("#tracker-workspace-button").disabled = true; $("#journal-workspace-button").disabled = true; $("#openings-workspace-button").disabled = true; $("#settings-workspace-button").disabled = true;
  $("#analysis-select").disabled = true;
  $("#recent-games-form").inert = true;
  $("#recent-game-rows").inert = true;
  $("#review-opening-form").inert = true;
  $("#analysis-review").inert = true;
  const save = $("#save-review"); if (save) save.disabled = true;
  button.dataset.label = button.textContent;
  setBusy(button, true, "Analysing…");
  try {
    const response = await request("/api/analyse-game", {
      pgn, color, depth: state.analysisSettings?.explorerDepth ?? DEFAULT_EXPLORER_DEPTH,
    });
    const result = await response.json();
    if (!Array.isArray(result.assessments) || !result.assessments.length ||
        (existingReviewId && (!gameReplay || result.assessments.length !== gameReplay.moves.length ||
          result.assessments.some((assessment, index) => assessment.ply !== gameReplay.moves[index].ply ||
            assessment.fen !== gameReplay.moves[index].before || assessment.uci !== gameReplay.moves[index].uci)))) {
      throw new Error("The engine did not return complete game assessments.");
    }
    const next = clone(state);
    let review;
    if (existingReviewId) {
      review = next.gameReviews.find((item) => item.id === existingReviewId);
      if (!review) throw new Error("The saved review no longer exists.");
      review.assessments = result.assessments;
      review.assessmentDepth = result.depth;
      review.assessmentEngine = result.engine;
    } else {
      review = {...result, id: crypto.randomUUID(), ...(sourceGame ? {sourceGame} : {})};
      (next.gameReviews ||= []).unshift(review);
    }
    validateData(next);
    await persist(next);
    selectedReviewId = review.id; renderReviews(); focusAnalysisReview();
    $("#analysis-status").textContent = "Analysis complete and saved.";
  } catch (error) {
    $("#analysis-status").textContent = `Analysis failed: ${error.message}`;
    notify(error.message, true);
    if (selectedReview() && $("#position-explorer")) startExplorer(reviewPositionIndex);
  } finally {
    analysing = false; setBusy(button, false);
    $("#recent-games-form").inert = false;
    $("#recent-game-rows").inert = false;
    $("#review-opening-form").inert = false;
    $("#analysis-review").inert = false;
    $("#delete-review").disabled = !selectedReview();
    $("#home-workspace-button").disabled = false; $("#analysis-workspace-button").disabled = false; $("#tracker-workspace-button").disabled = false; $("#journal-workspace-button").disabled = false; $("#openings-workspace-button").disabled = false; $("#settings-workspace-button").disabled = false;
    $("#analysis-select").disabled = false;
    const currentSave = $("#save-review"); if (currentSave) currentSave.disabled = false;
  }
}
function registerEvents() {
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-copy-pgn]");
    if (!button || button.disabled) return;
    button.dataset.label = button.textContent;
    const status = button.parentElement.querySelector(".pgn-copy-status");
    status.textContent = "";
    status.classList.remove("error-text");
    try {
      const position = displayedPgnPosition(button.dataset.copyPgn);
      if (!navigator.clipboard?.writeText) throw new Error("Clipboard access is unavailable. Open the app on localhost or HTTPS.");
      setBusy(button, true, "Copying…");
      const response = await request("/api/position-pgn", position);
      const result = await response.json();
      if (typeof result.pgn !== "string" || !result.pgn.trim()) throw new Error("The server returned an invalid PGN.");
      await navigator.clipboard.writeText(result.pgn);
      status.textContent = "Copied.";
    } catch (error) {
      status.classList.add("error-text");
      status.textContent = `Could not copy PGN: ${error.message}`;
    } finally {
      setBusy(button, false);
    }
  });
  for (const button of document.querySelectorAll("button")) button.dataset.label = button.textContent;
  resetOpeningLineForm();
  $("#tactics-woodpecker").addEventListener("click", () => setTacticsSection("woodpecker"));
  $("#tactics-custom").addEventListener("click", () => setTacticsSection("custom"));
  $("#custom-dialog-close").addEventListener("click", closeCustomEditor);
  $("#custom-puzzle-dialog").addEventListener("cancel", (event) => {
    event.preventDefault(); closeCustomEditor();
  });
  $("#custom-category-add").addEventListener("click", addCustomCategory);
  $("#custom-puzzle-category").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); addCustomCategory(); }
  });
  $("#custom-category-selected").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-custom-category]");
    if (!button || !customDraft) return;
    customDraft.categories.splice(Number(button.dataset.removeCustomCategory), 1);
    $("#custom-dialog-status").textContent = "";
    renderCustomCategories();
    $("#custom-puzzle-category").focus();
  });
  $("#custom-puzzle-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (analysing || !customDraft) return;
    const button = event.submitter, name = $("#custom-puzzle-name").value.trim();
    const text = $("#custom-puzzle-lines").value.trim();
    if (!name || !text) { $("#custom-dialog-status").textContent = "Enter a name and at least one solution line."; return; }
    if ($("#custom-puzzle-category").value.trim() && !addCustomCategory()) return;
    analysing = true; setBusy(button, true, "Saving…");
    $("#custom-puzzle-form").inert = true;
    try {
      const response = await request("/api/study-lines", {fen: customDraft.fen, text, allowFirstMark: true});
      const {lines} = await response.json();
      const next = clone(state), items = next.customPuzzles ||= [];
      const index = items.findIndex((item) => item.id === customDraft.id);
      if (customDraft.id && index < 0) throw new Error("This puzzle no longer exists.");
      const item = {id: customDraft.id || crypto.randomUUID(), name, categories: [...customDraft.categories], fen: customDraft.fen,
        source: customDraft.source, text, lines};
      if (index >= 0 && items[index].needsPractice !== undefined) item.needsPractice = items[index].needsPractice;
      if (index < 0) items.push(item); else items[index] = item;
      validateData(next);
      await persist(next);
      if (customPractice?.item.id === item.id) closeCustomPractice();
      $("#custom-puzzle-dialog").close(); customDraft = null;
      renderCustomPuzzles(); notify("Custom puzzle saved.");
    } catch (error) { $("#custom-dialog-status").textContent = error.message; }
    finally { analysing = false; $("#custom-puzzle-form").inert = false; setBusy(button, false); }
  });
  $("#custom-puzzle-list").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-custom-open], [data-custom-edit], [data-custom-delete]");
    if (!button || analysing) return;
    const id = button.dataset.customOpen || button.dataset.customEdit || button.dataset.customDelete;
    const item = (state.customPuzzles || []).find((entry) => entry.id === id);
    if (!item) { notify("This puzzle no longer exists.", true); return; }
    if (button.hasAttribute("data-custom-open")) { openCustomPractice(item); return; }
    if (button.hasAttribute("data-custom-edit")) { openCustomEditor(item); return; }
    if (!window.confirm(`Delete "${item.name}"?`)) return;
    analysing = true; button.disabled = true;
    try {
      const next = clone(state);
      next.customPuzzles = next.customPuzzles.filter((entry) => entry.id !== id);
      await persist(next);
      if (customPractice?.item.id === id) closeCustomPractice();
      renderCustomPuzzles(); notify("Custom puzzle deleted.");
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; button.disabled = false; }
  });
  $("#custom-practice-close").addEventListener("click", closeCustomPractice);
  $("#custom-practice-next").addEventListener("click", () => {
    const current = customPractice;
    if (!current || current.saving) return;
    const nextId = current.queue[current.queue.indexOf(current.item.id) + 1];
    const item = (state.customPuzzles || []).find((entry) => entry.id === nextId);
    if (item) openCustomPractice(item, current.queue);
  });
  $("#custom-practice").addEventListener("cancel", (event) => {
    event.preventDefault();
    closeCustomPractice();
  });
  $("#custom-practice-board").addEventListener("click", (event) => {
    const current = customPractice, square = event.target.closest("[data-square]")?.dataset.square;
    if (!current?.position || current.loading || !square) return;
    const candidates = current.position.moves.filter((move) => move.slice(0, 4) === current.selected + square);
    if (candidates.length) {
      let move = candidates[0];
      if (candidates.length > 1) {
        const promotion = window.prompt("Promote to queen, rook, bishop, or knight (q, r, b, n):", "q");
        if (promotion === null) return;
        move = candidates.find((candidate) => candidate[4] === promotion.trim().toLowerCase());
        if (!move) {
          $("#custom-practice-status").classList.remove("correct", "wrong");
          $("#custom-practice-status").textContent = "Choose q, r, b, or n for promotion."; return;
        }
      }
      void loadCustomPosition(current.history, move);
    } else {
      current.selected = current.position.moves.some((move) => move.startsWith(square)) ? square : "";
      renderCustomPractice();
      $(`#custom-practice-board [data-square="${square}"]`)?.focus();
    }
  });
  $("#custom-practice").addEventListener("click", async (event) => {
    const action = event.target.closest("[data-custom-action]")?.dataset.customAction, current = customPractice;
    if (!action || !current?.position || current.loading || current.saving) return;
    if (action === "back" && current.history.length > 1) void loadCustomPosition(current.history.slice(0, -1));
    if (action === "reset" && current.history.length > 1) void loadCustomPosition(current.history.slice(0, 1));
    if (action === "flip") { current.color = current.color === "white" ? "black" : "white"; renderCustomPractice(); }
    if (action === "reveal") {
      $("#custom-practice-solution").hidden = false;
      if (!current.solved) {
        current.failed = true;
        await saveCustomPracticeStatus(current, true);
      }
    }
    if (action === "check") {
      const moves = current.history.slice(1).map((move) => move.uci);
      const matches = current.item.lines.filter((line) => moves.every((move, index) => line[index]?.uci === move));
      const correct = moves.length > 0 && matches.some((line) => line.length === moves.length);
      $("#custom-practice-status").classList.toggle("correct", correct);
      $("#custom-practice-status").classList.toggle("wrong", moves.length > 0 && !matches.length);
      $("#custom-practice-status").textContent = !moves.length ? "Play a line before checking." :
        correct ? "Correct ✓" :
        matches.length ? "This line matches so far. Continue the line." : "Wrong ✗";
      if (moves.length && !matches.length) {
        current.failed = true; current.solved = false;
        await saveCustomPracticeStatus(current, true);
      } else if (correct) {
        current.solved = true;
        if (!current.failed) await saveCustomPracticeStatus(current, false);
      }
    }
  });
  document.addEventListener("click", (event) => {
    for (const menu of document.querySelectorAll(".opening-actions[open]")) {
      if (!menu.contains(event.target)) menu.open = false;
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const menu = event.target.closest(".opening-actions[open]");
    if (menu) { menu.open = false; menu.querySelector("summary").focus(); }
  });
  $("#opening-create-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (analysing) return;
    if (openingId && $("#opening-line-name").value && !window.confirm("Discard the unsaved line name?")) return;
    if (dirtyOpeningNote() && !(await saveOpeningNote())) return;
    if (openingBoard?.mode === "edit" && $("#opening-board-name").value !== openingBoard.line.name &&
        !window.confirm("Discard the unsaved line name?")) return;
    const button = event.submitter, name = $("#opening-name").value.trim();
    if (!name) { notify("Enter an opening name.", true); return; }
    try {
      analysing = true; setBusy(button, true, "Saving…");
      const next = clone(state), opening = {id: crypto.randomUUID(), name, color: $("#opening-color").value, lines: []};
      (next.openings ||= []).push(opening);
      await persist(next);
      openingId = opening.id; openingBoard = null; $("#opening-board-section").hidden = true;
      $("#opening-line-form").hidden = false; $("#opening-create-menu").open = false;
      $("#opening-name").value = ""; resetOpeningLineForm(); renderOpenings();
      notify("Opening saved.");
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; setBusy(button, false); }
  });
  $("#opening-line-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (analysing || !openingId) return;
    const name = $("#opening-line-name").value.trim(), button = event.submitter || $("#opening-line-start");
    if (!name) { notify("Enter a line name before starting.", true); return; }
    if (dirtyOpeningNote() && !(await saveOpeningNote())) return;
    if (openingBoard?.mode === "edit" && $("#opening-board-name").value !== openingBoard.line.name &&
        !window.confirm("Discard the unsaved line name?")) return;
    try {
      analysing = true; setBusy(button, true, "Creating…");
      const next = clone(state), opening = next.openings.find((item) => item.id === openingId);
      const line = {id: crypto.randomUUID(), name, text: "", notes: "", moves: []};
      opening.lines.push(line);
      await persist(next);
      resetOpeningLineForm(); $("#opening-line-form").hidden = true;
      startOpeningBoard(line, "edit", opening.color);
      renderOpenings();
      $("#opening-board").scrollIntoView({behavior: "smooth", block: "center"});
      notify("Line created. Play moves on the board; each move saves automatically.");
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; setBusy(button, false); }
  });
  $("#opening-view").addEventListener("change", (event) => {
    const select = event.target.closest(".opening-linked-reviews");
    if (select?.value) {
      const previous = selectedReviewId;
      selectedReviewId = select.value;
      if (!openWorkspace("analysis")) selectedReviewId = previous;
      select.value = "";
    }
  });
  $("#openings-workspace").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-opening-action]");
    if (!button || analysing) return;
    const opening = (state.openings || []).find((item) => item.id === button.closest("[data-opening-id]").dataset.openingId);
    if (!opening) return;
    const action = button.dataset.openingAction, line = opening.lines.find((item) => item.id === button.dataset.lineId);
    if (action === "open-opening" || action === "back-to-openings") {
      if (!canLeaveOpening()) return;
      openingId = action === "open-opening" ? opening.id : "";
      $("#opening-create-menu").open = false; $("#opening-name").value = "";
      resetOpeningLineForm(); renderOpenings();
      if (action === "open-opening") $("#opening-view h2")?.focus();
      if (action === "back-to-openings") {
        [...$("#opening-list").querySelectorAll('[data-opening-action="open-opening"]')]
          .find((item) => item.closest("[data-opening-id]").dataset.openingId === opening.id)?.focus();
      }
      return;
    }
    if (action === "delete-opening") {
      if (opening.id === openingId && !canLeaveOpening()) return;
      const linked = (state.gameReviews || []).filter((review) => review.openingLink?.openingId === opening.id).length;
      if (!window.confirm(`Delete this opening and all its lines and notes?${linked ? `\n\nRemove its link from ${linked} game review(s)? The reviews will be kept.` : ""}`)) return;
      try {
        analysing = true; button.disabled = true;
        const next = clone(state); next.openings = next.openings.filter((item) => item.id !== opening.id);
        for (const review of next.gameReviews || []) {
          if (review.openingLink?.openingId === opening.id) delete review.openingLink;
        }
        await persist(next);
        if (opening.id === openingId) {
          openingId = ""; openingBoard = null; $("#opening-board-section").hidden = true;
          $("#opening-line-form").hidden = true; resetOpeningLineForm();
        }
        renderOpenings(); notify("Opening deleted.");
      } catch (error) { notify(error.message, true); }
      finally { analysing = false; button.disabled = false; }
      return;
    }
    if (action !== "add-line" && !line) return;
    if (!canLeaveOpening()) return;
    const linked = action === "delete" ? (state.gameReviews || []).filter((review) =>
      review.openingLink?.openingId === opening.id && review.openingLink.lineId === line.id).length : 0;
    if (action === "delete" && !window.confirm(`Delete "${line.name}" and its move notes?${linked ? `\n\nRemove this line from ${linked} game review(s)? The opening links will be kept.` : ""}`)) return;
    if (action === "delete") {
      try {
        analysing = true; button.disabled = true;
        const next = clone(state), edited = next.openings.find((item) => item.id === opening.id);
        edited.lines = edited.lines.filter((item) => item.id !== line.id);
        for (const review of next.gameReviews || []) {
          if (review.openingLink?.openingId === opening.id && review.openingLink.lineId === line.id) review.openingLink.lineId = "";
        }
        await persist(next);
        if (opening.id === openingId && openingBoard?.line.id === line.id) {
          openingBoard = null; $("#opening-board-section").hidden = true;
        }
        renderOpenings(); notify("Opening line deleted.");
      } catch (error) { notify(error.message, true); }
      finally { analysing = false; button.disabled = false; }
      return;
    }
    openingId = opening.id; openingBoard = null; $("#opening-board-section").hidden = true;
    $("#opening-name").value = ""; $("#opening-create-menu").open = false; resetOpeningLineForm();
    $("#opening-line-form").hidden = action !== "add-line";
    if (["study", "practice", "edit"].includes(action)) startOpeningBoard(line, action, opening.color);
    renderOpenings();
    if (action === "add-line") $("#opening-line-name").focus();
    else {
      $("#opening-board").scrollIntoView({behavior: "smooth", block: "center"});
      if (action === "practice") $("#opening-board-close").focus({preventScroll: true});
    }
  });
  $("#opening-line-cancel").addEventListener("click", () => {
    if (analysing || !canLeaveOpening()) return;
    resetOpeningLineForm(); $("#opening-line-form").hidden = true; renderOpenings();
    $("#opening-view [data-opening-action='add-line']")?.focus();
  });
  $("#opening-board-close").addEventListener("click", async () => {
    if (analysing || !(await saveOpeningNote())) return;
    if (openingBoard?.pendingReview && !canLeaveOpening()) return;
    if (openingBoard?.mode === "edit" && $("#opening-board-name").value !== openingBoard.line.name &&
        !window.confirm("Discard the unsaved line name?")) return;
    const previous = openingBoard;
    openingBoard = null; $("#opening-board-section").hidden = true;
    renderOpenings();
    if (previous) {
      const action = [...$("#opening-view").querySelectorAll(`[data-opening-action="${previous.mode}"]`)]
        .find((button) => button.dataset.lineId === previous.line.id &&
          button.closest("[data-opening-id]").dataset.openingId === openingId);
      action?.closest("details").querySelector("summary").focus();
    }
  });
  $("#opening-board-back").addEventListener("click", async () => {
    const current = openingBoard;
    if (current && !current.loading && !current.pendingReview && current.index > 0 && await saveOpeningNote() && openingBoard === current) {
      void loadOpeningBoard(current.index - 1, true);
    }
  });
  $("#opening-board-next").addEventListener("click", async () => {
    const current = openingBoard;
    if (current && !current.loading && !current.pendingReview &&
        current.index < (current.mode === "practice" ? current.frontier : current.line.moves.length) &&
        await saveOpeningNote() && openingBoard === current) {
      void loadOpeningBoard(current.index + 1, true);
    }
  });
  document.addEventListener("keydown", (event) => {
    if ($("#openings-workspace").hidden || $("#opening-board-section").hidden || analysing ||
        event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing ||
        !["ArrowLeft", "ArrowRight"].includes(event.key) || document.querySelector("dialog[open]") ||
        (event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])"))) return;
    event.preventDefault();
    const button = $(event.key === "ArrowLeft" ? "#opening-board-back" : "#opening-board-next");
    if (!button.disabled) button.click();
  });
  $("#opening-board-reset").addEventListener("click", async () => {
    const current = openingBoard;
    if (current && !current.pendingReview && !current.loading && await saveOpeningNote() && openingBoard === current) {
      if (current.mode === "practice") { current.failed = false; current.played = false; current.completed = false; current.frontier = 0; }
      void loadOpeningBoard(0);
    }
  });
  $("#opening-review-retry").addEventListener("click", () => {
    const current = openingBoard;
    if (current?.pendingReview && !analysing) void saveOpeningReview(current, current.pendingReview.needsPractice);
  });
  $("#opening-review-next").addEventListener("click", () => {
    const current = openingBoard;
    if (analysing || !current?.reviewQueue || current.loading || !canLeaveOpening() ||
        current.reviewIndex >= current.reviewQueue.length - 1) return;
    openOpeningReview(current.reviewQueue, current.reviewIndex + 1);
  });
  $("#opening-move-note").addEventListener("input", () => {
    clearTimeout(openingNoteTimer);
    $("#opening-note-status").textContent = "Unsaved note…";
    openingNoteTimer = setTimeout(() => { void saveOpeningNote(); }, 3000);
  });
  $("#opening-note-edit").addEventListener("click", () => {
    const current = openingBoard;
    if (analysing || !current || current.loading || current.mode === "practice" || !current.index) return;
    current.editingNote = true;
    renderOpeningBoard();
    $("#opening-move-note").focus({preventScroll: true});
  });
  $("#opening-note-done").addEventListener("click", async () => {
    const current = openingBoard;
    if (analysing || !current || current.loading || !(await saveOpeningNote()) || openingBoard !== current) return;
    current.editingNote = false;
    renderOpeningBoard();
    $("#opening-note-edit").focus({preventScroll: true});
  });
  $("#opening-note-retry").addEventListener("click", () => { void saveOpeningNote(); });
  $("#opening-board-remove").addEventListener("click", async (event) => {
    const current = openingBoard, button = event.currentTarget;
    if (!current || current.mode !== "edit" || !current.index || analysing || current.loading) return;
    if (!(await saveOpeningNote())) return;
    if (!window.confirm("Remove this move and all following moves and their notes?")) return;
    const index = current.index - 1;
    try {
      current.loading = true; analysing = true; setBusy(button, true, "Removing…");
      renderOpeningBoard();
      const moves = current.line.moves.slice(0, index);
      const response = await request("/api/explore-position", {fen: STARTING_FEN, moves: moves.map((item) => item.uci)});
      const position = await response.json();
      const next = clone(state), line = next.openings.find((item) => item.id === openingId).lines.find((item) => item.id === current.line.id);
      line.moveNotes = openingNotes(line).slice(0, index);
      line.notes = line.moveNotes.map((note) => note.replace(/[\r\n]+/g, " ")).join("\n");
      line.moves = moves;
      line.text = moves.map((item) => item.san).join(" ");
      delete line.review;
      await persist(next);
      current.line = line; current.position = position; current.index = index; current.selected = "";
      $("#opening-move-note").value = index ? (openingNotes(line)[index - 1] || "") : "";
      $("#opening-note-status").textContent = "";
      $("#opening-board-status").classList.remove("error-text");
      $("#opening-board-status").textContent = "Move removed and saved.";
      renderOpenings();
    } catch (error) {
      $("#opening-board-status").textContent = `Could not remove move: ${error.message}`;
      $("#opening-board-status").classList.add("error-text");
    } finally {
      current.loading = false; analysing = false; setBusy(button, false); renderOpeningBoard();
    }
  });
  $("#opening-board-rename").addEventListener("click", async (event) => {
    const current = openingBoard, name = $("#opening-board-name").value.trim(), button = event.currentTarget;
    if (!current || current.mode !== "edit" || analysing) return;
    if (!name) { notify("Enter a line name.", true); return; }
    if (!(await saveOpeningNote())) return;
    try {
      current.loading = true; analysing = true; setBusy(button, true, "Saving…");
      renderOpeningBoard();
      const next = clone(state), line = next.openings.find((item) => item.id === openingId).lines.find((item) => item.id === current.line.id);
      line.name = name;
      await persist(next);
      current.line = line; $("#opening-board-name").value = name;
      renderOpenings(); renderOpeningBoard(); notify("Line renamed.");
    } catch (error) { notify(error.message, true); }
    finally { current.loading = false; analysing = false; setBusy(button, false); renderOpeningBoard(); }
  });
  $("#opening-board").addEventListener("click", async (event) => {
    const current = openingBoard, square = event.target.closest("[data-square]")?.dataset.square;
    if (!current || !current.position || current.loading || current.pendingReview || analysing || current.mode === "study" || !square ||
        (current.mode === "practice" && (current.index < current.frontier || current.index >= current.line.moves.length))) return;
    const candidates = current.position.moves.filter((move) => move.slice(0, 4) === current.selected + square);
    if (candidates.length) {
      let move = candidates[0];
      if (candidates.length > 1) {
        const promotion = window.prompt("Promote to queen, rook, bishop, or knight (q, r, b, n):", "q");
        if (promotion === null) return;
        move = candidates.find((candidate) => candidate[4] === promotion.trim().toLowerCase());
        if (!move) { $("#opening-board-status").textContent = "Choose q, r, b, or n for promotion."; return; }
      }
      if (current.mode === "practice" && move !== current.line.moves[current.index].uci) {
        current.failed = true; current.selected = ""; renderOpeningBoard();
        await saveOpeningReview(current, true); return;
      }
      if (current.mode === "practice") { current.played = true; void loadOpeningBoard(current.index + 1); return; }
      if (!(await saveOpeningNote()) || openingBoard !== current) return;
      if (current.line.moves[current.index]?.uci === move) { void loadOpeningBoard(current.index + 1); return; }
      if (current.index < current.line.moves.length &&
          !window.confirm("Replace the remaining moves and their notes in this line?")) return;
      if (current.index >= 300) { $("#opening-board-status").textContent = "A line can contain at most 300 half-moves."; return; }
      try {
        current.loading = true; analysing = true;
        renderOpeningBoard();
        $("#opening-board-status").textContent = "Saving move…";
        const moves = current.line.moves.slice(0, current.index);
        const response = await request("/api/explore-position", {fen: STARTING_FEN, moves: [...moves.map((item) => item.uci), move]});
        const position = await response.json();
        const next = clone(state), line = next.openings.find((item) => item.id === openingId).lines.find((item) => item.id === current.line.id);
        line.moves = [...moves, {uci: move, san: position.san, marked: false}];
        line.text = line.moves.map((item) => item.san).join(" ");
        delete line.review;
        line.moveNotes = openingNotes(line).slice(0, current.index);
        line.notes = line.moveNotes.map((note) => note.replace(/[\r\n]+/g, " ")).join("\n");
        await persist(next);
        current.line = line; current.position = position; current.index++; current.selected = "";
        $("#opening-move-note").value = "";
        $("#opening-note-status").textContent = "";
        $("#opening-note-retry").hidden = true;
        $("#opening-board-status").classList.remove("error-text");
        $("#opening-board-status").textContent = position.result ? `Game over: ${position.result}. Move saved.` : `${position.turn} to move. Move saved.`;
        renderOpenings();
      } catch (error) {
        $("#opening-board-status").textContent = `Could not save move: ${error.message}`;
        $("#opening-board-status").classList.add("error-text");
      } finally {
        current.loading = false; analysing = false; renderOpeningBoard();
      }
    } else {
      current.selected = current.position.moves.some((move) => move.startsWith(square)) ? square : "";
      renderOpeningBoard();
      $(`#opening-board [data-square="${square}"]`)?.focus();
    }
  });
  $("#weekly-plan-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.currentTarget, button = event.submitter;
    try {
      const currentDay = today(), day = new Date(`${currentDay}T00:00:00Z`).getUTCDay();
      const week = addDays(currentDay, -((day + 6) % 7));
      if (form.dataset.week !== week) throw new Error("The week has changed. Reopen Home before saving this plan.");
      const plan = {};
      for (const [field, key] of [["reviews-done", "reviewsDone"], ["reviews-target", "reviewsTarget"],
        ["study-done", "studyDone"], ["study-target", "studyTarget"]]) {
        const value = readNumber($(`#weekly-${field}`), 0);
        if (value === null || value > 999) throw new Error("Enter whole numbers from 0 to 999.");
        plan[key] = value;
      }
      for (const [field, key, target] of [["reviews-stretch", "reviewsStretch", "reviewsTarget"],
        ["study-stretch", "studyStretch", "studyTarget"]]) {
        const value = readNumber($(`#weekly-${field}`), 0);
        if (value !== null && (value > 999 || value < plan[target])) throw new Error("Stretch targets must be at least the target and no more than 999.");
        plan[key] = value;
      }
      const next = clone(state);
      (next.weeklyPlans ||= {})[week] = plan;
      analysing = true; setBusy(button, true, "Saving…");
      await persist(next);
      renderHome();
      notify("Weekly plan saved.");
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; setBusy(button, false); }
  });
  for (const tab of document.querySelectorAll('[aria-label="App sections"] .tab')) tab.addEventListener("click", () => {
    if (analysing) return;
    if (tab.classList.contains("active") || !canLeaveGroup() || !canLeaveCycle()) return;
    renderTraining();
    for (const item of document.querySelectorAll('[aria-label="App sections"] .tab')) {
      item.classList.toggle("active", item === tab);
      item.setAttribute("aria-selected", item === tab ? "true" : "false");
    }
    for (const page of document.querySelectorAll(".page")) page.hidden = page.id !== tab.dataset.tab;
    if (tab.dataset.tab === "chess") renderChess();
  });
  for (const id of ["home", "tracker", "analysis", "journal", "openings", "settings"]) {
    $(`#${id}-workspace-button`).addEventListener("click", () => openWorkspace(id));
  }
  $("#home-brand").addEventListener("click", () => openWorkspace("home"));
  $("#motif-search").addEventListener("input", renderMotifAnalysis);
  for (const id of ["motif-cycle", "motif-sort"]) $(`#${id}`).addEventListener("change", renderMotifAnalysis);
  for (const button of document.querySelectorAll("[data-open-workspace]")) {
    button.addEventListener("click", () => {
      if (openWorkspace(button.dataset.openWorkspace) && button.dataset.openWorkspace === "tracker") setTacticsSection("woodpecker");
    });
  }
  $("#home-custom-open").addEventListener("click", () => {
    if (openWorkspace("tracker")) setTacticsSection("custom");
  });
  for (const button of document.querySelectorAll("[data-start-review]")) {
    button.addEventListener("click", () => {
      if (analysing) return;
      const custom = button.dataset.startReview === "custom", workspace = custom ? "tracker" : "openings";
      if ($(`#${workspace}-workspace`).hidden && !openWorkspace(workspace)) return;
      if (custom) {
        setTacticsSection("custom");
        if (tacticsSection !== "custom") return;
        const items = orderedCustomPuzzles().filter((item) => item.needsPractice);
        if (!items.length) { notify("No custom puzzles need practice."); return; }
        openCustomPractice(items[0], items.map((item) => item.id));
      } else {
        if (!canLeaveOpening()) return;
        const queue = openingReviewQueue();
        if (!queue.length) { notify("No opening lines are due for review."); return; }
        openOpeningReview(queue, 0);
      }
    });
  }
  for (const field of ["notes", "cue"]) {
    $(`#journal-${field}`).addEventListener("input", (event) => resizeJournalField(event.currentTarget));
  }
  window.addEventListener("resize", resizeJournalFields);
  $("#journal-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-journal-id]");
    if (!button || analysing || !canLeaveJournal()) return;
    selectedJournalId = button.dataset.journalId;
    journalView = "read";
    renderJournal();
    $("#journal-reading-title").focus();
  });
  $("#journal-new").addEventListener("click", () => {
    if (analysing || !canLeaveJournal()) return;
    selectedJournalId = "";
    journalView = "edit";
    renderJournal();
    $("#journal-title").focus();
  });
  $("#journal-back").addEventListener("click", () => {
    if (analysing || !canLeaveJournal()) return;
    selectedJournalId = "";
    journalView = "list";
    renderJournal();
    $("#journal-new").focus();
  });
  $("#journal-edit").addEventListener("click", () => {
    if (analysing || !selectedJournal()) return;
    journalView = "edit";
    renderJournal();
    $("#journal-title").focus();
  });
  $("#journal-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (analysing) return;
    const values = journalValues(), button = event.submitter;
    values.title = values.title.trim();
    values.sourceUrl = values.sourceUrl.trim();
    if (!values.title || !values.notes.trim()) { notify("Enter a title and study notes.", true); return; }
    if (!validSourceUrl(values.sourceUrl)) { notify("Enter an HTTP or HTTPS source URL.", true); return; }
    analysing = true;
    $("#journal-workspace").inert = true;
    setBusy(button, true, "Saving…");
    try {
      const next = clone(state), id = selectedJournalId || crypto.randomUUID();
      const existing = (next.journalNotes ||= []).find((note) => note.id === id);
      if (existing) Object.assign(existing, values);
      else next.journalNotes.unshift({id, ...values});
      await persist(next);
      selectedJournalId = id;
      journalView = "read";
      renderJournal();
      notify("Journal note saved.");
    } catch (error) { notify(error.message, true); }
    finally {
      analysing = false;
      $("#journal-workspace").inert = false;
      setBusy(button, false);
      if (journalView === "read") $("#journal-reading-title").focus();
    }
  });
  $("#journal-delete").addEventListener("click", async (event) => {
    const note = selectedJournal(), button = event.currentTarget;
    if (analysing || !note) return;
    const unsaved = dirtyJournal() ? "\nUnsaved changes to this note will also be lost." : "";
    if (!window.confirm(`Permanently delete "${note.title}"?\n\nIts links and observations in game reviews will also be deleted. Games and other notes will be kept.${unsaved}`)) return;
    analysing = true;
    $("#journal-workspace").inert = true;
    setBusy(button, true, "Deleting…");
    try {
      const next = clone(state);
      next.journalNotes = next.journalNotes.filter((item) => item.id !== note.id);
      for (const review of next.gameReviews || []) for (const move of review.moves) {
        if (move.studyLinks) move.studyLinks = move.studyLinks.filter((link) => link.noteId !== note.id);
      }
      for (const review of next.gameReviews || []) if (review.positionLinks) {
        for (const position of review.positionLinks) position.links = position.links.filter((link) => link.noteId !== note.id);
        review.positionLinks = review.positionLinks.filter((position) => position.links.length);
      }
      await persist(next);
      selectedJournalId = "";
      journalView = "list";
      renderJournal();
      notify("Journal note deleted.");
    } catch (error) { notify(error.message, true); }
    finally {
      analysing = false;
      $("#journal-workspace").inert = false;
      setBusy(button, false);
      button.disabled = !selectedJournal();
      if (journalView === "list") $("#journal-new").focus();
    }
  });
  $("#journal-history").addEventListener("click", (event) => {
    if (event.target.closest("[data-journal-link-game]")) {
      if (analysing || !canLeaveJournal()) return;
      const previousReview = selectedReviewId, previousNote = pendingJournalLinkId;
      pendingJournalLinkId = selectedJournalId;
      selectedReviewId = $("#journal-link-review")?.value || "";
      if (!openWorkspace("analysis")) {
        selectedReviewId = previousReview;
        pendingJournalLinkId = previousNote;
      } else if (!selectedReviewId) {
        $("#analysis-menu").open = true;
        notify("Choose or analyse a game, then select a position to link.");
      }
      return;
    }
    const button = event.target.closest("[data-review-id]");
    if (!button || analysing || !canLeaveJournal()) return;
    const target = button.hasAttribute("data-replay-index")
      ? {index: Number(button.dataset.replayIndex), fen: button.dataset.replayFen} : null;
    const previous = selectedReviewId;
    selectedReviewId = button.dataset.reviewId;
    if (!openWorkspace("analysis", target ? null : Number(button.dataset.positionIndex), target)) selectedReviewId = previous;
  });
  $("#analysis-select").addEventListener("change", (event) => {
    if (analysing || !canLeaveReview()) { event.target.value = selectedReviewId; return; }
    selectedReviewId = event.target.value; renderReviews(); focusAnalysisReview();
  });
  $("#review-opening-select").addEventListener("change", (event) => {
    reviewOpeningDraft = event.target.value ? {openingId: event.target.value, lineId: ""} : null;
    renderReviewOpening();
  });
  $("#review-opening-line").addEventListener("change", (event) => {
    if (reviewOpeningDraft) reviewOpeningDraft.lineId = event.target.value;
  });
  $("#review-opening-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (analysing || !selectedReview()) return;
    const form = event.currentTarget, button = event.submitter || form.querySelector('button[type="submit"]');
    try {
      analysing = true; form.inert = true; setBusy(button, true, "Saving…");
      const next = clone(state), review = next.gameReviews.find((item) => item.id === selectedReviewId);
      if (reviewOpeningDraft) review.openingLink = clone(reviewOpeningDraft);
      else delete review.openingLink;
      await persist(next);
      renderReviewOpening();
      if (gameReplay && $("#game-replay-board")) renderGameReplaySelection();
      notify("Opening link saved.");
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; form.inert = false; setBusy(button, false); }
  });
  $("#analysis-menu").addEventListener("toggle", fitAnalysisMenu);
  window.addEventListener("resize", fitAnalysisMenu);
  window.addEventListener("scroll", fitAnalysisMenu, {passive: true});
  document.addEventListener("pointerdown", (event) => {
    const menu = $("#analysis-menu");
    if (menu.open && !analysing && event.target instanceof Node && !menu.contains(event.target)) menu.open = false;
  });
  $("#recent-platform").addEventListener("change", (event) => {
    const platform = event.target.value;
    $("#recent-username").value = state.recentGames?.[platform]?.username || (platform === "chesscom" ? activeUser : "");
    $("#recent-status").textContent = "";
    renderRecentGames();
  });
  $("#recent-games-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (analysing) return;
    const platform = $("#recent-platform").value, user = $("#recent-username").value.trim().toLowerCase();
    const button = event.submitter;
    if (!["chesscom", "lichess"].includes(platform) || !USERNAME.test(user)) {
      $("#recent-status").textContent = "Enter a valid platform username.";
      return;
    }
    analysing = true;
    $("#game-analysis").inert = true;
    setBusy(button, true, "Refreshing…");
    try {
      const fetched = await fetchRecentGames(platform, user, (message) => { $("#recent-status").textContent = message; });
      const next = clone(state);
      (next.recentGames ||= {})[platform] = {username: user, games: fetched.games};
      await persist(next);
      renderRecentGames();
      $("#recent-status").textContent = `Loaded ${fetched.games.length} games for ${user}.${fetched.skipped ? ` ${fetched.skipped} unsupported or unavailable games skipped.` : ""}`;
    } catch (error) {
      $("#recent-status").textContent = `Could not load games: ${error.message}`;
    } finally {
      analysing = false;
      $("#game-analysis").inert = false;
      setBusy(button, false);
    }
  });
  $("#recent-game-rows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-recent-game]");
    if (!button || analysing) return;
    const platform = $("#recent-platform").value, game = state.recentGames?.[platform]?.games[Number(button.dataset.recentGame)];
    if (!game) { $("#recent-status").textContent = "Game not found. Refresh the list."; return; }
    const review = reviewForGame(platform, game);
    if (review) {
      if (review.id === selectedReviewId) { focusAnalysisReview(); return; }
      if (!canLeaveReview()) return;
      selectedReviewId = review.id;
      renderReviews();
      focusAnalysisReview();
    } else {
      analyseSelectedGame(game.pgn, game.color, button, {platform, id: game.id});
    }
  });
  $("#delete-review").addEventListener("click", async (event) => {
    const review = selectedReview(), button = event.currentTarget;
    if (analysing || !review) return;
    const unsaved = dirtyReview() ? "\nUnsaved review notes will also be lost." : "";
    if (!window.confirm(`Permanently delete the review of ${review.white} vs ${review.black} (${review.result}, ${review.color})?\nReview ID: ${review.id}\n\nThe game analysis, notes and journal links will be deleted.${unsaved} Journal notes, other reviews and training data will be kept. Export a backup first if needed.`)) return;
    analysing = true;
    setBusy(button, true, "Deleting…");
    $("#game-analysis").inert = true;
    try {
      const next = clone(state);
      next.gameReviews.splice(next.gameReviews.findIndex((item) => item.id === review.id), 1);
      await persist(next);
      selectedReviewId = "";
      renderReviews();
      notify("Game review deleted.");
      $("#analysis-menu").open = true;
    } catch (error) { notify(error.message, true); }
    finally {
      analysing = false;
      $("#game-analysis").inert = false;
      setBusy(button, false);
      button.disabled = !selectedReview();
      if (!selectedReview()) $("#analysis-menu summary").focus({preventScroll: true});
    }
  });
  $("#interface-theme").addEventListener("change", async (event) => {
    const group = event.currentTarget, theme = event.target.value;
    if (analysing) {
      selectInterfaceTheme(state.interfaceTheme ?? "light");
      notify("Wait for the current operation before changing the interface theme.", true);
      return;
    }
    if (!INTERFACE_THEMES.includes(theme)) { selectInterfaceTheme(state.interfaceTheme ?? "light"); notify("Invalid interface theme.", true); return; }
    const restoreFocus = group.contains(document.activeElement);
    analysing = true; group.disabled = true;
    try {
      const next = clone(state);
      next.interfaceTheme = theme;
      await persist(next);
      applyInterfaceTheme(theme);
    } catch (error) {
      selectInterfaceTheme(state.interfaceTheme ?? "light");
      notify(`Could not save interface theme: ${error.message}`, true);
    } finally {
      analysing = false; group.disabled = false;
      if (restoreFocus && document.activeElement === document.body && !$("#settings-workspace").hidden) {
        group.querySelector("input:checked").focus({preventScroll: true});
      }
    }
  });
  $("#analysis-settings-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (analysing) return;
    const input = $("#explorer-depth-setting"), depth = Number(input.value), button = event.submitter;
    if (!isInteger(depth, 1) || depth > MAX_EXPLORER_DEPTH) {
      notify(`Explorer depth must be an integer from 1 to ${MAX_EXPLORER_DEPTH}.`, true);
      return;
    }
    analysing = true;
    $("#delete-review").disabled = true;
    input.disabled = true; button.disabled = true;
    try {
      const next = clone(state);
      next.analysisSettings = {...next.analysisSettings, explorerDepth: depth};
      await persist(next);
      notify("Analysis settings saved.");
      if (explorer?.revealed) loadExplorerPosition(null, explorer.history, explorer.variation);
    } catch (error) {
      input.value = state.analysisSettings?.explorerDepth ?? DEFAULT_EXPLORER_DEPTH;
      notify(error.message, true);
    } finally {
      analysing = false;
      $("#delete-review").disabled = !selectedReview();
      input.disabled = false; button.disabled = false;
    }
  });
  $("#analysis-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    await analyseSelectedGame($("#analysis-pgn").value, $("#analysis-color").value, event.submitter);
  });
  $("#analysis-review").addEventListener("input", (event) => {
    const input = event.target.closest("textarea[data-field]");
    if (input && reviewDraft) reviewDraft[Number(input.dataset.index)][input.dataset.field] = input.value;
    const observation = event.target.closest('textarea[data-study-field="observation"]');
    if (observation && reviewDraft) {
      const link = (reviewDraft[reviewPositionIndex].studyLinks || []).find((item) => item.noteId === observation.dataset.noteId);
      if (link) link.observation = observation.value;
    }
  });
  $("#analysis-review").addEventListener("change", (event) => {
    if (event.target.id === "replay-engine-toggle") {
      replayEngineEnabled = event.target.checked;
      applyReplayEngine();
      const output = $("#game-replay-live");
      if (!replayEngineEnabled) {
        gameVariation?.analysisController?.abort();
        output.hidden = true; output.textContent = "";
      } else if (gameVariation?.position?.result) {
        output.hidden = false; output.textContent = "The game has ended; there is no position to analyse.";
      } else if (gameVariation?.position) {
        void analyseReplayPosition();
      } else {
        output.hidden = false;
        output.textContent = gameVariation?.loading ? "Loading position…" : "Position unavailable. Select a move to retry.";
      }
      return;
    }
    if (event.target.id === "replay-link-note") {
      $("#analysis-review [data-replay-link-add]").disabled = !event.target.value;
      return;
    }
    if (event.target.id === "game-line-cutoff" && gameReplay && !analysing) {
      const index = Number(event.target.value);
      if (Number.isInteger(index) && index >= 0 && index <= gameReplay.moves.length) {
        if (!canLeaveReplayLink()) { event.target.value = gameReplayIndex; return; }
        gameReplayIndex = index;
        renderGameReplaySelection();
        $("#game-line-cutoff")?.focus({preventScroll: true});
      }
      return;
    }
    const input = event.target.closest('select[data-study-field="outcome"]');
    if (input && reviewDraft && Object.hasOwn(STUDY_OUTCOMES, input.value)) {
      const link = (reviewDraft[reviewPositionIndex].studyLinks || []).find((item) => item.noteId === input.dataset.noteId);
      if (link) link.outcome = input.value;
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !$("#game-analysis").hidden && $("#analysis-menu").open && !document.querySelector("dialog[open]")) {
      $("#analysis-menu").open = false;
      $("#analysis-menu summary").focus();
      event.preventDefault();
      return;
    }
    if ($("#game-analysis").hidden || $("#analysis-menu").open || analysing || event.defaultPrevented ||
        event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing ||
        !["ArrowLeft", "ArrowRight"].includes(event.key) || document.querySelector("dialog[open]") ||
        (event.target instanceof Element && event.target.id !== "replay-engine-toggle" &&
          event.target.closest("input, textarea, select, [contenteditable]:not([contenteditable='false'])"))) return;
    const button = explorer
      ? $(`#position-explorer [data-explorer="${event.key === "ArrowLeft" ? "back" : "next"}"]`)
      : gameReplay && $("#game-replay")
        ? $(`#game-replay-${event.key === "ArrowLeft" ? "previous" : "next"}`) : null;
    if (!button) return;
    event.preventDefault();
    if (!button.disabled) button.click();
  });
  $("#analysis-review").addEventListener("click", async (event) => {
    if (analysing) return;
    if (event.target.closest("[data-snapshot-puzzle]")) {
      const position = gameVariation?.position || explorer?.position, review = selectedReview();
      if (!position || position.result || !review) { notify("Wait for a playable position before saving a puzzle.", true); return; }
      const game = `${review.white} vs ${review.black}`;
      // A tried line becomes the solution, so the puzzle starts where that line began.
      const tried = gameVariation ? gameVariation.history : explorer.history.slice(1);
      const fen = !tried.length ? position.fen : gameVariation ? gameVariation.rootFen : explorer.history[0].fen;
      const location = gameVariation ? $("#game-replay-current").textContent : `Study position ${reviewPositionIndex + 1}`;
      openCustomEditor({name: game.slice(0, 100), fen, source: `${game} · ${location}`.slice(0, 500), text: moveText(fen, tried)});
      return;
    }
    const addReplayLink = event.target.closest("[data-replay-link-add]");
    const removeReplayLink = event.target.closest("[data-replay-link-remove]");
    if ((addReplayLink || removeReplayLink) && gameReplay && !gameVariation?.history.length) {
      if (removeReplayLink && !canLeaveReplayLink()) return;
      const noteId = addReplayLink ? $("#replay-link-note").value : removeReplayLink.dataset.replayLinkRemove;
      const observation = addReplayLink ? $("#replay-link-observation").value : "";
      const move = gameReplay.moves[gameReplayIndex - 1];
      const fen = move ? move.fen : gameReplay.initialFen;
      const label = move ? `After ${move.moveNumber}${move.color === "black" ? "..." : "."} ${move.san}` : "Starting position";
      if (removeReplayLink && !window.confirm("Remove this journal link and its observation? The note and game will be kept.")) return;
      analysing = true;
      $("#analysis-review").inert = true;
      try {
        const next = clone(state), review = next.gameReviews.find((item) => item.id === selectedReviewId);
        if (!review || !next.journalNotes?.some((note) => note.id === noteId)) throw new Error("The game or journal note no longer exists.");
        const positions = review.positionLinks ||= [];
        let position = positions.find((item) => item.index === gameReplayIndex);
        if (position && position.fen !== fen) throw new Error("The saved link does not match this game position.");
        if (addReplayLink) {
          if (!position) { position = {index: gameReplayIndex, fen, label, links: []}; positions.push(position); }
          if (position.links.some((link) => link.noteId === noteId)) throw new Error("This note is already linked to this position.");
          position.links.push({noteId, outcome: "unsure", observation});
        } else {
          if (!position?.links.some((link) => link.noteId === noteId)) throw new Error("This journal link no longer exists.");
          position.links = position.links.filter((link) => link.noteId !== noteId);
          review.positionLinks = positions.filter((item) => item.links.length);
        }
        validateData(next);
        await persist(next);
        pendingJournalLinkId = "";
        renderReplayJournalLinks();
        notify(addReplayLink ? "Journal link saved." : "Journal link removed.");
      } catch (error) { notify(error.message, true); }
      finally { analysing = false; $("#analysis-review").inert = false; }
      return;
    }
    if (event.target.closest("[data-assess-game]")) {
      const review = selectedReview();
      await analyseSelectedGame(review.pgn, review.color, event.target.closest("[data-assess-game]"), null, review.id);
      return;
    }
    if (event.target.closest("[data-save-game-line]") && gameReplay) {
      const opening = (state.openings || []).find((item) => item.id === selectedReview().openingLink?.openingId);
      if (!opening || gameReplay.initialFen !== STARTING_FEN || !gameReplayIndex) return;
      const moves = gameReplay.moves.slice(0, gameReplayIndex);
      if (opening.lines.some((line) => line.moves.length === moves.length &&
          moves.every((move, index) => line.moves[index].uci === move.uci))) {
        notify("This game line is already saved.", true); return;
      }
      const last = moves.at(-1), label = `${last.moveNumber}${last.color === "black" ? "..." : "."} ${last.san}`;
      const name = window.prompt(`Name this game line through ${label}:`, `${selectedReview().white} vs ${selectedReview().black}`);
      if (name === null) return;
      if (!name.trim() || name.trim().length > 160) { notify("Enter a line name of at most 160 characters.", true); return; }
      try {
        analysing = true;
        const next = clone(state), target = next.openings.find((item) => item.id === opening.id);
        const lineMoves = moves.map((move) => ({uci: move.uci, san: move.san, marked: false}));
        target.lines.push({id: crypto.randomUUID(), name: name.trim(), source: "game",
          text: lineMoves.map((move) => move.san).join(" "), notes: "", moves: lineMoves});
        await persist(next);
        renderGameReplaySelection();
        notify("Game line saved under From games.");
      } catch (error) { notify(error.message, true); }
      finally { analysing = false; }
      return;
    }
    const variationAction = event.target.closest("[data-replay-variation]")?.dataset.replayVariation;
    if (variationAction && gameVariation) {
      loadReplayPosition(variationAction === "back" ? gameVariation.history.slice(0, -1) : []);
      return;
    }
    const replaySquare = event.target.closest("#game-replay-board [data-square]")?.dataset.square;
    if (replaySquare && gameVariation?.position) {
      const current = gameVariation;
      const candidates = current.position.moves.filter((move) => move.slice(0, 4) === current.selected + replaySquare);
      if (candidates.length) {
        if (!canLeaveReplayLink()) return;
        let move = candidates[0];
        if (candidates.length > 1) {
          const promotion = window.prompt("Promote to queen, rook, bishop, or knight (q, r, b, n):", "q");
          if (promotion === null) return;
          move = candidates.find((candidate) => candidate[4] === promotion.trim().toLowerCase());
          if (!move) { $("#game-replay-explore-status").textContent = "Choose q, r, b, or n for promotion."; return; }
        }
        loadReplayPosition([...current.history, {uci: move, san: ""}]);
      } else {
        current.selected = current.position.moves.some((move) => move.startsWith(replaySquare)) ? replaySquare : "";
        $("#game-replay-board").innerHTML = explorerBoard(current.position, selectedReview().color, current.selected, "");
        $(`#game-replay-board [data-square="${replaySquare}"]`).focus();
      }
      return;
    }
    const gameIndex = event.target.closest("[data-game-index]");
    if (gameIndex && gameReplay) {
      if (!canLeaveReplayLink()) return;
      gameReplayIndex = Number(gameIndex.dataset.gameIndex);
      renderGameReplaySelection();
      return;
    }
    const gameNavigation = event.target.closest("[data-game-navigation]")?.dataset.gameNavigation;
    if (gameNavigation && gameReplay) {
      if (!canLeaveReplayLink()) return;
      if (gameNavigation === "first") gameReplayIndex = 0;
      if (gameNavigation === "previous") gameReplayIndex = Math.max(0, gameReplayIndex - 1);
      if (gameNavigation === "next") gameReplayIndex = Math.min(gameReplay.moves.length, gameReplayIndex + 1);
      if (gameNavigation === "last") gameReplayIndex = gameReplay.moves.length;
      renderGameReplaySelection();
      return;
    }
    const openStudy = event.target.closest("[data-open-study]");
    if (openStudy) {
      if (!canLeaveReplayLink()) return;
      reviewPositionIndex = Number(openStudy.dataset.openStudy);
      renderReviewPosition();
      return;
    }
    if (event.target.closest("[data-return-game]")) {
      renderGameReplay(gameReplay ? null : reviewPositionIndex);
      return;
    }
    if (event.target.closest("[data-retry-game]")) {
      renderGameReplay();
      return;
    }
    if (event.target.closest("[data-study-add]")) {
      const id = $("#review-study-select").value, move = reviewDraft[reviewPositionIndex];
      if ((state.journalNotes || []).some((note) => note.id === id) &&
          !(move.studyLinks || []).some((link) => link.noteId === id)) {
        (move.studyLinks ||= []).push({noteId: id, outcome: "unsure", observation: ""});
        renderStudyLinks();
      }
      return;
    }
    const removeLink = event.target.closest("[data-study-remove]");
    if (removeLink) {
      const move = reviewDraft[reviewPositionIndex];
      const link = (move.studyLinks || []).find((item) => item.noteId === removeLink.dataset.studyRemove);
      if (link && (link.observation.trim() || link.outcome !== "unsure") &&
          !window.confirm("Remove this link and its observation? The journal note will be kept.")) return;
      move.studyLinks = (move.studyLinks || []).filter((link) => link.noteId !== removeLink.dataset.studyRemove);
      renderStudyLinks();
      return;
    }
    const questionAction = event.target.closest("[data-question]")?.dataset.question;
    if (questionAction) {
      const notes = event.target.closest(".review-notes"), questions = [...notes.querySelectorAll("[data-question-index]")];
      const current = questions.findIndex((question) => !question.hidden);
      const next = current + (questionAction === "next" ? 1 : -1);
      if (next < 0 || next >= questions.length) return;
      questions[current].hidden = true; questions[next].hidden = false;
      notes.querySelector(".review-question-count").textContent = `Question ${next + 1} of ${questions.length}`;
      notes.querySelector('[data-question="previous"]').disabled = next === 0;
      notes.querySelector('[data-question="next"]').disabled = next === questions.length - 1;
      questions[next].querySelector("textarea").focus();
      return;
    }
    const navigation = event.target.closest("[data-position]")?.dataset.position;
    if (navigation) {
      reviewPositionIndex += navigation === "next" ? 1 : -1;
      renderReviewPosition();
      return;
    }
    const panel = event.target.closest("#position-explorer");
    if (panel && explorer && event.target.id !== "save-review") {
      const action = event.target.closest("[data-explorer]")?.dataset.explorer;
      if (action === "reveal") {
        explorer.revealed = !explorer.revealed;
        panel.querySelector(".explorer-suggestions").hidden = !explorer.revealed;
        event.target.textContent = explorer.revealed ? "Hide suggestions" : "Reveal suggestions";
        loadExplorerPosition(null, explorer.history, explorer.variation);
        return;
      }
      if (action === "game") {
        const current = explorer, button = event.target, move = selectedReview().moves[current.index];
        current.gameController?.abort();
        const controller = new AbortController();
        current.gameController = controller;
        button.disabled = true;
        try {
          let game = current.gameLine;
          if (!game) {
            const response = await request("/api/game-continuation", {
              pgn: selectedReview().pgn, ply: move.ply, fen: move.fen,
            }, controller.signal);
            game = await response.json();
            current.gameLine = game;
            panel.querySelector(".game-continuation-line").textContent = game.line;
            panel.querySelector(".game-continuation-line").classList.remove("error-text");
          }
          if (explorer === current && !controller.signal.aborted && game.moves.length) {
            current.choice = "Original game";
            current.lineAnchor = 0;
            loadExplorerPosition(game.moves[0], current.history.slice(0, 1), game.moves.slice(1));
          }
        } catch (error) {
          if (error.name !== "AbortError" && explorer === current) explorerStatus(error.message, true);
        } finally {
          if (button.isConnected) button.disabled = false;
        }
        return;
      }
      if (action === "played-line" && explorer.position) {
        explorer.variation = JSON.parse(event.target.dataset.variation);
        explorer.choice = "Stockfish continuation for your move";
        explorer.lineAnchor = explorer.history.length - 1;
        explorer.selected = "";
        renderExplorerPosition();
        return;
      }
      if (action === "jump-line" && explorer.position) {
        const moves = JSON.parse(event.target.dataset.moves);
        const remaining = JSON.parse(event.target.dataset.remaining);
        const line = event.target.closest(".explorer-line");
        explorer.choice = line ? line.querySelector("strong").textContent : "Stockfish continuation for your move";
        explorer.lineAnchor = explorer.history.length - 1;
        loadExplorerPosition(null, [...explorer.history, ...moves], remaining);
        return;
      }
      if (action === "stop") {
        explorer.controller?.abort();
        if (explorer.position) renderExplorerPosition();
        if (!explorer.playedReady) panel.querySelector(".played-evaluation").textContent = "Your move was not evaluated. Restart analysis to compare.";
        if (!panel.querySelector(".played-change").hidden && panel.querySelector(".played-change").textContent.includes("Analysing")) {
          panel.querySelector(".played-change").textContent = "Evaluation change unavailable. Restart analysis to compare.";
        }
        panel.querySelector('[data-explorer="stop"]').disabled = true;
        explorerStatus("Engine stopped. Restart analysis to continue.");
        return;
      }
      if (action === "restart") {
        const history = explorer.history;
        loadExplorerPosition(null, history, explorer.variation);
        return;
      }
      if (action === "next" && explorer.variation.length) {
        loadExplorerPosition(explorer.variation[0], explorer.history, explorer.variation.slice(1));
        return;
      }
      if (action === "back" || action === "reset") {
        const history = action === "back" ? explorer.history.slice(0, -1) : explorer.history.slice(0, 1);
        const withinLine = action === "back" && explorer.lineAnchor !== null &&
          explorer.history.length - 1 > explorer.lineAnchor;
        const variation = withinLine ? [explorer.history[explorer.history.length - 1].uci, ...explorer.variation] : [];
        if (!withinLine) { explorer.choice = ""; explorer.lineAnchor = null; }
        loadExplorerPosition(null, history, variation);
        return;
      }
      const line = event.target.closest("[data-explorer-line]");
      if (line && explorer.position) {
        explorer.variation = JSON.parse(line.dataset.variation);
        explorer.choice = line.querySelector("strong").textContent;
        explorer.lineAnchor = explorer.history.length - 1;
        explorer.selected = "";
        renderExplorerPosition();
        return;
      }
      const square = event.target.closest("[data-square]")?.dataset.square;
      if (!square || !explorer.position) return;
      const candidates = explorer.position.moves.filter((move) => move.slice(0, 4) === explorer.selected + square);
      if (candidates.length) {
        let move = candidates[0];
        if (candidates.length > 1) {
          const promotion = window.prompt("Promote to queen, rook, bishop, or knight (q, r, b, n):", "q");
          if (promotion === null) return;
          move = candidates.find((candidate) => candidate[4] === promotion.trim().toLowerCase());
          if (!move) { explorerStatus("Choose q, r, b, or n for promotion.", true); return; }
        }
        explorer.choice = "";
        explorer.lineAnchor = null;
        loadExplorerPosition(move, explorer.history);
      } else {
        explorer.selected = explorer.position.moves.some((move) => move.startsWith(square)) ? square : "";
        renderExplorerPosition();
        panel.querySelector(`[data-square="${square}"]`).focus();
      }
      return;
    }
    if (event.target.id !== "save-review") return;
    const button = event.target;
    analysing = true;
    $("#delete-review").disabled = true;
    $("#analysis-select").disabled = true;
    $("#home-workspace-button").disabled = true;
    $("#tracker-workspace-button").disabled = true;
    $("#analysis-workspace-button").disabled = true;
    $("#journal-workspace-button").disabled = true;
    $("#openings-workspace-button").disabled = true;
    $("#settings-workspace-button").disabled = true;
    for (const input of $("#analysis-review").querySelectorAll("textarea")) input.readOnly = true;
    $("#review-study-links").inert = true;
    try {
      const next = clone(state), review = next.gameReviews.find((item) => item.id === selectedReviewId);
      for (let index = 0; index < reviewDraft.length; index++) {
        for (const field of ["whyPlayed", "whyBetter", "takeaways"]) {
          review.moves[index][field] = reviewDraft[index][field] ?? "";
        }
        if (reviewDraft[index].studyLinks !== undefined) review.moves[index].studyLinks = clone(reviewDraft[index].studyLinks);
      }
      button.dataset.label = button.textContent; setBusy(button, true, "Saving…");
      await persist(next); notify("Game review saved locally.");
    } catch (error) { notify(error.message, true); }
    finally {
      analysing = false;
      $("#delete-review").disabled = !selectedReview();
      $("#analysis-select").disabled = false;
      $("#home-workspace-button").disabled = false;
      $("#tracker-workspace-button").disabled = false;
      $("#analysis-workspace-button").disabled = false;
      $("#journal-workspace-button").disabled = false;
      $("#openings-workspace-button").disabled = false;
      $("#settings-workspace-button").disabled = false;
      for (const input of $("#analysis-review").querySelectorAll("textarea")) input.readOnly = false;
      $("#review-study-links").inert = false;
      if (button.isConnected) setBusy(button, false);
    }
  });
  $("#set-select").addEventListener("change", async (event) => {
    const select = event.target;
    if (!canLeaveGroup() || !canLeaveCycle()) { select.value = state.activeSetId; return; }
    try {
      const next = clone(state);
      next.activeSetId = select.value;
      select.disabled = true;
      await persist(next);
      cycleNo = 1; groupNo = 0; $("#cycle-select").value = "1";
      renderTraining(); renderChess();
    } catch (error) { select.value = state.activeSetId; notify(error.message, true); }
    finally { select.disabled = false; }
  });
  $("#delete-set").addEventListener("click", async (event) => {
    const button = event.currentTarget, select = $("#set-select");
    let deleting = false;
    try {
      if (state.sets.length <= 1) throw new Error("At least one set must remain.");
      if (select.disabled || select.value !== state.activeSetId) throw new Error("Wait for the selected set to finish loading.");
      if (timer) throw new Error("Stop the exercise timer before deleting a set.");
      if (dirtyExerciseRows() || dirtyCycle() || dirtyPuzzleInput() || dirtySolutionInput() || dirtyPuzzleScore()) throw new Error("Save or discard unsaved edits before deleting a set.");
      const set = selectedSet();
      const start = set.cycles.find((c) => c.cycle === 1)?.start || "not scheduled";
      const scored = set.exercises.filter((e) => e.score !== null).length;
      const timed = set.exercises.filter((e) => e.seconds !== null).length;
      if (!window.confirm(`Permanently delete "${set.name}"?\nSet ID: ${set.id}\nCycle 1 start: ${start}\n${scored} scored and ${timed} timed exercises across all cycles.\n\nAll seven cycles, exercise records and notes in this set will be deleted. Other sets and Chess.com data will be kept. Export a backup first if needed.`)) return;
      const next = clone(state);
      next.sets = next.sets.filter((item) => item.id !== set.id);
      next.activeSetId = next.sets[0].id;
      deleting = true; analysing = true; setBusy(button, true, "Deleting…"); $("#tracker-workspace").inert = true;
      await persist(next);
      cycleNo = 1; groupNo = 0; $("#cycle-select").value = "1";
      renderTraining(); renderChess(); notify(`Deleted set: ${set.name}.`);
    } catch (error) { notify(error.message, true); }
    finally {
      if (deleting) {
        analysing = false; $("#tracker-workspace").inert = false; setBusy(button, false);
        button.disabled = state.sets.length === 1;
      }
    }
  });
  $("#set-template").addEventListener("change", (event) => {
    const easy = event.target.value === "easy";
    $("#set-first").readOnly = easy;
    $("#set-last").readOnly = easy;
    if (easy) { $("#set-first").value = "1"; $("#set-last").value = "222"; }
  });
  $("#set-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter;
    try {
      if (!canLeaveGroup() || !canLeaveCycle()) return;
      const first = readNumber($("#set-first"), 1), last = readNumber($("#set-last"), 1);
      const target = readNumber($("#set-target"), 1), start = $("#set-start").value;
      if (first === null || last === null || first > last || last > 1128) {
        throw new Error("Choose an inclusive exercise range between 1 and 1128.");
      }
      if (!start || target === null || target > 366) throw new Error("Choose a start date and a target of 1 to 366 days.");
      const name = $("#set-name").value.trim() ||
        ($("#set-template").value === "easy" ? "Easy (1–222)" : `Exercises ${first}–${last}`);
      const set = makeSet(name, first, last, start, target);
      const next = clone(state);
      next.sets.push(set); next.activeSetId = set.id;
      setBusy(button, true, "Creating…"); await persist(next);
      cycleNo = 1; groupNo = 0; $("#cycle-select").value = "1";
      $("#set-name").value = "";
      renderTraining(); renderChess(); notify(`Created set: ${name}.`);
      void automaticChessRefresh();
    } catch (error) { notify(error.message, true); } finally { setBusy(button, false); }
  });
  $("#cycle-select").addEventListener("change", (event) => {
    if (!canLeaveGroup() || !canLeaveCycle()) { event.target.value = cycleNo; return; }
    cycleNo = Number(event.target.value); groupNo = 0; renderTraining(); renderChess();
  });
  $("#prev-group").addEventListener("click", () => { if (canLeaveGroup() && canLeaveCycle()) { groupNo--; renderTraining(); } });
  $("#next-group").addEventListener("click", () => { if (canLeaveGroup() && canLeaveCycle()) { groupNo++; renderTraining(); } });
  $("#group-select").addEventListener("change", (event) => {
    const next = Number(event.target.value), groups = Math.ceil(exercisesFor(cycleNo).length / GROUP_SIZE);
    if (!Number.isInteger(next) || next < 0 || next >= groups || !canLeaveGroup() || !canLeaveCycle()) {
      event.target.value = String(groupNo); return;
    }
    groupNo = next; renderTraining();
  });
  $("#exercise-rows").addEventListener("click", (event) => {
    const button = event.target.closest(".open-puzzle, .edit-puzzle");
    if (!button) return;
    const number = Number(button.closest("tr").dataset.position);
    const editing = button.classList.contains("edit-puzzle") || !selectedSet().puzzles?.[number];
    if (timer && editing) {
      notify("Stop the exercise timer before changing a puzzle position.", true); return;
    }
    openPuzzle(number, editing);
  });
  function dismissPuzzle() {
    if (analysing) return;
    if (timer) { notify("Stop the exercise timer before closing the puzzle.", true); return; }
    if (dirtyPuzzleInput() && !window.confirm("Discard the unsaved puzzle import?")) return;
    if ((dirtySolutionInput() || dirtyPuzzleScore()) && !window.confirm("Discard unsaved puzzle changes?")) return;
    closePuzzle();
  }
  $("#puzzle-close").addEventListener("click", dismissPuzzle);
  $("#puzzle-dialog").addEventListener("cancel", (event) => {
    event.preventDefault();
    dismissPuzzle();
  });
  $("#puzzle-timer").addEventListener("click", () => {
    if (puzzle) $(`#exercise-rows tr[data-position="${puzzle.number}"] .timer-button`).click();
  });
  $("#puzzle-solutions-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!puzzle || analysing || timer) { notify("Stop the timer before editing solutions.", true); return; }
    const current = puzzle, button = event.submitter;
    try {
      const text = $("#puzzle-lines").value.trim();
      analysing = true; setBusy(button, true, "Saving…");
      let lines = [];
      if (text) {
        const response = await request("/api/study-lines", {fen: current.history[0].fen, text, allowFirstMark: true});
        ({lines} = await response.json());
      }
      const next = clone(state);
      const checkmarks = selectedSet().solutions?.[current.number]?.checkmarks ?? 0;
      (selectedSet(next).solutions ||= {})[current.number] = {fen: current.history[0].fen, text, checkmarks, lines};
      await persist(next);
      $("#puzzle-lines").value = text;
      current.solutionDraft = text;
      renderPuzzle();
      notify("Solution saved for all cycles.");
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; setBusy(button, false); }
  });
  $("#puzzle-remove-solutions").addEventListener("click", async (event) => {
    if (!puzzle || analysing || timer) return;
    if (!window.confirm("Remove saved solution lines from all cycles? Results will be kept.")) return;
    const button = event.currentTarget;
    try {
      analysing = true; setBusy(button, true, "Removing…");
      const next = clone(state);
      delete selectedSet(next).solutions[puzzle.number];
      await persist(next);
      $("#puzzle-lines").value = "";
      puzzle.solutionDraft = "";
      renderPuzzle(); notify("Solution removed.");
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; setBusy(button, false); }
  });
  $("#puzzle-reveal").addEventListener("click", () => {
    if (!puzzle) return;
    const solution = selectedSet().solutions?.[puzzle.number];
    if (!solution?.lines.length) { notify("No solution lines saved for this exercise.", true); return; }
    if (timer) { updatePuzzleTimer(); if (timer) stopPuzzleTimer(); }
    const moves = puzzle.history.slice(1).map((item) => item.uci);
    // Judge only the first check, so replaying the shown solution does not turn it correct.
    if (!puzzle.checked && moves.length) {
      const correct = solution.lines.some((line) => line.every((move, i) => move.uci === moves[i]));
      const feedback = $("#puzzle-score-feedback");
      feedback.textContent = correct ? "Correct ✓" : "Wrong ✗";
      feedback.className = correct ? "correct" : "wrong";
    }
    puzzle.checked = puzzle.revealed = true;
    $("#puzzle-solution-reveal").textContent = solution.text;
    $("#puzzle-solution-reveal").hidden = false;
  });
  async function savePuzzleResult(event, advance) {
    if (!puzzle || analysing) return;
    const current = puzzle, button = event.currentTarget;
    try {
      if (timer) throw new Error("Stop the timer before saving.");
      if (current.loading) throw new Error("Wait for the move to finish loading before saving.");
      if (dirtySolutionInput() || dirtyPuzzleInput()) throw new Error("Save or discard the puzzle edits first.");
      if (dirtyCycle()) throw new Error("Save or discard cycle edits before continuing.");
      const otherEdits = [...$("#exercise-rows").querySelectorAll("tr")].filter((row) =>
        Number(row.dataset.position) !== current.number && dirtyExerciseRow(row));
      if (otherEdits.length) {
        const numbers = otherEdits.map((row) => row.dataset.position).join(", ");
        throw new Error(`Save edits for exercise${otherEdits.length === 1 ? "" : "s"} ${numbers} in the log before continuing.`);
      }
      const result = $("#puzzle-result").value;
      if (!result) throw new Error("Choose Solved or Not solved before saving.");
      const row = $(`#exercise-rows tr[data-position="${current.number}"]`), next = clone(state);
      const set = selectedSet(next), item = set.exercises.find((e) => e.cycle === cycleNo && e.position === current.number);
      if (row.querySelector(".custom-motif").value.trim() ||
          !sameMotifs(selectedMotifs(row), motifsFor(selectedSet(), current.number)) ||
          row.querySelector('[data-field="date"]').value !== item.date ||
          row.querySelector('[data-field="result"]').value !== resultValue(item)) {
        throw new Error("Save edits in the exercise log before continuing.");
      }
      item.date = today(); item.seconds = readNumber(row.querySelector('[data-field="seconds"]'), 0);
      setResult(item, result);
      const cycle = set.cycles.find((c) => c.cycle === cycleNo);
      const warning = updateAutomaticFinish(set, cycle);
      analysing = true; setBusy(button, true, "Saving…");
      await persist(next);
      current.scoreDraft = result;
      if (!advance) {
        renderTraining({keepPuzzle: true}); renderChess(); renderPuzzle();
        notify(`Exercise saved.${warning ? ` ${warning}` : ""}`);
        void automaticChessRefresh();
        return;
      }
      closePuzzle();
      const remaining = exercisesFor(cycleNo);
      const nextIndex = remaining.findIndex((exercise) => exercise.score === null);
      if (nextIndex >= 0) groupNo = Math.floor(nextIndex / GROUP_SIZE);
      renderTraining(); renderChess();
      if (nextIndex >= 0) {
        const number = remaining[nextIndex].position;
        openPuzzle(number, !selectedSet().puzzles?.[number]);
      } else notify(`Cycle complete.${warning ? ` ${warning}` : ""}`);
      void automaticChessRefresh();
    } catch (error) { notify(error.message, true); }
    finally { analysing = false; setBusy(button, false); }
  }
  $("#puzzle-save").addEventListener("click", (event) => { void savePuzzleResult(event, false); });
  $("#puzzle-save-next").addEventListener("click", (event) => { void savePuzzleResult(event, true); });
  $("#puzzle-panel").addEventListener("click", (event) => {
    if (!puzzle?.position || analysing) return;
    if (event.target.closest("#puzzle-analyse")) {
      if (puzzle.analysisActive) { hidePuzzleAnalysis(); return; }
      if (timer) {
        updatePuzzleTimer();
        if (timer) stopPuzzleTimer();
      }
      puzzle.analysisActive = true;
      puzzle.revealed = true;
      renderPuzzle();
      void analysePuzzlePosition();
      return;
    }
    if (event.target.closest("#puzzle-analysis-retry")) { void analysePuzzlePosition(); return; }
    const action = event.target.closest("[data-puzzle-action]")?.dataset.puzzleAction;
    if (action === "line") {
      const move = event.target.closest("[data-puzzle-action]").dataset.move;
      if (move) loadPuzzle(puzzle.history, move);
      return;
    }
    if (action === "jump-line") {
      const moves = JSON.parse(event.target.closest("[data-puzzle-action]").dataset.moves);
      if (moves.length) loadPuzzle(puzzle.history, moves);
      return;
    }
    if (action === "flip") {
      puzzle.color = puzzle.color === "white" ? "black" : "white";
      renderPuzzle(); return;
    }
    if (action === "back" || action === "reset") {
      const history = action === "back" ? puzzle.history.slice(0, -1) : puzzle.history.slice(0, 1);
      if (history.length) loadPuzzle(history);
      return;
    }
    const square = event.target.closest("#puzzle-board [data-square]")?.dataset.square;
    if (!square) return;
    const candidates = puzzle.position.moves.filter((move) => move.slice(0, 4) === puzzle.selected + square);
    if (candidates.length) {
      let move = candidates[0];
      if (candidates.length > 1) {
        const promotion = window.prompt("Promote to queen, rook, bishop, or knight (q, r, b, n):", "q");
        if (promotion === null) return;
        move = candidates.find((candidate) => candidate[4] === promotion.trim().toLowerCase());
        if (!move) {
          $("#puzzle-status").textContent = "Choose q, r, b, or n for promotion.";
          $("#puzzle-status").classList.add("error-text");
          return;
        }
      }
      if (timer) {
        updatePuzzleTimer();
        if (timer) stopPuzzleTimer();
      }
      loadPuzzle(puzzle.history, move);
    } else {
      puzzle.selected = puzzle.position.moves.some((move) => move.startsWith(square)) ? square : "";
      renderPuzzle();
      $(`#puzzle-board [data-square="${square}"]`).focus();
    }
  });
  $("#puzzle-import-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!puzzle || analysing) return;
    if (timer) { notify("Stop the exercise timer before changing a puzzle position.", true); return; }
    if (selectedSet().puzzles?.[puzzle.number] &&
        !window.confirm("Replace this position in all cycles of this set? Saved solution lines will be removed if the position changes.")) return;
    const button = event.submitter, current = puzzle;
    analysing = true; $("#tracker-workspace").inert = true;
    setBusy(button, true, "Saving…");
    try {
      const response = await request("/api/import-puzzle", {
        text: $("#puzzle-text").value, pgnPosition: $("#puzzle-pgn-position").value,
      });
      const position = await response.json(), next = clone(state);
      const positionChanged = selectedSet(next).puzzles?.[current.number] !== position.fen;
      if (positionChanged) {
        if (dirtySolutionInput() && !window.confirm("Discard the unsaved solution edits for the previous position?")) return;
        if (selectedSet(next).solutions) delete selectedSet(next).solutions[current.number];
      }
      (selectedSet(next).puzzles ||= {})[current.number] = position.fen;
      await persist(next);
      if (positionChanged) {
        $("#puzzle-lines").value = "";
        current.solutionDraft = "";
      }
      current.controller?.abort();
      current.position = position; current.color = position.turn === "Black" ? "black" : "white";
      current.solverColor = current.color;
      current.selected = ""; current.history = [{fen: position.fen, san: ""}];
      $("#puzzle-text").value = "";
      $("#puzzle-import").hidden = true;
      $("#puzzle-panel").classList.remove("editing");
      $("#puzzle-title").textContent = `Exercise ${current.number}`;
      const openButton = $(`#exercise-rows tr[data-position="${current.number}"] .open-puzzle`);
      openButton.textContent = "Open";
      openButton.setAttribute("aria-label", `Open puzzle ${current.number}`);
      openButton.parentElement.querySelector(".edit-puzzle").hidden = false;
      $("#puzzle-status").textContent = "Position saved. Check the board and side to move.";
      $("#puzzle-status").classList.remove("error-text");
      renderPuzzle();
    } catch (error) {
      $("#puzzle-status").textContent = error.message;
      $("#puzzle-status").classList.add("error-text");
    } finally {
      analysing = false; $("#tracker-workspace").inert = false; setBusy(button, false);
    }
  });
  $("#puzzle-remove").addEventListener("click", async (event) => {
    if (!puzzle || analysing) return;
    if (timer) { notify("Stop the exercise timer before changing a puzzle position.", true); return; }
    if (!window.confirm("Remove this position and any saved solution lines from all cycles of this set? Exercise records will be kept.")) return;
    const button = event.currentTarget, current = puzzle;
    analysing = true; $("#tracker-workspace").inert = true;
    button.dataset.label = button.textContent; setBusy(button, true, "Removing…");
    try {
      const next = clone(state);
      delete selectedSet(next).puzzles[current.number];
      if (selectedSet(next).solutions) delete selectedSet(next).solutions[current.number];
      await persist(next);
      current.controller?.abort();
      current.position = null; current.selected = ""; current.history = [];
      $("#puzzle-lines").value = "";
      current.solutionDraft = "";
      const openButton = $(`#exercise-rows tr[data-position="${current.number}"] .open-puzzle`);
      openButton.textContent = "Add";
      openButton.setAttribute("aria-label", `Add puzzle ${current.number}`);
      openButton.parentElement.querySelector(".edit-puzzle").hidden = true;
      $("#puzzle-import").hidden = false;
      $("#puzzle-panel").classList.add("editing");
      $("#puzzle-title").textContent = `Add position · Exercise ${current.number}`;
      $("#puzzle-status").textContent = "Position removed.";
      $("#puzzle-status").classList.remove("error-text");
      renderPuzzle();
    } catch (error) {
      $("#puzzle-status").textContent = error.message;
      $("#puzzle-status").classList.add("error-text");
    } finally {
      analysing = false; $("#tracker-workspace").inert = false; setBusy(button, false);
    }
  });
  async function saveRowMotifs(row) {
    const position = Number(row.dataset.position), motifs = selectedMotifs(row);
    const status = row.querySelector(".motif-save-status"), retry = row.querySelector(".retry-motifs");
    const focused = document.activeElement;
    analysing = true; $("#tracker-workspace").inert = true;
    status.textContent = "Saving motifs…"; retry.hidden = true;
    try {
      const next = clone(state), set = selectedSet(next);
      (set.motifs ||= {})[position] = motifs;
      await persist(next);
      for (const options of $("#exercise-rows").querySelectorAll(".motif-options")) {
        for (const motif of motifs) {
          if ([...options.querySelectorAll("input")].some((input) => input.value.toLowerCase() === motif.toLowerCase())) continue;
          const label = document.createElement("label"), checkbox = document.createElement("input");
          checkbox.type = "checkbox"; checkbox.value = motif;
          label.append(checkbox, document.createTextNode(motif)); options.append(label);
        }
      }
      status.textContent = "Motifs saved.";
      if ($("#notice").textContent.startsWith(`Could not save motifs for exercise ${position}:`)) $("#notice").hidden = true;
    } catch (error) {
      status.textContent = `Could not save motifs: ${error.message}`;
      retry.hidden = false;
      notify(`Could not save motifs for exercise ${position}: ${error.message}. Retry saving motifs or save exercises.`, true);
    } finally {
      analysing = false; $("#tracker-workspace").inert = false;
      if (focused?.isConnected && !focused.hidden) focused.focus({preventScroll: true});
    }
  }
  const repositionMotifMenu = (event) => {
    const menu = document.querySelector(".motif-menu:popover-open");
    if (!menu || (event && menu.contains(event.target))) return;
    const trigger = menu.closest(".motif-picker").querySelector(".motif-trigger");
    const rect = trigger.getBoundingClientRect(), container = trigger.closest(".table-wrap").getBoundingClientRect();
    if (rect.right <= container.left || rect.left >= container.right ||
        rect.bottom <= 0 || rect.top >= window.innerHeight) {
      menu.hidePopover();
      return;
    }
    positionMotifMenu(menu);
  };
  document.addEventListener("scroll", repositionMotifMenu, true);
  window.addEventListener("resize", () => repositionMotifMenu());
  $("#exercise-rows").addEventListener("change", (event) => {
    const input = event.target;
    if (input.matches('.motif-options input[type="checkbox"]')) void saveRowMotifs(input.closest("tr"));
  });
  $("#exercise-rows").addEventListener("click", (event) => {
    const retry = event.target.closest(".retry-motifs");
    if (retry) { void saveRowMotifs(retry.closest("tr")); return; }
    const button = event.target.closest(".add-motif");
    if (!button) return;
    const row = button.closest("tr"), input = row.querySelector(".custom-motif"), value = input.value.trim();
    if (!value) { notify("Enter a custom motif before adding it.", true); return; }
    const options = row.querySelector(".motif-options");
    let checkbox = [...options.querySelectorAll("input")].find((item) => item.value.toLowerCase() === value.toLowerCase());
    if (!checkbox) {
      const label = document.createElement("label");
      checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.value = value;
      label.append(checkbox, document.createTextNode(value)); options.append(label);
    }
    checkbox.checked = true;
    input.value = "";
    void saveRowMotifs(row);
  });
  $("#exercise-rows").addEventListener("click", (event) => {
    const button = event.target.closest(".timer-button");
    if (!button) return;
    const number = Number(button.closest("tr").dataset.position);
    const input = button.closest("tr").querySelector('[data-field="seconds"]');
    if (timer && timer.button !== button) { notify("Stop the current exercise timer first.", true); return; }
    if (timer) {
      updatePuzzleTimer();
      if (timer) stopPuzzleTimer();
      return;
    }
    if ((puzzle && puzzle.number !== number) || (!puzzle && selectedSet().puzzles?.[number])) {
      openPuzzle(number);
      if (puzzle?.number !== number) return;
    }
    try {
      const startValue = readNumber(input, 0) ?? 0;
      const minutes = readNumber($("#puzzle-limit"), 1);
      if (minutes === null || !Number.isSafeInteger(minutes * 60)) throw new Error("Enter a puzzle limit in whole minutes of at least 1.");
      const limit = minutes * 60;
      if (startValue >= limit) throw new Error("Solve time has reached the puzzle limit. Clear solve seconds for a new attempt or increase the limit.");
      if (puzzle?.number === number && puzzle.analysisActive) hidePuzzleAnalysis();
      timer = {button, input, display: button.closest("tr").querySelector(".timer-remaining"),
        started: performance.now(), startValue, limit, interval: setInterval(updatePuzzleTimer, 250)};
      $("#puzzle-notice").hidden = true;
      input.readOnly = true;
      $("#puzzle-limit").disabled = true;
      button.textContent = "Stop";
      button.setAttribute("aria-label", `Stop timer for exercise ${button.closest("tr").dataset.position}`);
      if (puzzle && puzzle.number === Number(button.closest("tr").dataset.position)) $("#puzzle-timer").textContent = "Stop";
      schedulePuzzleAlarm(timer);
      updatePuzzleTimer();
    } catch (error) { notify(error.message, true); }
  });
  $("#cycle-start").addEventListener("input", renderPlannedFinish);
  $("#cycle-target").addEventListener("input", renderPlannedFinish);
  $("#cycle-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter;
    try {
      if (!canLeaveGroup()) return;
      const next = clone(state), set = selectedSet(next), cycle = set.cycles.find((c) => c.cycle === cycleNo);
      cycle.start = $("#cycle-start").value;
      const finish = $("#cycle-finish").value;
      if (finish !== cycle.finish) cycle.finishAuto = false;
      cycle.finish = finish;
      cycle.targetDays = readNumber($("#cycle-target"), 1);
      if (cycle.finish && (!cycle.start || cycle.finish < cycle.start)) throw new Error("Finish must be on or after the start date.");
      const warning = updateAutomaticFinish(set, cycle);
      setBusy(button, true, "Saving…"); await persist(next); renderTraining(); renderChess(); notify(`Cycle saved.${warning ? ` ${warning}` : ""}`);
      void automaticChessRefresh();
    } catch (error) { notify(error.message, true); } finally { setBusy(button, false); }
  });
  $("#plan-dates").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    try {
      if (dirtyCycle()) throw new Error("Save cycle details before planning exercise dates.");
      if (!canLeaveGroup()) return;
      const cycle = chosenCycle(), target = targetFor(cycle);
      if (!cycle.start || !target) throw new Error("Enter a cycle start date and target before planning.");
      if (!window.confirm("Replace planned dates for unscored exercises in this cycle? Scored exercise dates will be kept.")) return;
      const next = clone(state);
      const items = selectedSet(next).exercises.filter((e) => e.cycle === cycleNo).sort((a, b) => a.position - b.position);
      const perDay = Math.ceil(items.length / target);
      items.forEach((item, index) => { if (item.score === null) item.date = addDays(cycle.start, Math.floor(index / perDay)); });
      setBusy(button, true, "Planning…"); await persist(next); renderTraining(); notify("Exercise dates planned.");
    } catch (error) { notify(error.message, true); } finally { setBusy(button, false); }
  });
  $("#save-exercises").addEventListener("click", async (event) => {
    const button = event.currentTarget;
    try {
      if (timer) throw new Error("Stop the exercise timer before saving.");
      if (dirtyPuzzleInput() || dirtySolutionInput() || dirtyPuzzleScore()) throw new Error("Save or discard puzzle changes before saving exercises.");
      if (!canLeaveCycle()) return;
      const next = clone(state);
      for (const row of $("#exercise-rows").querySelectorAll("tr")) {
        const item = selectedSet(next).exercises.find((e) => e.cycle === cycleNo && e.position === Number(row.dataset.position));
        item.date = row.querySelector('[data-field="date"]').value;
        item.seconds = readNumber(row.querySelector('[data-field="seconds"]'), 0);
        setResult(item, row.querySelector('[data-field="result"]').value);
        if (row.querySelector(".custom-motif").value.trim()) throw new Error(`Exercise ${item.position}: add or clear the custom motif before saving.`);
        const motifs = selectedMotifs(row);
        const set = selectedSet(next);
        if (!sameMotifs(motifs, motifsFor(set, item.position))) {
          set.motifs ||= {};
          set.motifs[item.position] = motifs;
        }
        if (item.score !== null && !item.date) throw new Error(`Exercise ${item.position}: a scored exercise needs its actual date.`);
      }
      const set = selectedSet(next), cycle = set.cycles.find((c) => c.cycle === cycleNo);
      const warning = updateAutomaticFinish(set, cycle);
      setBusy(button, true, "Saving…"); await persist(next); renderTraining(); renderChess(); notify(`Exercises saved locally.${warning ? ` ${warning}` : ""}`);
      void automaticChessRefresh();
    } catch (error) { notify(error.message, true); } finally { setBusy(button, false); }
  });
  $("#chess-connect-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = event.submitter, user = $("#username").value.trim().toLowerCase();
    if (loading) return;
    try {
      if (!USERNAME.test(user)) throw new Error("Enter a valid Chess.com username.");
      loading = true; setBusy(button, true, "Connecting…");
      const next = clone(state);
      next.activeUser = user;
      next.profiles[user] = {...(next.profiles[user] || {games: [], ratings: []}), autoRefresh: true, refreshRequested: true};
      await persist(next);
      activeUser = user;
      autoRefreshFailure = "";
      renderChess();
      $("#auto-refresh-status").textContent = "";
      $("#retry-refresh").hidden = true;
    } catch (error) { notify(error.message, true); return; }
    finally { loading = false; setBusy(button, false); }
    void automaticChessRefresh(true);
  });
  $("#retry-refresh").addEventListener("click", () => { void automaticChessRefresh(true); });
  $("#backup-button").addEventListener("click", () => {
    if (timer || analysing || dirtyReview() || dirtyJournal() || dirtyExerciseRows() || dirtyCycle() || dirtyPuzzleInput() || dirtySolutionInput() || dirtyPuzzleScore() || dirtyOpening()) { notify("Save your changes and stop any timer before exporting.", true); return; }
    download(new Blob([JSON.stringify(state, null, 2)], {type: "application/json"}), exportFilename("backup", "json"));
  });
  $("#restore-button").addEventListener("click", () => $("#backup-file").click());
  $("#backup-file").addEventListener("change", async (event) => {
    const input = event.currentTarget, file = input.files[0], button = $("#restore-button");
    if (!file) return;
    try {
      if (loading) { notify("Wait for the Chess.com refresh before restoring.", true); return; }
      if (!canLeaveGroup() || !canLeaveCycle() || !canLeaveReview() || !canLeaveJournal() || !canLeaveOpening()) return;
      if (!window.confirm("Restoring replaces all current app data. Continue?")) return;
      setBusy(button, true, "Restoring…");
      const next = migrateData(JSON.parse(await file.text()));
      validateData(next); await persist(next); applyInterfaceTheme(state.interfaceTheme ?? "light"); cycleNo = 1; groupNo = 0; $("#cycle-select").value = "1";
      activeUser = state.activeUser || Object.keys(state.profiles)[0] || ""; $("#username").value = activeUser;
      $("#recent-username").value = state.recentGames?.[$("#recent-platform").value]?.username || activeUser;
      selectedReviewId = ""; selectedJournalId = ""; journalView = "list"; openingId = ""; openingBoard = null;
      $("#opening-board-section").hidden = true; $("#opening-line-form").hidden = true; $("#opening-create-menu").open = false;
      $("#opening-name").value = ""; resetOpeningLineForm(); renderOpenings();
      closeCustomPractice(); renderCustomPuzzles(); renderJournal(); renderReviews(); renderTraining(); renderChess(); notify("Backup restored.");
      autoRefreshFailure = ""; void automaticChessRefresh();
    } catch (error) { notify(error.message, true); } finally { input.value = ""; setBusy(button, false); }
  });
}

async function main() {
  try {
    const response = await request("/api/data");
    const responseData = await response.json();
    const data = responseData.data;
    revision = responseData.revision;
    state = data ? migrateData(data) : emptyData();
    validateData(state);
    applyInterfaceTheme(state.interfaceTheme ?? "light");
    for (const cycle of [...selectedSet().cycles].sort((a, b) => a.cycle - b.cycle)) {
      const items = exercisesFor(cycle.cycle);
      if (!items.length) continue;
      cycleNo = cycle.cycle;
      const incomplete = items.findIndex((item) => item.score === null);
      groupNo = Math.floor((incomplete < 0 ? items.length - 1 : incomplete) / GROUP_SIZE);
      if (incomplete >= 0) break;
    }
    $("#cycle-select").innerHTML = selectedSet().cycles.map((c) => `<option value="${c.cycle}">Cycle ${c.cycle}</option>`).join("");
    $("#cycle-select").value = String(cycleNo);
    activeUser = state.activeUser || Object.keys(state.profiles)[0] || "";
    $("#username").value = activeUser;
    $("#recent-username").value = state.recentGames?.chesscom?.username || activeUser;
    $("#set-start").value = addDays(today(), 1);
    registerEvents(); renderTraining(); renderChess(); renderReviews(); renderJournal(); renderHome();
    const workspace = sessionStorage.getItem("workspace");
    if (["tracker", "analysis", "journal", "openings", "settings"].includes(workspace)) openWorkspace(workspace);
    if (!data || data.version === 1) {
      await persist(state);
      notify(data ? "Your existing training records were preserved in the original set." : "New tracker ready. Enter your training directly in the app.");
    }
    void automaticChessRefresh();
    const refresh = () => {
      if (!$("#openings-workspace").hidden && openingReviewDay !== localToday()) renderOpenings();
      void automaticChessRefresh();
    };
    setInterval(refresh, 60000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  } catch (error) { notify(`Unable to start: ${error.message}`, true); }
}
main();
window.addEventListener("beforeunload", (event) => {
  if (timer || analysing || (state && (dirtyCustomDraft() || dirtyReview() || dirtyJournal() || dirtyExerciseRows() || dirtyCycle() || dirtyPuzzleInput() || dirtySolutionInput() || dirtyPuzzleScore() || dirtyOpening() || (!$("#home-workspace").hidden && dirtyWeeklyPlan())))) { event.preventDefault(); event.returnValue = ""; }
});
