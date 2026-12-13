const $ = id => document.getElementById(id);
const svg = name => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const stage = $("stage");
const world = $("world");
const mapPlane = $("map-plane");
const turnPreview = $("turn-preview");
const terrain = $("terrain");
const overlay = $("traffic");
const terrainContext = terrain.getContext("2d", {alpha:true});
const context = overlay.getContext("2d", {alpha:true});
const mini = $("mini-canvas");
const miniContext = mini.getContext("2d");
const query = new URLSearchParams(location.search);
const release = new URL(import.meta.url).searchParams.get("v");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const deterministic = query.get("test") === "1";
const narrowScreen = matchMedia("(max-width: 760px)");
const finePointer = matchMedia("(pointer: fine)");
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const colors = ["#ffedcb","#da7956","#6ca9b9","#e1cc95","#76a48c","#aa5241"];
const pointers = new Map();
const tileCache = new Map();
const trafficCache = new Map();
const MOTION = {
  focusTime: 540,
  turnTime: 620,
  turnAngle: 18,
  tilt: 1.45,
  panX: 10,
  panY: 7,
  pointerResponse: .14,
};

let map, azimuth, viewportWidth, viewportHeight, dpr;
let camera = {x:0,y:0,zoom:1};
let selection = null;
let tour = -1;
let night = false;
let showPaths = false;
let paths = [];
let traffic = [];
let scheduled = 0;
let moving = 0;
let toastTimer;
let dragOrigin;
let minimapRect = [0,0,168,87];
let ready = false;
let turning = false;
let compassAngle = 0;
let tiltFrame = 0;
const tilt = { x: 0, y: 0, targetX: 0, targetY: 0 };

const signal = message => {
  const status = $("status");
  clearTimeout(toastTimer);
  status.textContent = message;
  status.hidden = !message;
  if (message) toastTimer = setTimeout(() => {status.hidden = true;}, 2400);
};

function phaseSpeed(kind) {
  return kind === 0 ? 11 : kind === 1 ? 6.7 : 4.1;
}

function viewInfo() {
  return map.layers[azimuth];
}

function project(x, y, z = 18, look = azimuth) {
  const [left, bottom, right, top] = map.bounds;
  const [w, h] = map.layers[look].size;
  const rad = look * Math.PI / 180;
  const sin = Math.sin(rad), cos = Math.cos(rad);
  x -= (left + right) / 2;
  y -= (bottom + top) / 2;
  return [w / 2 + map.scale * (cos*x - sin*y),
          h / 2 + map.scale * (.5*(sin*x+cos*y) - .8660254*(z-18))];
}

function unproject(x, y, z = 18) {
  const [left, bottom, right, top] = map.bounds;
  const [w, h] = viewInfo().size;
  const rad = azimuth * Math.PI / 180;
  const sin = Math.sin(rad), cos = Math.cos(rad);
  const a = (x-w/2)/map.scale;
  const b = 2*((y-h/2)/map.scale+.8660254*(z-18));
  return [(left+right)/2+cos*a+sin*b,(bottom+top)/2-sin*a+cos*b];
}

function screen(x, y) {
  return [(x-camera.x)*camera.zoom+viewportWidth/2,
          (y-camera.y)*camera.zoom+viewportHeight/2];
}

function plane(x,y) {
  return [camera.x+(x-viewportWidth/2)/camera.zoom,
          camera.y+(y-viewportHeight/2)/camera.zoom];
}

function fit() {
  const [w,h] = viewInfo().size;
  return Math.min((viewportWidth-26)/w, (viewportHeight-105)/h);
}

function sizeCanvases() {
  dpr = Math.min(2, window.devicePixelRatio || 1);
  viewportWidth = stage.clientWidth;
  viewportHeight = stage.clientHeight;
  for (const canvas of [terrain,overlay]) {
    canvas.width = Math.round(viewportWidth*dpr);
    canvas.height = Math.round(viewportHeight*dpr);
  }
  schedule();
}

function easeTilt() {
  tilt.x += (tilt.targetX-tilt.x)*MOTION.pointerResponse;
  tilt.y += (tilt.targetY-tilt.y)*MOTION.pointerResponse;
  world.style.setProperty("--pan-x", `${(-tilt.x*MOTION.panX).toFixed(2)}px`);
  world.style.setProperty("--pan-y", `${(-tilt.y*MOTION.panY).toFixed(2)}px`);
  world.style.setProperty("--pitch", `${(-tilt.y*MOTION.tilt).toFixed(2)}deg`);
  world.style.setProperty("--yaw", `${(tilt.x*MOTION.tilt).toFixed(2)}deg`);
  const delta = Math.abs(tilt.x-tilt.targetX)+Math.abs(tilt.y-tilt.targetY);
  tiltFrame = delta > .004 ? requestAnimationFrame(easeTilt) : 0;
}

function tiltTo(x = 0, y = 0) {
  if (reducedMotion || deterministic || !finePointer.matches) return;
  tilt.targetX = x;
  tilt.targetY = y;
  if (!tiltFrame) tiltFrame = requestAnimationFrame(easeTilt);
}

function followPointer(event) {
  if (event.pointerType !== "mouse" || pointers.size || turning || camera.zoom < fit()*1.25
    || event.target.closest("button,input,.search-results,.selected-card,.map-bar")) {
    tiltTo();
    return;
  }
  const rect = stage.getBoundingClientRect();
  tiltTo((event.clientX-rect.left)/rect.width*2-1, (event.clientY-rect.top)/rect.height*2-1);
}

function tile(level, x, y, look = azimuth) {
  const id = `${look}/${level}/${x}_${y}`;
  if (!tileCache.has(id)) {
    const image = new Image();
    tileCache.set(id, image);
    image.onload = schedule;
    image.onerror = () => signal("Een kaarttegel kon niet worden geladen.");
    image.src = `${map.tileRoot || "maps"}/${id}.webp`;
  }
  return tileCache.get(id);
}

function schedule() {
  if (!scheduled) scheduled = requestAnimationFrame(paint);
}

function paintTiles() {
  const {size:[w,h], levels} = viewInfo();
  const level = clamp(Math.floor(Math.log2(1/(camera.zoom*dpr))),0,levels.length-1);
  const last = levels.length-1;
  const fallback = tile(last,0,0);
  terrainContext.setTransform(dpr,0,0,dpr,0,0);
  terrainContext.clearRect(0,0,viewportWidth,viewportHeight);
  terrainContext.imageSmoothingEnabled = false;
  const [originX, originY] = screen(0,0);
  const previewReady = fallback.complete && fallback.naturalWidth;
  if (previewReady) terrainContext.drawImage(fallback,originX,originY,w*camera.zoom,h*camera.zoom);

  const [left,top] = plane(0,0);
  const [right,bottom] = plane(viewportWidth,viewportHeight);
  const ratio = 2**level;
  const step = map.tile*ratio;
  const [lw,lh] = levels[level];
  const lastX = Math.ceil(lw/map.tile)-1, lastY = Math.ceil(lh/map.tile)-1;
  let allLoaded = previewReady;
  for (let y = Math.max(0,Math.floor(top/step)); y <= Math.min(lastY,Math.floor(bottom/step)); y++) {
    for (let x = Math.max(0,Math.floor(left/step)); x <= Math.min(lastX,Math.floor(right/step)); x++) {
      const image = tile(level,x,y);
      if (!image.complete || !image.naturalWidth) {
        allLoaded = false;
        continue;
      }
      const dx = Math.round((originX+x*step*camera.zoom)*dpr)/dpr;
      const dy = Math.round((originY+y*step*camera.zoom)*dpr)/dpr;
      const rightEdge = Math.round((originX+Math.min(w,x*step+image.naturalWidth*ratio)*camera.zoom)*dpr)/dpr;
      const bottomEdge = Math.round((originY+Math.min(h,y*step+image.naturalHeight*ratio)*camera.zoom)*dpr)/dpr;
      terrainContext.clearRect(dx,dy,rightEdge-dx,bottomEdge-dy);
      terrainContext.drawImage(image, dx, dy, rightEdge-dx, bottomEdge-dy);
    }
  }
  if (allLoaded && !ready) {
    ready = true;
    document.documentElement.dataset.mapReady = "true";
    signal("");
    const next = map.views[(map.views.indexOf(azimuth)+1)%map.views.length];
    if (next !== azimuth) tile(map.layers[next].levels.length-1,0,0,next);
  }
}

function paintMarkers() {
  const tooWide = camera.zoom < fit()*1.25;
  for (const button of $("markers").children) {
    const place = map.places.find(item => item.id === button.dataset.place);
    const [x,y] = screen(...project(...place.xyz));
    button.style.left = `${Math.round(x)}px`;
    button.style.top = `${Math.round(y)}px`;
    button.hidden = x < 20 || y < 52 || x > viewportWidth-20 || y > viewportHeight-20
      || (tooWide && ![map.home,"sint-petruskerk","museum-krona","de-markt","molen-van-jetten"].includes(place.id))
      || (camera.zoom < .27 && place.id === "de-markt" && selection?.id !== place.id);
    button.setAttribute("aria-current",String(place.id === selection?.id));
  }
}

function paintMini() {
  const {size:[w,h],levels} = viewInfo();
  const preview = tile(levels.length-1,0,0);
  if (!preview.complete || !preview.naturalWidth) return;
  const scale = Math.min(mini.width/w,mini.height/h)*.96;
  const actualW = w*scale, actualH = h*scale;
  const left = (mini.width-actualW)/2, top = (mini.height-actualH)/2;
  minimapRect = [left,top,actualW,actualH];
  miniContext.clearRect(0,0,mini.width,mini.height);
  miniContext.drawImage(preview,left,top,actualW,actualH);
  const [x,y] = plane(0,0);
  const [r,b] = plane(viewportWidth,viewportHeight);
  miniContext.strokeStyle = "#ffb080";
  miniContext.lineWidth = 2;
  miniContext.strokeRect(left+clamp(x,0,w)*scale,top+clamp(y,0,h)*scale,
                         (clamp(r,0,w)-clamp(x,0,w))*scale,(clamp(b,0,h)-clamp(y,0,h))*scale);
  const [hx,hy] = project(...map.places[0].xyz);
  miniContext.fillStyle = "#ffe4a8";
  miniContext.fillRect(left+hx*scale-2,top+hy*scale-2,4,4);
}

function paint() {
  scheduled = 0;
  if (!map || !viewportWidth || !camera.zoom) return;
  stage.classList.toggle("overview-view",camera.zoom < fit()*1.25);
  paintTiles();
  paintMarkers();
  paintMini();
  const pixelsPerMetre = map.scale*camera.zoom;
  const lengths = [2,5,10,20,50,100,200,500];
  const metres = lengths.find(value => value*pixelsPerMetre >= 34) || 500;
  $("scale-line").style.width = `${Math.round(metres*pixelsPerMetre)}px`;
  $("scale-text").textContent = `${metres} m`;
  paintEffects(deterministic ? 12000 : performance.now());
}

function trace(vertices) {
  context.beginPath();
  for (let i=0;i<vertices.length;i++) {
    const point = screen(...project(...vertices[i]));
    if (i===0) context.moveTo(...point);
    else context.lineTo(...point);
  }
}

function light(x,y,radius,fill) {
  const glow = context.createRadialGradient(x,y,0,x,y,radius);
  glow.addColorStop(0,fill);
  glow.addColorStop(1,"transparent");
  context.fillStyle = glow;
  context.fillRect(x-radius,y-radius,radius*2,radius*2);
}

function paintEffects(now) {
  if (!map || !viewportWidth) return;
  context.setTransform(dpr,0,0,dpr,0,0);
  context.clearRect(0,0,viewportWidth,viewportHeight);
  context.lineJoin = "round";
  if (showPaths) {
    for (const [,kind,vertices] of paths) {
      trace(vertices);
      context.strokeStyle = kind === 2 ? "#e5f4b4" : "#fcf4debd";
      context.lineWidth = kind === 2 ? 2 : 1.4;
      context.setLineDash(kind === 2 ? [6,4] : [2,4]);
      context.stroke();
    }
    context.setLineDash([]);
  }
  if (selection?.footprint && camera.zoom > .38) {
    trace(selection.footprint);
    context.closePath();
    context.strokeStyle = "#25382d9e";
    context.lineWidth = 3.5;
    context.stroke();
    context.strokeStyle = selection.id === map.home ? "#ffd491" : "#fff4d3";
    context.lineWidth = 1.6;
    context.setLineDash([4,3]);
    context.stroke();
    context.setLineDash([]);
  }
  if (camera.zoom < .2) return;
  const viewport = [0,0,viewportWidth,viewportHeight];
  for (let j=0;j<traffic.length;j++) {
    const [kind,oneway,length,track] = traffic[j];
    const mid = track[Math.floor(track.length/2)];
    const [mx,my] = screen(mid[0],mid[1]);
    if (mx < -length || my < -length || mx > viewport[2]+length || my > viewport[3]+length) continue;
    if (night && kind < 2 && j%2 === 0) {
      for (let k=5;k<track.length;k+=9) {
        const [lx,ly,hidden] = track[k];
        if (hidden) continue;
        const [sx,sy] = screen(lx,ly);
        if (sx<0 || sy<0 || sx>viewport[2] || sy>viewport[3]) continue;
        light(sx,sy,7+camera.zoom*3,"#ffe7a66e");
      }
    }
    if (j % (kind === 0 ? 2 : 5)) continue;
    const backwards = oneway === -1 || (oneway === 0 && j%3 === 0);
    const k = backwards ? 3 : 0;
    const progress = ((now*.001*phaseSpeed(kind) + j*57.17)%(length+85*2))-30;
    if (progress < 0 || progress > length) continue;
    const index = (backwards ? 1-progress/length : progress/length)*(track.length-1);
    const start = track[Math.min(track.length-2,Math.floor(index))];
    const next = track[Math.min(track.length-1,Math.floor(index)+1)];
    const remainder = index%1;
    if ((remainder < .5 ? start : next)[k+2]) continue;
    const [x,y] = screen(start[k]+(next[k]-start[k])*remainder,start[k+1]+(next[k+1]-start[k+1])*remainder);
    if (x<0 || y<0 || x>viewport[2] || y>viewport[3]) continue;
    const angle = Math.atan2(next[k+1]-start[k+1], next[k]-start[k]) + (backwards ? Math.PI : 0);
    const s = clamp(camera.zoom*1.05,.4,3);
    const long = kind < 2 ? 9 : 5;
    const tall = kind < 2 ? 4 : 2;
    context.save();
    context.translate(Math.round(x),Math.round(y));
    context.rotate(angle);
    context.scale(s,s);
    context.fillStyle = "#2c342e8f";
    context.fillRect(-long/2,-tall/2+1,long+1,tall+1);
    context.fillStyle = colors[j%colors.length];
    context.fillRect(-long/2,-tall/2,long,tall);
    context.fillStyle = kind===2 ? "#383532" : "#314640";
    context.fillRect(1,-tall/2,kind===2 ? 1 : 2,tall);
    if (night && kind<2) light(long/2+2,0,8,"#ffeeb4a3");
    context.restore();
  }
}

function heading() {
  $("compass").querySelector("svg").style.rotate = `-${compassAngle}deg`;
}

async function obtainTraffic(look) {
  traffic = [];
  if (!trafficCache.has(look)) {
    trafficCache.set(look, readJSON(`${map.tileRoot || "maps"}/${look}/traffic.json`).catch(error => {
      trafficCache.delete(look);
      throw error;
    }));
  }
  try {
    const result = await trafficCache.get(look);
    if (look === azimuth) {traffic = result; schedule();}
  } catch {
    if (look === azimuth) signal("Verkeer kon niet worden geladen.");
  }
}

function updateURL() {
  const url = new URL(location.href);
  url.searchParams.delete("rd");
  url.searchParams.delete("zoom");
  if (azimuth === map.views[0]) url.searchParams.delete("view");
  else url.searchParams.set("view",azimuth);
  url.hash = tour >= 0 ? `rondleiding-${tour+1}` : selection?.id || "";
  history.replaceState(null,"",url);
}

function storyOffset(zoom, visible) {
  if (narrowScreen.matches) return [0,(visible ? 62 : 15)/zoom];
  return [Math.min(126,viewportWidth*.13)/zoom,(visible ? 21 : 18)/zoom];
}

function move(x,y,zoom,animate = true) {
  const token = ++moving;
  const initial = {...camera};
  const start = performance.now();
  function frame(time) {
    if (token !== moving) return;
    const raw = !animate || reducedMotion || deterministic ? 1 : Math.min(1,(time-start)/MOTION.focusTime);
    const t = 1-(1-raw)**3;
    camera = {x:initial.x+(x-initial.x)*t,y:initial.y+(y-initial.y)*t,
              zoom:initial.zoom+(zoom-initial.zoom)*t};
    schedule();
    if (raw < 1) requestAnimationFrame(frame);
  }
  frame(start);
}

function setZoom(next,x = viewportWidth/2,y = viewportHeight/2) {
  ++moving;
  const [worldX,worldY] = plane(x,y);
  camera.zoom = clamp(next,fit()*.7,4.35);
  camera.x = worldX-(x-viewportWidth/2)/camera.zoom;
  camera.y = worldY-(y-viewportHeight/2)/camera.zoom;
  schedule();
}

function focusPlace(place, {story=true, fly=true, write=true} = {}) {
  selection = place;
  togglePlaces(false);
  if (story) {
    $("selected-kind").textContent = place.id === map.home ? "Moosdag · Buurthuis" : place.kind;
    $("selected-title").textContent = place.name;
    $("selected-address").textContent = `${place.address} · ${place.area}`;
    $("selected-story").textContent = place.story;
    const link = $("selected-source");
    link.firstChild.nodeValue = `${place.source_name} `;
    link.href = place.source;
  }
  $("selected-card").hidden = !story;
  $("tour-controls").hidden = tour < 0;
  $("tour-back").disabled = tour <= 0;
  $("tour-next").disabled = tour === map.tour.length-1;
  $("tour-count").textContent = `Stop ${tour+1} van ${map.tour.length}`;
  const [x,y] = project(...place.xyz);
  const zoom = place.id === map.home ? Math.min(1.38,viewportWidth/1040+.44)
    : Math.max(.68,Math.min(1.17,viewportWidth/855));
  const [offsetX,offsetY] = storyOffset(zoom,story);
  move(x-offsetX,y-offsetY,zoom,fly);
  for (const row of $("places").querySelectorAll("button")) {
    row.setAttribute("aria-current",String(row.dataset.place === place.id));
  }
  if (write) updateURL();
}

function go(id,story = true) {
  tour = -1;
  const place = map.places.find(item => item.id === id);
  focusPlace(place,{story});
  toggleMenu(false);
}

function startTour(index) {
  tour = clamp(index,0,map.tour.length-1);
  focusPlace(map.places.find(place => place.id === map.tour[tour]));
  toggleMenu(false);
}

function allUden() {
  ++moving;
  tour = -1;
  selection = null;
  tiltTo();
  $("selected-card").hidden = true;
  const [w,h] = viewInfo().size;
  move(w/2,h/2,fit(),true);
  updateURL();
}

function commitView(look) {
  ++moving;
  const anchor = selection ? project(...selection.xyz) : null;
  const nearby = anchor && Math.hypot(anchor[0]-camera.x,anchor[1]-camera.y)*camera.zoom < 185;
  const elevation = nearby ? selection.xyz[2] : 18;
  const centre = unproject(camera.x,camera.y,elevation);
  compassAngle += (look-azimuth+360)%360;
  azimuth = look;
  [camera.x,camera.y] = project(...centre,elevation);
  heading();
  obtainTraffic(azimuth);
  updateURL();
  if (scheduled) cancelAnimationFrame(scheduled);
  paint();
}

function groundTurn(degrees) {
  return `scaleY(.5) rotate(${degrees}deg) scaleY(2)`;
}

async function changeView() {
  if (turning || map.views.length < 2) return;
  const look = map.views[(map.views.indexOf(azimuth)+1)%map.views.length];
  if (reducedMotion || deterministic) {
    commitView(look);
    return;
  }
  turning = true;
  tiltTo();
  try {
    await tile(map.layers[look].levels.length-1,0,0,look).decode();
  } catch {
    signal("Deze kijkrichting kon niet worden geladen.");
    turning = false;
    return;
  }

  // Hold the old view over the new tiles for a short turn about the camera centre.
  turnPreview.width = terrain.width;
  turnPreview.height = terrain.height;
  const still = turnPreview.getContext("2d");
  still.drawImage(terrain,0,0);
  still.drawImage(overlay,0,0);
  turnPreview.hidden = false;
  stage.classList.add("turning");
  commitView(look);
  const rotation = MOTION.turnAngle;
  const timing = {duration:MOTION.turnTime,easing:"cubic-bezier(.27,.72,.24,1)",fill:"both"};
  const departing = turnPreview.animate([
    {transform:groundTurn(0),opacity:1},
    {transform:groundTurn(rotation*.6),opacity:.86,offset:.34},
    {transform:groundTurn(rotation),opacity:0,offset:.74},
    {transform:groundTurn(rotation),opacity:0},
  ],timing);
  const arriving = mapPlane.animate([
    {transform:groundTurn(-rotation)},
    {transform:groundTurn(-rotation*.62),offset:.30},
    {transform:groundTurn(0)},
  ],timing);
  await Promise.allSettled([departing.finished,arriving.finished]);
  turnPreview.hidden = true;
  departing.cancel();
  arriving.cancel();
  stage.classList.remove("turning");
  turning = false;
}

function togglePlaces(show) {
  $("discovery").hidden = !show;
  $("toggle-places").setAttribute("aria-expanded",String(show));
  if (show) {
    $("selected-card").hidden = true;
    tour = -1;
    updateURL();
  }
}

function toggleMenu(show) {
  document.body.classList.toggle("menu-open",show);
  $("mobile-menu").setAttribute("aria-expanded",String(show));
}

const normalize = text => text.toLowerCase().normalize("NFD").replace(/\p{Diacritic}/gu,"").trim();

function showResults() {
  const results = $("results");
  const value = normalize($("search").value);
  results.replaceChildren();
  if (!value) {
    results.hidden = true;
    return;
  }
  const places = map.places.filter(p => normalize(`${p.name} ${p.address} ${p.area} ${p.kind}`).includes(value));
  const streets = map.streets.filter(([street]) => normalize(street).includes(value)).slice(0,10);
  const matches = [...places.map(place => [place.name,place.kind,() => go(place.id)]),
    ...streets.map(([name,x,y,z]) => [name,"Straat",() => {
      tour = -1;
      selection = null;
      $("selected-card").hidden = true;
      move(...project(x,y,z),.87);
      const url = new URL(location.href);
      url.hash = "";
      url.searchParams.set("rd",`${x},${y},${z}`);
      history.replaceState(null,"",url);
    }])].slice(0,12);
  for (const [name,kind,action] of matches) {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.className = "result-row";
    const title = document.createElement("strong");
    title.textContent = name;
    const type = document.createElement("small");
    type.textContent = kind;
    button.append(title,type);
    button.addEventListener("click",() => {
      $("search").value = "";
      results.hidden = true;
      action();
      stage.focus({preventScroll:true});
    });
    li.append(button);
    results.append(li);
  }
  if (!matches.length) {
    const empty = document.createElement("li");
    empty.className = "no-results";
    empty.textContent = "Geen plek of straat gevonden.";
    results.append(empty);
  }
  results.hidden = false;
}

function makePlaces() {
  for (const place of map.places) {
    const marker = document.createElement("button");
    marker.className = place.id === map.home ? "marker home" : "marker";
    marker.dataset.place = place.id;
    marker.innerHTML = svg(place.id === map.home ? "pin" : place.icon);
    marker.append(document.createTextNode(place.name));
    marker.addEventListener("click",() => go(place.id));
    $("markers").append(marker);
    if (place.id === map.home) continue;
    const li = document.createElement("li");
    const row = document.createElement("button");
    row.className = "place-row";
    row.dataset.place = place.id;
    row.innerHTML = `<span class="place-icon">${svg(place.icon)}</span><span><strong></strong><small></small></span>${svg("up")}`;
    row.querySelector("strong").textContent = place.name;
    row.querySelector("small").textContent = place.kind;
    row.addEventListener("click",() => go(place.id));
    li.append(row);
    $("places").append(li);
  }
}

function pointersCentre() {
  const [a,b] = pointers.values();
  return b ? [(a.x+b.x)/2,(a.y+b.y)/2,Math.hypot(a.x-b.x,a.y-b.y)] : [a.x,a.y,0];
}

function holdPointer(event) {
  if (turning || event.target.closest("button,input,.selected-card,.search-results") || event.button > 0) return;
  if (document.body.classList.contains("menu-open")) {
    toggleMenu(false);
    return;
  }
  const box = stage.getBoundingClientRect();
  pointers.set(event.pointerId,{x:event.clientX-box.left,y:event.clientY-box.top});
  stage.setPointerCapture(event.pointerId);
  dragOrigin = pointersCentre();
  ++moving;
  stage.classList.add("dragging");
  $("results").hidden = true;
}

function movePointer(event) {
  if (!pointers.has(event.pointerId)) return;
  const box = stage.getBoundingClientRect();
  pointers.set(event.pointerId,{x:event.clientX-box.left,y:event.clientY-box.top});
  const [x,y,distance] = pointersCentre();
  const [oldX,oldY,oldDistance] = dragOrigin;
  camera.x -= (x-oldX)/camera.zoom;
  camera.y -= (y-oldY)/camera.zoom;
  const [w,h] = viewInfo().size;
  camera.x = clamp(camera.x,-w*.16,w*1.16);
  camera.y = clamp(camera.y,-h*.16,h*1.16);
  if (distance && oldDistance) setZoom(camera.zoom*distance/oldDistance,x,y);
  dragOrigin = [x,y,distance];
  schedule();
}

function releasePointer(event) {
  if (!pointers.delete(event.pointerId)) return;
  if (!pointers.size) stage.classList.remove("dragging");
  else dragOrigin = pointersCentre();
}

async function readJSON(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.json();
}

function controls() {
  const bind = (id,callback) => $(id).addEventListener("click",callback);
  for (const id of ["home","brand-home"]) bind(id,()=>go(map.home,false));
  bind("venue-go",()=>go(map.home));
  bind("overview",allUden);
  bind("rotate",changeView);
  bind("compass",changeView);
  bind("zoom-in",()=>setZoom(camera.zoom*1.36));
  bind("zoom-out",()=>setZoom(camera.zoom/1.36));
  bind("mobile-menu",()=>toggleMenu(!document.body.classList.contains("menu-open")));
  bind("mobile-close",()=>toggleMenu(false));
  bind("toggle-places",()=>togglePlaces($("discovery").hidden));
  bind("night",()=>{
    night = !night;
    $("night").setAttribute("aria-pressed",String(night));
    stage.classList.toggle("night",night);
    schedule();
  });
  bind("paths",async()=>{
    showPaths = !showPaths;
    $("paths").setAttribute("aria-pressed",String(showPaths));
    try {
      if (showPaths && !paths.length) paths = await readJSON("paths.json");
    } catch {
      signal("Paden konden niet worden geladen.");
    }
    schedule();
  });
  bind("start-tour",()=>startTour(0));
  bind("tour-back",()=>startTour(tour-1));
  bind("tour-next",()=>startTour(tour+1));
  bind("close-card",()=>{
    $("selected-card").hidden = true;
    tour = -1;
    updateURL();
  });
  for (const id of ["sources","map-sources"]) bind(id,()=>$("credits").showModal());
  bind("share",async()=>{
    const url = new URL(location.href);
    if ($("selected-card").hidden) {
      const [x,y] = unproject(camera.x,camera.y);
      url.hash = "";
      url.searchParams.set("rd",`${x.toFixed(2)},${y.toFixed(2)},18`);
      url.searchParams.set("zoom",camera.zoom.toFixed(3));
    }
    try {
      await navigator.clipboard.writeText(url);
      signal("Link gekopieerd");
    } catch {
      history.replaceState(null,"",url);
      signal("Deel de link uit de adresbalk");
    }
  });
  bind("mini",event=>{
    const rect = mini.getBoundingClientRect();
    const [left,top,w,h] = minimapRect;
    const x = event.clientX ? ((event.clientX-rect.left)*mini.width/rect.width-left)/w : .5;
    const y = event.clientY ? ((event.clientY-rect.top)*mini.height/rect.height-top)/h : .5;
    const [mw,mh] = viewInfo().size;
    move(clamp(x,0,1)*mw,clamp(y,0,1)*mh,Math.max(camera.zoom,fit()*2));
  });

  $("search").addEventListener("input",showResults);
  $("search").addEventListener("keydown",event=>{
    if (event.key === "Escape") $("results").hidden = true;
    if (event.key === "ArrowDown" || event.key === "Enter") {
      const first = $("results").querySelector("button");
      if (!first) return;
      event.preventDefault();
      if (event.key === "Enter") first.click();
      else first.focus();
    }
  });
  $("results").addEventListener("keydown",event=>{
    const rows = [...$("results").querySelectorAll("button")];
    const index = rows.indexOf(document.activeElement);
    if (event.key === "ArrowDown") rows[Math.min(index+1,rows.length-1)]?.focus();
    if (event.key === "ArrowUp") (rows[index-1] || $("search")).focus();
    if (event.key === "Escape") {$("results").hidden = true; $("search").focus();}
    if (event.key.startsWith("Arrow")) event.preventDefault();
  });
  stage.addEventListener("wheel",event=>{
    if (event.target.closest(".search-results,.selected-card")) return;
    event.preventDefault();
    if (turning) return;
    const rect = stage.getBoundingClientRect();
    const delta = event.deltaY*(event.deltaMode ? 22 : 1);
    setZoom(camera.zoom*Math.exp(-delta*.0019),event.clientX-rect.left,event.clientY-rect.top);
  },{passive:false});
  stage.addEventListener("pointerdown",holdPointer);
  stage.addEventListener("pointermove",movePointer);
  stage.addEventListener("pointermove",followPointer);
  stage.addEventListener("pointerleave",()=>tiltTo());
  stage.addEventListener("lostpointercapture",releasePointer);
  stage.addEventListener("pointerup",releasePointer);
  stage.addEventListener("pointercancel",releasePointer);

  window.addEventListener("keydown",event=>{
    if ($("credits").open || event.target.matches("input") || event.ctrlKey || event.metaKey) return;
    if (event.key === "/") {event.preventDefault(); $("search").focus(); return;}
    if (event.key === "Escape") {toggleMenu(false); $("selected-card").hidden = true; return;}
    if (event.key === "+" || event.key === "=") setZoom(camera.zoom*1.36);
    else if (event.key === "-") setZoom(camera.zoom/1.36);
    else if (event.key === "Home") go(map.home,false);
    else if (event.target === stage && event.key.startsWith("Arrow")) {
      const moves = {ArrowUp:[0,-80],ArrowDown:[0,80],ArrowLeft:[-80,0],ArrowRight:[80,0]};
      const [x,y] = moves[event.key] || [0,0];
      move(camera.x+x/camera.zoom,camera.y+y/camera.zoom,camera.zoom,false);
    } else return;
    event.preventDefault();
  });
}

function restore() {
  const hash = location.hash.slice(1);
  const home = map.places.find(place => place.id === map.home);
  const match = map.places.find(place => place.id === hash);
  const steps = /^rondleiding-(\d+)$/.exec(hash);
  const position = query.get("rd")?.split(",").map(Number);
  if (steps) {
    tour = clamp(Number(steps[1])-1,0,map.tour.length-1);
    focusPlace(map.places.find(place => place.id === map.tour[tour]),{fly:false,write:false});
  } else if (match) focusPlace(match,{fly:false,write:false});
  else if (position?.length === 3 && position.every(Number.isFinite)
    && position[0]>=map.bounds[0] && position[0]<=map.bounds[2]
    && position[1]>=map.bounds[1] && position[1]<=map.bounds[3]) {
    move(...project(...position),clamp(Number(query.get("zoom")) || .86,fit()*.7,4.35),false);
  } else focusPlace(home,{story:false,fly:false,write:false});
}

try {
  map = await readJSON(release ? `map.json?v=${release}` : "map.json");
  const requested = Number(query.get("view"));
  azimuth = map.views.includes(requested) ? requested : map.views[0];
  compassAngle = azimuth;
  sizeCanvases();
  makePlaces();
  controls();
  heading();
  restore();
  obtainTraffic(azimuth);
  new ResizeObserver(sizeCanvases).observe(stage);
  if (!deterministic && !reducedMotion) {
    let last = 0;
    const animate = now => {
      if (now-last > 35 && !document.hidden) {last = now; paintEffects(now);}
      requestAnimationFrame(animate);
    };
    requestAnimationFrame(animate);
  }
} catch (error) {
  $("status").textContent = "De kaart kon niet worden geladen.";
  console.error(error);
}
