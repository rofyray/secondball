"use strict";
(() => {
  const {meta, rows, chunks, results} = JSON.parse(document.getElementById("report-data").textContent);
  const byId = id => document.getElementById(id);
  const text = (id, value) => { byId(id).textContent = value; };
  const note = (id, value) => { text(id, value || ""); byId(id).hidden = !value; };
  const number = value => value === null || value === "" || value === undefined ? NaN : Number(value);
  const percent = value => Number.isFinite(number(value)) ? (100 * number(value)).toFixed(1) + "%" : "Unavailable";
  const score = value => Number.isFinite(number(value)) ? number(value).toFixed(5) : "Unavailable";
  const signed = value => Number.isFinite(number(value)) ? (number(value) > 0 ? "+" : "") + score(value) : "Unavailable";
  const clock = seconds => {
    const ticks = Math.round(Math.max(0, Number(seconds)) * 10);
    return String(Math.floor(ticks / 600)).padStart(2, "0") + ":" + String(Math.floor(ticks / 10) % 60).padStart(2, "0") + "." + ticks % 10;
  };
  const reasons = {
    gap: "Tracking is missing inside the five-second window.", dead_ball: "Play stopped before the outcome was clear.",
    period_end: "The period ended before the outcome was clear.", unknown_possession: "Team possession is unclear inside the five-second window.",
    missing_ball: "Ball position is missing at the loss.", unverified_orientation: "Pitch orientation could not be verified.",
    insufficient_input: "The cutoff has insufficient tracking for this model.", no_prediction: "This match has no out-of-sample forecast.",
    missing_camera: "Camera coverage unavailable", invalid_camera: "Camera coverage unavailable", missing_outcome: "Outcome unknown.",
  };
  const reason = code => reasons[code] || String(code || "").replaceAll("_", " ");
  const blank = {home:"", away:"", names:{}, length:105, width:68, hz:10};
  const matches = meta.matches || {};
  const team = (match,id) => match?.names?.[id] || String(id ?? "Unknown team");
  const fixture = m => team(m,m.home) + " vs " + team(m,m.away);
  const perMatch = new Map();
  for (const r of rows) {
    const key = String(r.match_id);
    if (!perMatch.has(key)) perMatch.set(key, []);
    perMatch.get(key).push(r);
  }
  const option = (value,label) => new Option(label,value);
  const session = {match:blank, rows:[], row:null, frames:new Map(), cursor:0, timer:null, generation:0, load:"ready"};
  const kinds = {
    synthetic:["Synthetic example","These positions and outcomes come from an invented match sequence. Use the example to try the replay."],
    development:["Development matches","Each forecast shown here comes from a model fitted on other matches."],
    final:["Final comparison","The model settings were frozen before these matches were scored."],
  };
  const [scope,scopeNote] = kinds[meta.kind] || ["Match results",""];
  text("scope",scope); text("scope-note",scopeNote); text("results-scope",scope);
  const frameRange = () => Math.max(0, Number(session.row.endpoint_frame) - Number(session.row.t0_frame));
  function stop() {
    if (session.timer !== null) window.clearInterval(session.timer);
    session.timer = null;
    text("play","Play replay");
  }

  // A classic sibling script works from file:// without a file server or CORS.
  // Keep a single loaded chunk. A fast match change can leave an obsolete load in flight.
  let cache = {index:null, frames:{}};
  const pending = new Map();
  window.SecondBallFrames = (index,frames) => {
    cache = {index,frames};
    pending.get(index)?.resolve(frames);
  };
  function loadChunk(index) {
    if (index === undefined) return Promise.resolve({});
    if (cache.index === index) return Promise.resolve(cache.frames);
    if (pending.has(index)) return pending.get(index).promise;
    let resolve, reject;
    const promise = new Promise((ok,fail) => {resolve=ok; reject=fail;});
    pending.set(index,{promise,resolve});
    const script = document.createElement("script");
    script.src = "replay-data/frames-" + index + ".js";
    script.onload = () => { pending.delete(index); script.remove(); };
    script.onerror = () => { pending.delete(index); script.remove(); reject(new Error("missing replay chunk")); };
    document.head.append(script);
    return promise;
  }
  function deltaText(r) {
    const delta = number(r.delta_pp);
    if (!Number.isFinite(delta)) return "Unavailable";
    if (delta === 0) return "Same forecast";
    const direction = delta > 0 ? "higher" : "lower";
    if (Math.abs(delta) < 0.1) return "Less than 0.1 percentage points " + direction;
    return Math.abs(delta).toFixed(1) + " percentage points " + direction;
  }
  function outcome(r, m) {
    if (number(r.outcome) === 1) {
      const elapsed = (Number(r.regain_frame) - Number(r.t0_frame)) / m.hz;
      return team(m,r.loss_team_id) + " won the ball back after " + elapsed.toFixed(1) + " seconds.";
    }
    if (number(r.outcome) === 0) return team(m,r.loss_team_id) + " went five seconds without regaining possession.";
    return "Outcome unknown. " + reason(r.outcome_reason);
  }
  function showMatch(matchId, desiredTurn) {
    stop();
    byId("match").value = String(matchId);
    const m = matches[matchId] || {...blank,home:matchId};
    session.match = m; session.rows = perMatch.get(String(matchId)) || [];
    const choices = session.rows.map(r => option(r.turnover_id,"Period " + r.period + " " + clock(r.t0_seconds) + " (" + team(m,r.loss_team_id) + " lost possession)"));
    byId("turn").replaceChildren(...choices);
    byId("turn").disabled = !choices.length;
    if (desiredTurn && session.rows.some(r=>r.turnover_id===desiredTurn)) byId("turn").value = desiredTurn;
    showTurn();
  }
  async function showTurn() {
    const generation = ++session.generation;
    const index = byId("turn").selectedIndex;
    const r = session.rows[index], m = session.match;
    stop();
    session.row = r;
    byId("prev-turn").disabled = index <= 0;
    byId("next-turn").disabled = index < 0 || index >= session.rows.length - 1;
    byId("episode").hidden = !r;
    note("empty", r ? "" : "No verified live-ball turnovers in this match. Review the possession and frame checks under Run details.");
    if (!r) return;
    text("question", team(m,r.loss_team_id) + " lost the ball to " + team(m,r.gain_team_id) + ". What was the chance of winning it back within five seconds?");
    text("change",deltaText(r)); text("p-detected",percent(r.p_detected)); text("p-augmented",percent(r.p_augmented));
    text("n-detected",r.n_detected ?? "Unavailable"); text("n-estimated",r.n_estimated ?? "Unavailable");
    text("home-name",team(m,m.home)); text("away-name",team(m,m.away)); text("outcome",outcome(r,m));
    const notices = [];
    if (number(r.n_estimated) === 0) notices.push("No usable estimated positions at the loss.");
    if (!Number.isFinite(number(r.p_detected)) || !Number.isFinite(number(r.p_augmented))) notices.push("Forecast unavailable. " + reason(r.forecast_reason || "no_prediction"));
    note("episode-note",notices.join(" "));
    const summary = fixture(m) + ", period " + r.period + ", " + clock(r.t0_seconds) + ". " + team(m,r.loss_team_id) + " lost possession. Detected players: " + r.n_detected + ". Estimated players: " + r.n_estimated + ". Chance of a regain with detected players: " + percent(r.p_detected) + ". With estimates: " + percent(r.p_augmented) + ". " + outcome(r,m);
    text("summary",summary);
    session.frames = new Map(); session.cursor = 0; session.load = "loading";
    drawFrame();
    try {
      const block = await loadChunk(chunks[r.turnover_id]);
      if (generation !== session.generation) return;
      session.frames = new Map((block[r.turnover_id] || []).map(f => [Number(f.frame), f]));
      session.load = "ready";
    } catch {
      if (generation !== session.generation) return;
      session.load = "failed";
    }
    drawFrame();
  }
  function paint(canvas, augmented, frame) {
    const m = session.match, r = session.row, rect = canvas.getBoundingClientRect();
    if (!rect.width || !r) return;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    const w = Math.round(rect.width*dpr), h = Math.round(rect.height*dpr);
    if (canvas.width !== w) canvas.width = w;
    if (canvas.height !== h) canvas.height = h;
    const ctx = canvas.getContext("2d");
    const length = Number(m.length), width = Number(m.width);
    const scale = Math.min((w-28*dpr)/length,(h-25*dpr)/width);
    if (scale <= 0) return;
    const left=-length/2, right=length/2, top=-width/2, bottom=width/2;
    ctx.setTransform(1,0,0,1,0,0); ctx.clearRect(0,0,w,h);
    ctx.setTransform(scale,0,0,scale,w/2,h/2);
    ctx.fillStyle="#306345";ctx.fillRect(left,top,length,width);
    for (let stripe=0;stripe<10;stripe+=2) {
      ctx.fillStyle="#356d4c";ctx.fillRect(left+stripe*length/10,top,length/10,width);
    }
    // Project native centred XY to the screen, with positive Y towards the top.
    ctx.save();ctx.beginPath();ctx.rect(left,top,length,width);ctx.clip();
    if (frame?.polygon?.length>=3) {
      ctx.beginPath();frame.polygon.forEach(([x,y],i)=>i?ctx.lineTo(x,-y):ctx.moveTo(x,-y));
      ctx.closePath();ctx.fillStyle="rgba(216,238,184,.12)";ctx.fill();
      ctx.strokeStyle="rgba(227,244,209,.75)";ctx.lineWidth=.23;ctx.setLineDash([1,1]);ctx.stroke();ctx.setLineDash([]);
    }
    ctx.strokeStyle="rgba(221,237,213,.84)";ctx.lineWidth=.24;
    ctx.strokeRect(left+.12,top+.12,length-.24,width-.24);
    ctx.beginPath();ctx.moveTo(0,top);ctx.lineTo(0,bottom);ctx.stroke();
    ctx.beginPath();ctx.arc(0,0,9.15,0,2*Math.PI);ctx.stroke();
    for (const side of [-1,1]) {
      const end=side*length/2;
      for (const [depth,span] of [[16.5,40.32],[5.5,18.32]]) ctx.strokeRect(end,-span/2,-side*depth,span);
      ctx.beginPath();ctx.arc(end-side*11,0,.3,0,2*Math.PI);ctx.fillStyle="#c9d9c1";ctx.fill();
    }
    ctx.beginPath();ctx.arc(0,0,.32,0,2*Math.PI);ctx.fill();
    for (const [,id,x,y,detected] of frame?.players || []) {
      if (!Number.isFinite(x) || !Number.isFinite(y) || (detected !== true && !(augmented && detected === false))) continue;
      const home=String(id)===String(m.home), away=String(id)===String(m.away);
      const color=home?"#d9f288":away?"#ffc994":"#eee";
      ctx.beginPath();ctx.arc(x,-y,1.13,0,2*Math.PI);
      ctx.fillStyle=detected?color:"#254636";ctx.fill();ctx.lineWidth=detected ? .22 : .38;ctx.strokeStyle=detected?"#18382a":color;ctx.stroke();
      ctx.fillStyle=detected?"#243b2a":color;
      if (home) {ctx.beginPath();ctx.arc(x,-y,.27,0,2*Math.PI);ctx.fill();}
      else if (away) ctx.fillRect(x-.15,-y-.47,.3,.94);
    }
    if (frame?.ball?.every(Number.isFinite)) {
      ctx.beginPath();ctx.arc(frame.ball[0],-frame.ball[1],.74,0,2*Math.PI);ctx.fillStyle="white";ctx.fill();ctx.lineWidth=.29;ctx.strokeStyle="#132319";ctx.stroke();
    }
    ctx.restore();
    canvas.setAttribute("aria-label",(augmented?"Detected and estimated players at ":"Detected players at ")+clock(r.t0_seconds+session.cursor/m.hz));
    canvas.dataset.frame=String(Number(r.t0_frame)+session.cursor);
  }
  function drawFrame() {
    const r = session.row;
    if (!r) return;
    const max = frameRange(), nativeFrame = Number(r.t0_frame)+session.cursor, frame = session.frames.get(nativeFrame);
    const seconds = session.cursor / session.match.hz;
    byId("scrub").max = max; byId("scrub").value = session.cursor;
    byId("scrub").setAttribute("aria-valuetext",seconds.toFixed(1)+" seconds from the loss, frame "+nativeFrame);
    text("elapsed",seconds.toFixed(1)+" s");
    const dead = !session.frames.size;
    byId("scrub").disabled = dead; byId("play").disabled = dead || max===0;
    byId("prev-frame").disabled = dead || !session.cursor; byId("next-frame").disabled = dead || session.cursor===max;
    paint(byId("pitch-detected"),false,frame); paint(byId("pitch-augmented"),true,frame);
    const messages = [];
    if (session.load==="loading") messages.push("Loading replay…");
    else if (dead) messages.push("This turnover has no verified replay frames. The recorded outcome and audit details are shown below.");
    else if (!frame) {
      const next = Array.from(session.frames.values()).find(f=>f.frame>nativeFrame);
      const t = clock(number(r.t0_seconds)+seconds);
      if (next) messages.push("Tracking gap at "+t+". The next available frame is "+clock(next.seconds)+".");
      else {
        const last = Array.from(session.frames.values()).at(-1);
        messages.push("Tracking stops at "+clock(last.seconds)+".");
      }
    } else {
      if (!frame.polygon) messages.push("Camera view unavailable for this frame.");
      if (frame.n_missing_xy) messages.push(frame.n_missing_xy+(frame.n_missing_xy===1?" player has":" players have")+" no usable position in this frame.");
    }
    note("frame-note",messages.join(" "));
  }
  function seek(cursor) {
    session.cursor=Math.max(0,Math.min(frameRange(),cursor));
    if (session.cursor===frameRange()) stop();
    drawFrame();
  }
  byId("play").onclick=()=>{
    if (session.timer!==null) {stop();return;}
    if (session.cursor===frameRange()) seek(0);
    text("play","Pause replay");
    session.timer=window.setInterval(()=>seek(session.cursor+1),1000/session.match.hz);
  };
  byId("prev-frame").onclick=()=>{stop();seek(session.cursor-1);};
  byId("next-frame").onclick=()=>{stop();seek(session.cursor+1);};
  byId("scrub").oninput=e=>{stop();seek(Number(e.target.value));};
  byId("match").onchange=e=>showMatch(e.target.value);
  byId("turn").onchange=showTurn;
  for (const [id,step] of [["prev-turn",-1],["next-turn",1]]) {
    byId(id).onclick=()=>{byId("turn").selectedIndex+=step;showTurn();};
  }
  window.addEventListener("resize",drawFrame);
  document.addEventListener("visibilitychange",()=>{if(document.hidden) stop();});
  function table(hostId, caption, headers, records, emptyMessage) {
    const host=byId(hostId); host.replaceChildren();
    if (!records.length) {host.textContent=emptyMessage;return;}
    const scroll=document.createElement("div");scroll.className="table-scroll";
    scroll.setAttribute("role","region");scroll.setAttribute("aria-label",caption);scroll.tabIndex=0;
    const tab=document.createElement("table");tab.setAttribute("aria-label",caption);
    const head=tab.createTHead().insertRow();
    for (const label of headers) {
      const th=document.createElement("th");th.scope="col";th.textContent=label;head.append(th);
    }
    const body=tab.createTBody();
    for (const record of records) {
      const tr=body.insertRow();
      for (const value of record) tr.insertCell().textContent=value ?? "Unavailable";
    }
    scroll.append(tab);host.append(scroll);
  }
  const groups=results.groups || {};
  const all=groups.overall?.[0];
  const support=Number(meta.config?.min_bin || 0);
  function showScores() {
    const group=byId("group").value, metric=byId("metric").value;
    const groupRows=groups[group] || [];
    const labels={overall:"Group",match:"Match",visibility:"Player visibility",coverage:"Camera coverage near the ball"};
    const records=groupRows.map(g=>{
      let label=String(g.label);
      if (group==="overall") label="All scored turnovers";
      else if (group==="match" && matches[label]) label=fixture(matches[label]);
      if (group==="coverage" && /unavailable|unknown|missing/i.test(label)) label="Camera coverage unavailable";
      if (group==="visibility" && /unavailable|unknown|missing/i.test(label)) label="Player visibility unavailable";
      const metrics=g[metric] || {};
      return [label,g.n,g.regains,score(metrics.location),score(metrics.detected),score(metrics.augmented),signed(metrics.delta)];
    });
    table("score-table","Paired forecasts by "+labels[group].toLowerCase(),
      [labels[group],"Paired turnovers","Regains","Location only","Detected players","With estimates","Change in error"],records,
      "No turnovers have both forecasts and a verified outcome. Review the exclusions below.");
    const notes=[];
    if (group==="visibility") notes.push("Share of players on the pitch with a detected position at the loss.");
    if (group==="coverage") {
      notes.push("Share of the pitch within "+meta.config.radius_m+" metres of the ball that the camera covered at the loss.");
      const eligible=rows.filter(r=>r.paired_score_eligible===true || r.paired_score_eligible===1);
      const known=eligible.filter(r=>Number.isFinite(number(r.local_coverage_fraction))).length;
      if (known < support) notes.push("Too few turnovers have a verified camera view near the ball. Use the player visibility breakdown.");
    }
    if (["visibility","coverage"].includes(group) && groupRows.some(g=>g.n>0 && g.n<support)) notes.push("Few turnovers in this group. Read its count alongside the score.");
    if (groupRows.some(g=>g.n===0)) notes.push("No scored turnovers in this range.");
    note("group-note",notes.join(" "));
    text("metric-note",(metric==="log_loss"?"Log loss penalizes a confident forecast heavily when the opposite outcome occurs. Lower is better.":"Brier score is the average squared gap between the forecast and the outcome, coded as 1 for a regain and 0 otherwise. Lower is better.")+" Error with estimates minus error with detected players, in score units.");
  }
  const arms={location:"Location only",detected:"Detected players",augmented:"With estimates"};
  byId("metric").onchange=showScores;byId("group").onchange=showScores;showScores();
  const eligible=rows.filter(r=>r.paired_score_eligible===true || r.paired_score_eligible===1);
  const noPaired="No turnovers have both forecasts and a verified outcome. Review the exclusions below.";
  const noEstimates="No scored turnover has a usable estimated position at the loss. These matches cannot show what adding estimates changes.";
  const finding=!eligible.length?noPaired:eligible.every(r=>number(r.n_estimated)===0)?noEstimates:results.finding;
  text("finding",finding || (all?.n+" paired turnovers."));
  const cal=(results.calibration || []).map(c=>[c.bin,arms[c.arm] || c.arm,percent(c.mean),percent(c.actual),c.n]);
  table("calibration","Calibration by forecast range",["Forecast range","Player view","Average forecast","Actual regain rate","Turnovers"],cal,"No scored turnovers in this range.");
  table("excluded","Excluded turnovers",["Reason","Turnovers"],Object.entries(results.exclusions||{}).map(([code,n])=>[reason(code),n]),"No turnovers were excluded.");
  const sens=results.sensitivity;
  if (sens?.status==="available") {
    const m=matches[String(sens.validation_match)];
    const intro=document.createElement("p");
    intro.textContent="This check uses one development match. Both clubs were left out of model fitting and selection for this check.";
    byId("sensitivity").append(intro);
    const summary=sens.summary;
    if (summary) {
      const p=document.createElement("p");
      p.textContent=(m?fixture(m):sens.validation_match)+". Paired turnovers: "+summary.n+". Change in log loss: "+signed(summary.log_loss?.delta)+".";
      byId("sensitivity").append(p);
    }
  } else text("sensitivity","The eligible fixtures could not support the unseen-club check.");
  const devIds=meta.split?.development || [], finalIds=meta.split?.holdout || meta.config?.holdout || [];
  if (meta.split?.note) note("split-note",meta.split.note);
  else if (devIds.length===18 && finalIds.map(String).includes("2007448") && finalIds.map(String).includes("2006229")) {
    note("split-note","All four clubs in the final pair also played in development. Development includes the reverse Brisbane vs Perth fixture and eight matches played after the earlier reserved match.");
  }
  const details=[
    ["Run",meta.run_id || "Unavailable"],["Model family",({"logistic":"Regularized logistic regression","boosted":"Shallow boosted trees","trees":"Shallow boosted trees"})[meta.family] || meta.family || "Unavailable"],
    ["Forecast cutoff","Possession lost"],["Visibility radius",meta.config?.radius_m!=null?meta.config.radius_m+" metres":"Unavailable"],
    ["Match split",devIds.length || finalIds.length ? (devIds.length?devIds.length+" development matches. ":"")+(finalIds.length?"Reserved matches: "+finalIds.join(", ")+".":"") : scope],
    ["Input files",meta.kind==="synthetic"?"Invented match sequences":"File hashes are recorded in the run record."],
    ["Alignment checks",meta.kind==="synthetic"?"Synthetic example":"See the match audit for frame joins and coordinate checks."],
  ];
  const excludedMatches=meta.excluded_matches;
  if (excludedMatches) details.push(["Excluded matches",Object.keys(excludedMatches).length?Object.entries(excludedMatches).map(([id,why])=>id+" ("+(Array.isArray(why)?why.map(reason).join(", "):reason(why))+")").join(". "):"None"]);
  for (const [label,value] of details) {
    const dt=document.createElement("dt"), dd=document.createElement("dd");
    dt.textContent=label;dd.textContent=value;byId("run-fields").append(dt,dd);
  }
  text("credit",meta.kind==="synthetic"?"Synthetic tracking data supplied with SecondBall.":meta.provider || "Tracking data supplied by SkillCorner.");
  byId("limits").hidden=meta.kind==="synthetic";
  const splitIds=meta.kind==="development"?devIds:meta.kind==="final"?finalIds:[];
  const ids=[...new Set([...perMatch.keys(),...(splitIds.length?splitIds:Object.keys(matches)).map(String)])];
  for (const id of ids) byId("match").append(option(id,matches[id]?fixture(matches[id]):id));
  const example=meta.example_turnover_id && rows.find(r=>r.turnover_id===meta.example_turnover_id);
  byId("no-example").hidden=!(meta.kind==="development" && perMatch.has("1886347") && meta.example_turnover_id===null);
  showMatch(example?.match_id ?? ids[0] ?? "",example?.turnover_id);
})();
