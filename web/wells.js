'use strict';
/*
 * Gravity Wells — in-browser simulation.
 *
 * A miniature mirror of the Python model in CONTRACT.md:
 *   locality cost/tick = sum(demand[d] * mass[d] * distance(node, dataset node))
 *   migration cost     = size * MIGRATION_RATE (10), paid in the tick it moves
 *   static  : never migrates
 *   greedy  : migrate to the cheapest node whenever strictly cheaper this tick
 *   gravity : migrate only if (current - best) * horizon(50)
 *             > migration cost * hysteresis(1.5), and the service has not
 *             migrated within cooldown(20) ticks
 *   thrash  : migrating back to a node left within 30 ticks
 *   concentration: Herfindahl index over services-per-node shares
 * Deterministic: the world is rebuilt from the same seed on every reset.
 */

var MIGRATION_RATE = 10.0;
var HORIZON = 50;
var HYSTERESIS = 1.5;
var COOLDOWN = 20;
var THRASH_WINDOW = 30;
var TICK_MS = 250;
var WORLD_W = 120; /* ms-space units */
var WORLD_H = 84;

var POLICY_HINTS = {
  static: 'Static: services never migrate. The baseline — locality cost is whatever the initial scatter gives you.',
  greedy: 'Greedy: move to the cheapest node whenever it is strictly cheaper this tick. No memory, no hysteresis — expect thrash when the heavy dataset shifts.',
  gravity: 'Gravity: move only when the saving over a 50-tick horizon beats 1.5× the migration cost, and not within 20 ticks of the last move.'
};

/* Deterministic PRNG (mulberry32) so every reset/policy faces the same world. */
function mulberry32(seed) {
  var a = seed >>> 0;
  return function () {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    var t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function makeWorld(seed) {
  var rand = mulberry32(seed);
  var nodes = [];
  var cols = 4, rows = 3;
  for (var r = 0; r < rows; r++) {
    for (var c = 0; c < cols; c++) {
      nodes.push({
        id: 'N' + (r * cols + c),
        x: 16 + c * 30 + (rand() - 0.5) * 10,
        y: 15 + r * 27 + (rand() - 0.5) * 9
      });
    }
  }
  /* 6 datasets, D0 heavy. Small datasets sit on scattered nodes. */
  var datasetNodes = [5, 0, 3, 8, 11, 9];
  var masses = [18, 6.5, 5, 7, 4.5, 5.5];
  var datasets = masses.map(function (mass, i) {
    return { id: 'D' + i, node: datasetNodes[i], mass: mass, heavy: i === 0 };
  });
  /* 24 services: demand skewed toward the heavy dataset, plus a strong
     attachment to one small "home" dataset, so falling into the big well
     is a real trade-off rather than a foregone conclusion. */
  var services = [];
  for (var i = 0; i < 24; i++) {
    var demand = {};
    demand.D0 = 0.018 + rand() * 0.068;
    var home = 1 + Math.floor(rand() * 5);
    demand['D' + home] = 0.07 + rand() * 0.11;
    for (var d = 1; d < 6; d++) {
      if (d !== home && rand() < 0.4) demand['D' + d] = rand() * 0.018;
    }
    services.push({
      id: 'S' + i,
      node: Math.floor(rand() * 12),
      size: 20 + rand() * 60, /* migration payload */
      demand: demand,
      lastMigrationTick: -Infinity,
      leftHistory: [], /* {node, tick} for thrash detection */
      /* rendering state */
      px: 0, py: 0, moving: false,
      slotAngle: i * 2.39996, /* golden angle spread around its node */
      slotRadius: 3.2 + (i % 3) * 1.7
    });
  }
  return { nodes: nodes, datasets: datasets, services: services };
}

function distance(world, a, b) {
  var na = world.nodes[a], nb = world.nodes[b];
  var dx = na.x - nb.x, dy = na.y - nb.y;
  return Math.sqrt(dx * dx + dy * dy);
}

function localityCost(world, service, nodeIdx) {
  var total = 0;
  for (var i = 0; i < world.datasets.length; i++) {
    var ds = world.datasets[i];
    var demand = service.demand[ds.id] || 0;
    if (demand > 0) total += demand * ds.mass * distance(world, nodeIdx, ds.node);
  }
  return total;
}

function bestNode(world, service) {
  var best = service.node, bestCost = localityCost(world, service, service.node);
  for (var n = 0; n < world.nodes.length; n++) {
    var cost = localityCost(world, service, n);
    if (cost < bestCost) { bestCost = cost; best = n; }
  }
  return { node: best, cost: bestCost };
}

function concentration(world) {
  var counts = world.nodes.map(function () { return 0; });
  world.services.forEach(function (s) { counts[s.node]++; });
  var total = world.services.length, hhi = 0;
  counts.forEach(function (c) { var share = c / total; hhi += share * share; });
  return hhi;
}

/* ---------------- simulation state ---------------- */

var reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

var sim = null;
function freshSim(policy) {
  var world = makeWorld(42);
  world.services.forEach(function (s) {
    var p = serviceTarget(world, s);
    s.px = p.x; s.py = p.y;
  });
  return {
    world: world,
    policy: policy,
    tick: 0,
    totalCost: 0,
    localityCostTotal: 0,
    migrationCostTotal: 0,
    migrations: 0,
    thrash: 0,
    shifts: 0,
    playing: !reducedMotion,
    lastEvent: 'World seeded: 24 services scattered across 12 nodes, heavy dataset D0 (mass 18) on ' +
      world.nodes[world.datasets[0].node].id + '.'
  };
}

function serviceTarget(world, service) {
  var node = world.nodes[service.node];
  return {
    x: node.x + Math.cos(service.slotAngle) * service.slotRadius,
    y: node.y + Math.sin(service.slotAngle) * service.slotRadius
  };
}

function decideAndMove(service) {
  var world = sim.world;
  if (sim.policy === 'static') return;
  var currentCost = localityCost(world, service, service.node);
  var best = bestNode(world, service);
  if (best.node === service.node || best.cost >= currentCost) return;

  var migrationCost = service.size * MIGRATION_RATE;
  var reason = null;
  if (sim.policy === 'greedy') {
    reason = 'greedy: ' + world.nodes[best.node].id + ' is cheaper this tick (' +
      Math.round(best.cost) + ' < ' + Math.round(currentCost) + ')';
  } else if (sim.policy === 'gravity') {
    if (sim.tick - service.lastMigrationTick < COOLDOWN) return; /* cooldown */
    var saving = (currentCost - best.cost) * HORIZON;
    if (saving <= migrationCost * HYSTERESIS) return; /* hysteresis */
    reason = 'gravity: saving ' + Math.round(currentCost - best.cost) + '/tick × ' + HORIZON +
      ' horizon beats 1.5× migration cost ' + Math.round(migrationCost);
  }
  if (!reason) return;

  var from = service.node;
  var thrashed = service.leftHistory.some(function (h) {
    return h.node === best.node && sim.tick - h.tick <= THRASH_WINDOW;
  });
  if (thrashed) sim.thrash++;
  service.leftHistory.push({ node: from, tick: sim.tick });
  service.node = best.node;
  service.lastMigrationTick = sim.tick;
  service.moving = true;
  if (reducedMotion) {
    var p = serviceTarget(world, service);
    service.px = p.x; service.py = p.y; service.moving = false;
  }
  sim.migrations++;
  sim.migrationCostTotal += migrationCost;
  sim.totalCost += migrationCost;
  sim.lastEvent = 'Tick ' + sim.tick + ': ' + service.id + ' migrated ' +
    world.nodes[from].id + ' → ' + world.nodes[best.node].id + ' (' + reason + ')' +
    (thrashed ? ' — thrash: back to a node it left within ' + THRASH_WINDOW + ' ticks.' : '.');
}

function stepTick() {
  sim.tick++;
  sim.world.services.forEach(decideAndMove);
  var locality = 0;
  sim.world.services.forEach(function (s) {
    locality += localityCost(sim.world, s, s.node);
  });
  sim.localityCostTotal += locality;
  sim.totalCost += locality;
  renderCounters();
  renderStatus();
}

function shiftHeavy() {
  var world = sim.world;
  var heavy = world.datasets[0];
  var from = heavy.node, farthest = from, farDist = -1;
  world.nodes.forEach(function (node, idx) {
    var d = distance(world, from, idx);
    if (d > farDist) { farDist = d; farthest = idx; }
  });
  heavy.node = farthest;
  sim.shifts++;
  sim.lastEvent = 'Tick ' + sim.tick + ': heavy dataset D0 teleported ' +
    world.nodes[from].id + ' → ' + world.nodes[farthest].id +
    ' (hotspot relocated). Watch who follows, and who thrashes.';
  renderCounters();
  renderStatus();
  draw();
}

/* ---------------- rendering ---------------- */

var canvas = document.getElementById('stage');
var ctx = canvas.getContext('2d');

function resizeCanvas() {
  var wrap = document.getElementById('stage-wrap');
  var w = wrap.clientWidth;
  var h = Math.round(w * 0.66);
  var dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  canvas.style.height = h + 'px';
  draw();
}

function toPx(x, y) {
  return {
    x: (x / WORLD_W) * canvas.width,
    y: (y / WORLD_H) * canvas.height
  };
}
function scale() { return canvas.width / WORLD_W; }

function draw() {
  if (!sim) return;
  var world = sim.world;
  var W = canvas.width, H = canvas.height, s = scale();
  ctx.clearRect(0, 0, W, H);

  /* backdrop */
  var bg = ctx.createLinearGradient(0, 0, 0, H);
  bg.addColorStop(0, '#0d1420');
  bg.addColorStop(1, '#0a0f18');
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, W, H);

  /* faint grid in ms-space */
  ctx.strokeStyle = 'rgba(148, 178, 220, 0.07)';
  ctx.lineWidth = 1;
  for (var gx = 0; gx <= WORLD_W; gx += 10) {
    var a = toPx(gx, 0), b = toPx(gx, WORLD_H);
    ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
  }
  for (var gy = 0; gy <= WORLD_H; gy += 10) {
    var c = toPx(0, gy), d = toPx(WORLD_W, gy);
    ctx.beginPath(); ctx.moveTo(c.x, c.y); ctx.lineTo(d.x, d.y); ctx.stroke();
  }

  /* wells: radius proportional to mass */
  world.datasets.forEach(function (ds) {
    var node = world.nodes[ds.node];
    var p = toPx(node.x, node.y);
    var r = (2.2 + ds.mass * 0.62) * s;
    var glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r);
    glow.addColorStop(0, ds.heavy ? 'rgba(245, 176, 65, 0.55)' : 'rgba(245, 176, 65, 0.32)');
    glow.addColorStop(0.55, 'rgba(245, 176, 65, 0.14)');
    glow.addColorStop(1, 'rgba(245, 176, 65, 0)');
    ctx.fillStyle = glow;
    ctx.beginPath(); ctx.arc(p.x, p.y, r, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = 'rgba(245, 176, 65, 0.35)';
    ctx.lineWidth = Math.max(1, s * 0.14);
    ctx.beginPath(); ctx.arc(p.x, p.y, r * 0.72, 0, Math.PI * 2); ctx.stroke();
  });

  /* nodes */
  world.nodes.forEach(function (node) {
    var p = toPx(node.x, node.y);
    ctx.fillStyle = '#16233a';
    ctx.strokeStyle = 'rgba(148, 178, 220, 0.65)';
    ctx.lineWidth = Math.max(1, s * 0.16);
    ctx.beginPath(); ctx.arc(p.x, p.y, 1.15 * s, 0, Math.PI * 2);
    ctx.fill(); ctx.stroke();
    ctx.fillStyle = 'rgba(203, 220, 245, 0.85)';
    ctx.font = '600 ' + Math.max(10, 1.55 * s) + 'px system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(node.id, p.x, p.y - 1.9 * s);
  });

  /* dataset cores + labels */
  world.datasets.forEach(function (ds) {
    var node = world.nodes[ds.node];
    var p = toPx(node.x, node.y);
    ctx.fillStyle = '#f5b041';
    ctx.beginPath(); ctx.arc(p.x, p.y, (ds.heavy ? 0.95 : 0.62) * s, 0, Math.PI * 2); ctx.fill();
    ctx.fillStyle = '#ffd88a';
    ctx.font = '700 ' + Math.max(10, 1.5 * s) + 'px system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillText(ds.id + ' · ' + ds.mass, p.x, p.y + (3.4 + ds.mass * 0.34) * s);
  });

  /* services */
  world.services.forEach(function (svc) {
    var p = toPx(svc.px, svc.py);
    var inCooldown = sim.policy === 'gravity' &&
      sim.tick - svc.lastMigrationTick < COOLDOWN;
    if (svc.moving) {
      var t = serviceTarget(world, svc);
      var tp = toPx(t.x, t.y);
      ctx.strokeStyle = 'rgba(255, 122, 89, 0.45)';
      ctx.lineWidth = Math.max(1, s * 0.14);
      ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(tp.x, tp.y); ctx.stroke();
      ctx.setLineDash([]);
    }
    ctx.fillStyle = svc.moving ? '#ff7a59' : '#3fd0c9';
    ctx.beginPath(); ctx.arc(p.x, p.y, 0.62 * s, 0, Math.PI * 2); ctx.fill();
    if (inCooldown && !svc.moving) {
      ctx.strokeStyle = 'rgba(203, 220, 245, 0.75)';
      ctx.lineWidth = Math.max(1, s * 0.13);
      ctx.beginPath(); ctx.arc(p.x, p.y, 1.0 * s, 0, Math.PI * 2); ctx.stroke();
    }
  });
}

function animateParticles() {
  var anyMoving = false;
  sim.world.services.forEach(function (svc) {
    if (!svc.moving) return;
    var t = serviceTarget(sim.world, svc);
    var dx = t.x - svc.px, dy = t.y - svc.py;
    if (Math.sqrt(dx * dx + dy * dy) < 0.25) {
      svc.px = t.x; svc.py = t.y; svc.moving = false;
    } else {
      svc.px += dx * 0.09;
      svc.py += dy * 0.09;
      anyMoving = true;
    }
  });
  draw();
  if (anyMoving && !reducedMotion) requestAnimationFrame(animateParticles);
}

/* ---------------- counters + status in words ---------------- */

function fmt(n) { return Math.round(n).toLocaleString('en-US'); }

function renderCounters() {
  document.getElementById('count-tick').textContent = sim.tick;
  document.getElementById('count-total').textContent = fmt(sim.totalCost);
  document.getElementById('count-locality').textContent = fmt(sim.localityCostTotal);
  document.getElementById('count-migration-cost').textContent = fmt(sim.migrationCostTotal);
  document.getElementById('count-mean').textContent =
    sim.tick ? fmt(sim.totalCost / sim.tick) : '0';
  document.getElementById('count-migrations').textContent = sim.migrations;
  document.getElementById('count-thrash').textContent = sim.thrash;
  document.getElementById('count-concentration').textContent =
    concentration(sim.world).toFixed(2);
  document.getElementById('count-shifts').textContent = sim.shifts;
}

function renderStatus() {
  var world = sim.world;
  var heavyNode = world.datasets[0].node;
  var inWell = world.services.filter(function (s) { return s.node === heavyNode; }).length;
  var cooling = sim.policy === 'gravity'
    ? world.services.filter(function (s) {
        return sim.tick - s.lastMigrationTick < COOLDOWN;
      }).length
    : 0;
  var parts = [];
  parts.push(sim.policy[0].toUpperCase() + sim.policy.slice(1) + ' policy, tick ' + sim.tick + ':');
  parts.push(inWell + ' of 24 services sit in the heaviest well (' +
    world.nodes[heavyNode].id + '), concentration ' + concentration(world).toFixed(2) + '.');
  if (sim.migrations === 0) parts.push('No migrations yet.');
  else parts.push(sim.migrations + ' migrations so far' +
    (sim.thrash ? ', ' + sim.thrash + ' of them thrash.' : ', no thrash.'));
  if (cooling) parts.push(cooling + ' services are in cooldown and cannot move yet.');
  if (!sim.playing) parts.push('Paused — step or press play.');
  document.getElementById('status').textContent = parts.join(' ');
  document.getElementById('last-event').textContent = sim.lastEvent;
}

/* ---------------- controls ---------------- */

var timer = null;
function setPlaying(playing) {
  sim.playing = playing;
  var btn = document.getElementById('play-pause');
  btn.textContent = playing ? 'Pause' : 'Play';
  btn.setAttribute('aria-pressed', playing ? 'false' : 'true');
  if (timer) { clearInterval(timer); timer = null; }
  if (playing) {
    timer = setInterval(function () {
      stepTick();
      if (!reducedMotion) requestAnimationFrame(animateParticles);
      else draw();
    }, TICK_MS);
  }
  renderStatus();
}

function setPolicy(policy) {
  ['static', 'greedy', 'gravity'].forEach(function (p) {
    document.getElementById('policy-' + p)
      .setAttribute('aria-pressed', p === policy ? 'true' : 'false');
  });
  document.getElementById('policy-hint').textContent = POLICY_HINTS[policy];
  var wasPlaying = sim ? sim.playing : !reducedMotion;
  sim = freshSim(policy);
  sim.lastEvent = 'Policy set to ' + policy + '; run reset so counters are comparable. ' +
    sim.lastEvent;
  renderCounters();
  setPlaying(wasPlaying);
  draw();
}

function reset() {
  var wasPlaying = sim.playing;
  sim = freshSim(sim.policy);
  renderCounters();
  setPlaying(wasPlaying);
  draw();
}

document.getElementById('policy-static').addEventListener('click', function () { setPolicy('static'); });
document.getElementById('policy-greedy').addEventListener('click', function () { setPolicy('greedy'); });
document.getElementById('policy-gravity').addEventListener('click', function () { setPolicy('gravity'); });
document.getElementById('play-pause').addEventListener('click', function () { setPlaying(!sim.playing); });
document.getElementById('step').addEventListener('click', function () {
  setPlaying(false);
  stepTick();
  if (!reducedMotion) requestAnimationFrame(animateParticles); else draw();
});
document.getElementById('reset').addEventListener('click', reset);
document.getElementById('shift-heavy').addEventListener('click', shiftHeavy);

document.addEventListener('keydown', function (event) {
  var tag = (event.target && event.target.tagName) || '';
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  if (event.key === ' ' && tag !== 'BUTTON') {
    event.preventDefault();
    setPlaying(!sim.playing);
  } else if (event.key === '.') {
    setPlaying(false); stepTick();
    if (!reducedMotion) requestAnimationFrame(animateParticles); else draw();
  } else if (event.key === 's' || event.key === 'S') {
    shiftHeavy();
  } else if (event.key === '1') setPolicy('static');
  else if (event.key === '2') setPolicy('greedy');
  else if (event.key === '3') setPolicy('gravity');
  else if (event.key === 'r' || event.key === 'R') reset();
});

window.addEventListener('resize', resizeCanvas);

/* Small handle for automated checks; the page itself needs none of it. */
window.GravityWells = {
  step: function (n) { for (var i = 0; i < (n || 1); i++) stepTick(); draw(); },
  shift: shiftHeavy,
  setPolicy: setPolicy,
  setPlaying: setPlaying,
  reset: reset,
  state: function () {
    return {
      policy: sim.policy, tick: sim.tick, totalCost: sim.totalCost,
      localityCost: sim.localityCostTotal, migrationCost: sim.migrationCostTotal,
      migrations: sim.migrations, thrash: sim.thrash, shifts: sim.shifts,
      concentration: concentration(sim.world),
      heavyNode: sim.world.nodes[sim.world.datasets[0].node].id,
      nodes: sim.world.nodes.length,
      datasets: sim.world.datasets.length,
      services: sim.world.services.length
    };
  }
};

/* ---------------- boot (loading state first) ---------------- */

sim = freshSim('gravity');
document.getElementById('policy-hint').textContent = POLICY_HINTS.gravity;
if (reducedMotion) document.getElementById('motion-note').hidden = false;
renderCounters();
resizeCanvas();
requestAnimationFrame(function () {
  draw();
  document.getElementById('loading').hidden = true;
  setPlaying(!reducedMotion);
});
