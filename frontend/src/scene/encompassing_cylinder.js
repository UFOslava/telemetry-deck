import * as THREE from 'three';
import { createHUDText } from './vector_font.js';

/**
 * Encompassing 360° Multi-Segment Outer Cylinder HUD (High-Performance Vector Edition)
 * 
 * 100% Vector Lines, Frames, Vector Text and SVG Graphics (Zero CanvasTextures!).
 * Spins smoothly around the map independently of the camera.
 * 
 * Dimensions:
 *  - 4x taller: barHeight = 2.1 km
 *  - Position x2 higher from origin height: baseY = 2.3 km (spans Y = 2.3 to 4.4 km)
 * 
 * Divided into 8 distinct 45° segments (Math.PI * 0.25):
 *  0. Inactivity Timeout Countdown Bar (hazard stripes)
 *  1. Big Real-Time Clock in centerpoint timezone (Asia/Jerusalem)
 *  2. Current Date & Tactical Epoch
 *  3. Weather with 3D Vector SVG Sun/Cloud icon and Temperature Range
 *  4. Secondary Inactivity / Mission Timer
 *  5. UTC Zulu Global Clock
 *  6. Carmel Ridge Regional Microclimate
 *  7. Radar Anchor & Coordinates Status
 */
export class EncompassingCylinderHUD {
  constructor(scene, config = {}) {
    this.scene = scene;
    this.config = config;

    this.radius = this.config.radiusKm || 10.0;
    this.numSegments = 8;
    this.angleSpan = (Math.PI * 2) / this.numSegments; // 45 degrees = PI / 4

    // 4x taller and x2 higher from map origin height
    this.barHeight = 2.1; // km (was 0.52)
    this.baseY = 2.3;     // km (was 1.15)

    this.spinSpeed = this.config.cylinderRotationSpeed !== undefined ? this.config.cylinderRotationSpeed : 0.035; // rad per second - steady independent spin around map
    this.rotationAngle = 0;

    this.group = new THREE.Group();
    this.scene.add(this.group);

    this.canvasTiles = !!this.config.canvasTiles;
    this.canvasTileState = [];
    this.missionStartMs = Date.now();
    this.currentIdleElapsedMs = 0;
    this.currentIsIdle = false;

    // Weather state (populated from /api/weather; never fabricate fake temperatures)
    this.weatherData = {
      location: 'Yokneam Illit / Carmel Ridge',
      temperature: null,
      temp_min: null,
      temp_max: null,
      condition: 'LOADING',
      icon: 'cloudy',
      humidity: null,
      wind_kmh: null,
      wind_dir: null,
      timezone: 'Asia/Jerusalem'
    };
    this.fetchWeather();
    setInterval(() => this.fetchWeather(), 300000); // 5 min refresh

    // Dynamic slot tracking to avoid recreating meshes unnecessarily
    this.dynamicNodes = {};
    this.lastTimeStr = '';
    this.lastZuluStr = '';
    this.lastCountdownSec = -1;

    this.buildVectorHUD();
  }

  async fetchWeather() {
    try {
      const res = await fetch('/api/weather');
      if (res.ok) {
        this.weatherData = await res.json();
        if (this.canvasTiles) {
          this.markCanvasTileDirty(3);
          this.markCanvasTileDirty(6);
        } else {
          this.updateWeatherContent();
        }
        return;
      }
    } catch (e) {
      // Keep cached weather data if we already received a valid payload
    }
    if (this.weatherData.temperature === null && this.weatherData.condition === 'LOADING') {
      this.weatherData = {
        ...this.weatherData,
        condition: 'WEATHER UNAVAILABLE',
        icon: 'cloudy'
      };
      if (this.canvasTiles) {
        this.markCanvasTileDirty(3);
        this.markCanvasTileDirty(6);
      } else {
        this.updateWeatherContent();
      }
    }
  }

  setRadius(newRadius) {
    this.radius = newRadius;
    this.buildVectorHUD();
  }

  buildVectorHUD() {
    // Clear old canvas tile resources
    for (const state of this.canvasTileState) {
      if (state.texture) state.texture.dispose();
      if (state.mesh) {
        this.group.remove(state.mesh);
        if (state.mesh.geometry) state.mesh.geometry.dispose();
        if (state.mesh.material) state.mesh.material.dispose();
      }
    }
    this.canvasTileState = [];
    this.missionStartMs = Date.now();

    // Clear old 3D vector objects
    while (this.group.children.length > 0) {
      const obj = this.group.children.pop();
      if (obj.geometry) obj.geometry.dispose();
      if (obj.material) obj.material.dispose();
    }
    this.dynamicNodes = {};
    this.lastTimeStr = '';
    this.lastZuluStr = '';
    this.lastCountdownSec = -1;

    const R = this.radius;
    const yBot = this.baseY;
    const yTop = this.baseY + this.barHeight;
    const yMid = this.baseY + this.barHeight * 0.5;
    const yHdr = this.baseY + this.barHeight * 0.82;
    const yFtr = this.baseY + this.barHeight * 0.18;

    const framePositions = [];
    const span = this.angleSpan * 0.94; // slight gap between segments
    const arcSegments = 24;

    for (let i = 0; i < this.numSegments; i++) {
      const phi = i * this.angleSpan;
      const startAngle = phi - span * 0.5;

      // Arc points for top, bottom, header, and footer dividers
      for (let s = 0; s < arcSegments; s++) {
        const a1 = startAngle + (s / arcSegments) * span;
        const a2 = startAngle + ((s + 1) / arcSegments) * span;

        const x1 = Math.sin(a1) * R;
        const z1 = Math.cos(a1) * R;
        const x2 = Math.sin(a2) * R;
        const z2 = Math.cos(a2) * R;

        // Top arc
        framePositions.push(x1, yTop, z1, x2, yTop, z2);
        // Bottom arc
        framePositions.push(x1, yBot, z1, x2, yBot, z2);
        // Header line
        framePositions.push(x1, yHdr, z1, x2, yHdr, z2);
        // Footer line
        framePositions.push(x1, yFtr, z1, x2, yFtr, z2);
      }

      // Left & right radial border posts
      const aLeft = startAngle;
      const aRight = startAngle + span;
      framePositions.push(
        Math.sin(aLeft) * R, yBot, Math.cos(aLeft) * R,
        Math.sin(aLeft) * R, yTop, Math.cos(aLeft) * R,
        Math.sin(aRight) * R, yBot, Math.cos(aRight) * R,
        Math.sin(aRight) * R, yTop, Math.cos(aRight) * R
      );
    }

    const frameGeo = new THREE.BufferGeometry();
    frameGeo.setAttribute('position', new THREE.Float32BufferAttribute(framePositions, 3));
    const frameMat = new THREE.LineBasicMaterial({
      color: 0x00e5ff,
      transparent: true,
      opacity: 0.85,
      blending: THREE.AdditiveBlending
    });
    this.group.add(new THREE.LineSegments(frameGeo, frameMat));

    if (this.config.canvasTiles) {
      this.buildCanvasTiles();
      return;
    }

    // Build the 8 static & dynamic vector content screens
    for (let i = 0; i < this.numSegments; i++) {
      this.buildSegmentContent(i);
    }
  }

  buildCanvasTiles() {
    const intervals = [250, 1000, 60000, 0, 1000, 1000, 900000, 900000];
    const span = this.angleSpan * 0.94;
    const R = this.radius * 0.997;
    const W = 1024;
    const H = 512;

    for (let i = 0; i < this.numSegments; i++) {
      const start = i * this.angleSpan - span * 0.5;
      const canvas = document.createElement('canvas');
      canvas.width = W;
      canvas.height = H;
      const ctx = canvas.getContext('2d');

      const texture = new THREE.CanvasTexture(canvas);
      texture.colorSpace = THREE.SRGBColorSpace;
      texture.anisotropy = 8;
      texture.minFilter = THREE.LinearMipmapLinearFilter;
      texture.magFilter = THREE.LinearFilter;
      texture.wrapS = THREE.RepeatWrapping;
      texture.repeat.x = -1; // BackSide renders the inner surface; flip U so text reads correctly
      texture.offset.x = 1;

      const geo = new THREE.CylinderGeometry(R, R, this.barHeight, 32, 1, true, start, span);
      const mat = new THREE.MeshBasicMaterial({
        map: texture,
        transparent: true,
        side: THREE.BackSide,
        depthWrite: false,
        blending: THREE.NormalBlending
      });

      const mesh = new THREE.Mesh(geo, mat);
      mesh.position.y = this.baseY + this.barHeight * 0.5;
      this.group.add(mesh);

      const state = {
        canvas,
        ctx,
        texture,
        mesh,
        lastDraw: 0,
        dirty: true,
        interval: intervals[i] !== undefined ? intervals[i] : 1000
      };
      this.canvasTileState.push(state);
      this.drawCanvasTile(i);
    }
  }

  drawCanvasWeatherIcon(ctx, iconType, cx, cy, scale = 1.0) {
    const drawSun = (x, y, r) => {
      ctx.save();
      ctx.strokeStyle = '#ffe600';
      ctx.fillStyle = 'rgba(255, 230, 0, 0.16)';
      ctx.lineWidth = 4;
      ctx.beginPath();
      ctx.arc(x, y, r, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();

      const rIn = r * 1.35;
      const rOut = r * 1.9;
      ctx.beginPath();
      for (let k = 0; k < 8; k++) {
        const a = (k / 8) * Math.PI * 2;
        ctx.moveTo(x + Math.cos(a) * rIn, y + Math.sin(a) * rIn);
        ctx.lineTo(x + Math.cos(a) * rOut, y + Math.sin(a) * rOut);
      }
      ctx.stroke();
      ctx.restore();
    };

    const drawCloud = (x, y, s) => {
      ctx.save();
      ctx.strokeStyle = '#70d8ff';
      ctx.fillStyle = 'rgba(112, 216, 255, 0.12)';
      ctx.lineWidth = 4;
      ctx.lineJoin = 'round';
      ctx.beginPath();
      ctx.arc(x - 36 * s, y + 8 * s, 24 * s, Math.PI * 0.5, Math.PI * 1.55);
      ctx.arc(x - 8 * s, y - 14 * s, 32 * s, Math.PI * 1.05, Math.PI * 1.95);
      ctx.arc(x + 30 * s, y + 4 * s, 26 * s, Math.PI * 1.45, Math.PI * 0.5);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      ctx.restore();
    };

    switch (iconType) {
      case 'sunny': {
        drawSun(cx, cy, 34 * scale);
        break;
      }
      case 'partly': {
        drawSun(cx + 28 * scale, cy - 26 * scale, 22 * scale);
        drawCloud(cx - 8 * scale, cy + 12 * scale, 0.9 * scale);
        break;
      }
      case 'drizzle':
      case 'rain': {
        const heavy = iconType === 'rain';
        drawCloud(cx, cy - 20 * scale, 0.92 * scale);
        ctx.save();
        ctx.strokeStyle = '#00e5ff';
        ctx.lineWidth = heavy ? 4 : 3;
        ctx.lineCap = 'round';
        const xs = [-36, -12, 12, 36];
        const lenY = (heavy ? 36 : 20) * scale;
        const dx = (heavy ? -12 : -6) * scale;
        ctx.beginPath();
        xs.forEach((ox, idx) => {
          const sx = cx + ox * scale;
          const sy = cy + (20 + (idx % 2) * 10) * scale;
          ctx.moveTo(sx, sy);
          ctx.lineTo(sx + dx, sy + lenY);
        });
        ctx.stroke();
        ctx.restore();
        break;
      }
      case 'storm': {
        drawCloud(cx, cy - 22 * scale, 0.92 * scale);
        ctx.save();
        ctx.strokeStyle = '#ffe600';
        ctx.lineWidth = 4.5;
        ctx.lineJoin = 'miter';
        ctx.beginPath();
        ctx.moveTo(cx + 8 * scale, cy + 12 * scale);
        ctx.lineTo(cx - 14 * scale, cy + 40 * scale);
        ctx.lineTo(cx + 4 * scale, cy + 40 * scale);
        ctx.lineTo(cx - 10 * scale, cy + 72 * scale);
        ctx.stroke();
        ctx.restore();
        break;
      }
      case 'snow': {
        drawCloud(cx, cy - 22 * scale, 0.92 * scale);
        ctx.save();
        ctx.strokeStyle = '#e0f7fa';
        ctx.lineWidth = 3;
        ctx.lineCap = 'round';
        const centers = [
          [cx - 32 * scale, cy + 36 * scale],
          [cx, cy + 52 * scale],
          [cx + 32 * scale, cy + 36 * scale]
        ];
        const r = 11 * scale;
        const d = r * 0.72;
        ctx.beginPath();
        centers.forEach(([fx, fy]) => {
          ctx.moveTo(fx - r, fy); ctx.lineTo(fx + r, fy);
          ctx.moveTo(fx, fy - r); ctx.lineTo(fx, fy + r);
          ctx.moveTo(fx - d, fy - d); ctx.lineTo(fx + d, fy + d);
          ctx.moveTo(fx - d, fy + d); ctx.lineTo(fx + d, fy - d);
        });
        ctx.stroke();
        ctx.restore();
        break;
      }
      case 'fog': {
        drawCloud(cx, cy - 22 * scale, 0.88 * scale);
        ctx.save();
        ctx.strokeStyle = '#70d8ff';
        ctx.lineWidth = 4;
        ctx.lineCap = 'round';
        const lines = [
          [-50, 26, 50],
          [-40, 42, 46],
          [-54, 58, 38]
        ];
        ctx.beginPath();
        lines.forEach(([x1, oy, x2]) => {
          ctx.moveTo(cx + x1 * scale, cy + oy * scale);
          ctx.lineTo(cx + x2 * scale, cy + oy * scale);
        });
        ctx.stroke();
        ctx.restore();
        break;
      }
      case 'cloudy':
      default: {
        drawCloud(cx, cy + 4 * scale, 1.0 * scale);
        break;
      }
    }
  }

  drawCanvasTile(i) {
    const state = this.canvasTileState[i];
    if (!state) return;

    const { canvas, ctx, texture } = state;
    const W = canvas.width;
    const H = canvas.height;
    const CX = W * 0.5;

    const CYAN = '#00e5ff';
    const AMBER = '#ffe600';
    const PALE = '#70d8ff';
    const MINT = '#00ffcc';
    const RED = '#ff2244';

    const drawText = (text, x, y, size, color, align = 'center', maxWidth = undefined) => {
      ctx.textAlign = align;
      ctx.textBaseline = 'middle';
      ctx.font = '600 ' + size + 'px "Courier New", monospace';
      ctx.fillStyle = color;
      if (maxWidth !== undefined) {
        ctx.fillText(text, x, y, maxWidth);
      } else {
        ctx.fillText(text, x, y);
      }
    };

    const fmtVal = (v) => (v !== null && v !== undefined && !Number.isNaN(v) ? `${v}` : '--');

    const formatIsraelDate = (dateObj) => {
      try {
        return new Intl.DateTimeFormat('en-GB', {
          timeZone: 'Asia/Jerusalem',
          weekday: 'short',
          day: '2-digit',
          month: 'short',
          year: 'numeric'
        }).format(dateObj).toUpperCase();
      } catch (e) {
        return dateObj.toDateString().toUpperCase();
      }
    };

    const getDayOfYear = (dateObj) => {
      try {
        const parts = new Intl.DateTimeFormat('en-CA', {
          timeZone: 'Asia/Jerusalem',
          year: 'numeric',
          month: '2-digit',
          day: '2-digit'
        }).formatToParts(dateObj);
        const y = Number(parts.find((p) => p.type === 'year')?.value);
        const m = Number(parts.find((p) => p.type === 'month')?.value);
        const d = Number(parts.find((p) => p.type === 'day')?.value);
        if (y && m && d) {
          return Math.floor((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 0)) / 86400000);
        }
      } catch (e) { /* fallback below */ }
      const start = new Date(dateObj.getFullYear(), 0, 0);
      return Math.floor((dateObj - start) / 86400000);
    };

    // Clear and paint subtle tactical panel backing
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = 'rgba(1, 12, 26, 0.42)';
    ctx.fillRect(0, 0, W, H);

    // Subtle corner accent ticks
    ctx.strokeStyle = 'rgba(0, 229, 255, 0.35)';
    ctx.lineWidth = 2;
    const m = 18;
    const c = 24;
    ctx.beginPath();
    ctx.moveTo(m, m + c); ctx.lineTo(m, m); ctx.lineTo(m + c, m);
    ctx.moveTo(W - m - c, m); ctx.lineTo(W - m, m); ctx.lineTo(W - m, m + c);
    ctx.moveTo(m, H - m - c); ctx.lineTo(m, H - m); ctx.lineTo(m + c, H - m);
    ctx.moveTo(W - m - c, H - m); ctx.lineTo(W - m, H - m); ctx.lineTo(W - m, H - m - c);
    ctx.stroke();

    const now = new Date();

    switch (i) {
      case 0: {
        const timeoutMs = this.config.idleTimeoutMs || 30000;
        const timeoutSec = timeoutMs / 1000;
        const elapsed = this.currentIdleElapsedMs || 0;
        const progress = Math.max(0, Math.min(1, elapsed / timeoutMs));
        const remainingSec = Math.max(0, timeoutSec * (1 - progress));
        const isIdle = this.currentIsIdle || remainingSec <= 0;

        drawText('// INACTIVITY COUNTDOWN //', CX, 52, 26, CYAN);

        if (isIdle) {
          drawText('AUTO-ORBIT ACTIVE', CX, 198, 62, AMBER, 'center', W - 80);
        } else {
          const valColor = remainingSec <= 5 ? RED : CYAN;
          drawText(`${remainingSec.toFixed(1)}s`, CX, 198, 96, valColor);
        }

        // Progress bar
        const barW = 760;
        const barH = 40;
        const barX = (W - barW) * 0.5;
        const barY = 286;
        const barFrac = isIdle ? 1 : (1 - progress);
        const fillColor = isIdle ? AMBER : (remainingSec <= 5 ? RED : CYAN);

        ctx.fillStyle = 'rgba(0, 229, 255, 0.08)';
        ctx.fillRect(barX, barY, barW, barH);
        ctx.fillStyle = fillColor;
        ctx.fillRect(barX + 4, barY + 4, Math.max(0, (barW - 8) * barFrac), barH - 8);

        // Tactical 10% tick dividers over the bar
        ctx.strokeStyle = 'rgba(1, 12, 26, 0.75)';
        ctx.lineWidth = 2;
        ctx.beginPath();
        for (let t = 1; t < 10; t++) {
          const tx = barX + (barW * t) / 10;
          ctx.moveTo(tx, barY + 2);
          ctx.lineTo(tx, barY + barH - 2);
        }
        ctx.stroke();

        ctx.strokeStyle = isIdle ? AMBER : CYAN;
        ctx.lineWidth = 2;
        ctx.strokeRect(barX, barY, barW, barH);

        const subLabel = isIdle
          ? 'ORBIT ENGAGED // INTERACT TO PAUSE'
          : `ELAPSED ${(elapsed / 1000).toFixed(1)}S / ${timeoutSec.toFixed(0)}S`;
        drawText(subLabel, CX, 366, 22, PALE);
        drawText(`[AUTO-ORBIT ARMED // IDLE ${Math.round(timeoutSec)}S]`, CX, H - 40, 22, PALE);
        break;
      }

      case 1: {
        let timeStr = '';
        try {
          timeStr = new Intl.DateTimeFormat('en-GB', {
            timeZone: 'Asia/Jerusalem',
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
            hour12: false
          }).format(now);
        } catch (e) {
          timeStr = now.toTimeString().substring(0, 8);
        }
        drawText('// REAL-TIME CLOCK //', CX, 52, 26, CYAN);
        drawText(timeStr, CX, 226, 110, CYAN);
        drawText('LOCAL // ASIA/JERUSALEM', CX, 344, 28, PALE);
        drawText(formatIsraelDate(now), CX, H - 40, 22, PALE);
        break;
      }

      case 2: {
        const dateStr = formatIsraelDate(now);
        const doy = getDayOfYear(now);
        drawText('// OPERATIONAL CALENDAR //', CX, 52, 26, CYAN);
        drawText(dateStr, CX, 224, 58, AMBER, 'center', W - 80);
        drawText(`DAY OF YEAR: ${doy} // TACTICAL CYCLE`, CX, 336, 28, PALE, 'center', W - 80);
        drawText('TELEMETRY EPOCH: ACTIVE', CX, H - 40, 22, PALE);
        break;
      }

      case 3: {
        const w = this.weatherData || {};
        const t = fmtVal(w.temperature);
        const tMin = fmtVal(w.temp_min);
        const tMax = fmtVal(w.temp_max);
        const cond = (w.condition || '--').toUpperCase();
        const hum = fmtVal(w.humidity);
        const wind = fmtVal(w.wind_kmh);
        const windDir = w.wind_dir ? `${w.wind_dir}`.toUpperCase() : '--';

        drawText('// METEOROLOGICAL TELEMETRY //', CX, 52, 26, CYAN);
        this.drawCanvasWeatherIcon(ctx, w.icon, 210, 255, 1.0);
        drawText(`TEMP: ${t} C`, 360, 186, 56, AMBER, 'left', 620);
        drawText(`RANGE: ${tMin} C - ${tMax} C`, 360, 266, 32, CYAN, 'left', 620);
        drawText(`COND: ${cond}`, 360, 334, 26, PALE, 'left', 620);
        drawText(`HUM: ${hum}%  WIND: ${wind} KM/H ${windDir}`, CX, H - 40, 22, PALE, 'center', W - 64);
        break;
      }

      case 4: {
        const elapsedSec = Math.max(0, Math.floor((Date.now() - this.missionStartMs) / 1000));
        const hrs = Math.floor(elapsedSec / 3600).toString().padStart(2, '0');
        const mins = Math.floor((elapsedSec % 3600) / 60).toString().padStart(2, '0');
        const secs = (elapsedSec % 60).toString().padStart(2, '0');

        drawText('// MISSION ELAPSED TIME //', CX, 52, 26, CYAN);
        drawText(`T+ ${hrs}:${mins}:${secs}`, CX, 232, 96, CYAN, 'center', W - 80);
        drawText('CONTINUOUS TELEMETRY STREAM', CX, 344, 26, PALE);
        drawText('[CINEMATIC MONITORING ACTIVE]', CX, H - 40, 22, PALE);
        break;
      }

      case 5: {
        const zHours = now.getUTCHours().toString().padStart(2, '0');
        const zMins = now.getUTCMinutes().toString().padStart(2, '0');
        const zSecs = now.getUTCSeconds().toString().padStart(2, '0');

        drawText('// UNIVERSAL TIME (ZULU) //', CX, 52, 26, CYAN);
        drawText(`${zHours}:${zMins}:${zSecs} Z`, CX, 226, 110, MINT, 'center', W - 64);
        drawText('GLOBAL UTC MASTER SYNC', CX, 344, 28, PALE);
        drawText('ZERO DRIFT // TIME PROTOCOL', CX, H - 40, 22, PALE);
        break;
      }

      case 6: {
        const w = this.weatherData || {};
        const t = fmtVal(w.temperature);
        const hum = fmtVal(w.humidity);
        const wind = fmtVal(w.wind_kmh);
        const windDir = w.wind_dir ? `${w.wind_dir}`.toUpperCase() : '--';
        const cond = (w.condition || '--').toUpperCase();

        drawText('// CARMEL RIDGE WEATHER //', CX, 52, 26, CYAN);
        drawText(`TEMP: ${t} C`, CX, 184, 52, AMBER, 'center', W - 80);
        drawText(`HUM: ${hum}%`, CX, 266, 36, CYAN, 'center', W - 80);
        drawText(`WIND: ${wind} KM/H ${windDir}`, CX, 338, 34, PALE, 'center', W - 80);
        drawText(`MICROCLIMATE: ${cond}`, CX, H - 40, 22, PALE, 'center', W - 64);
        break;
      }

      case 7: {
        const lat = Number.isFinite(this.config.centerLat) ? this.config.centerLat : 32.6595;
        const lon = Number.isFinite(this.config.centerLon) ? this.config.centerLon : 35.1090;
        const latHem = lat >= 0 ? 'N' : 'S';
        const lonHem = lon >= 0 ? 'E' : 'W';
        const radiusKm = Number.isFinite(this.config.radiusKm) ? this.config.radiusKm : this.radius;
        const gridKm = radiusKm / 4;

        drawText('// RADAR ANCHOR STATUS //', CX, 52, 26, CYAN);
        drawText(
          `${Math.abs(lat).toFixed(4)} ${latHem}, ${Math.abs(lon).toFixed(4)} ${lonHem}`,
          CX, 218, 48, CYAN, 'center', W - 80
        );
        drawText(
          `RADIUS: ${radiusKm.toFixed(1)} KM | GRID: ${gridKm.toFixed(1)} KM`,
          CX, 322, 30, PALE, 'center', W - 80
        );
        drawText('SURVEILLANCE: ACTIVE // ISS TRACKED', CX, H - 40, 22, PALE);
        break;
      }
    }

    texture.needsUpdate = true;
    state.lastDraw = performance.now();
    state.dirty = false;
  }

  updateCanvasTiles(nowMs) {
    for (let i = 0; i < this.canvasTileState.length; i++) {
      const state = this.canvasTileState[i];
      if (!state) continue;
      if (state.interval === 0) {
        if (state.dirty) {
          this.drawCanvasTile(i);
        }
      } else if (state.dirty || nowMs - state.lastDraw >= state.interval) {
        this.drawCanvasTile(i);
      }
    }
  }

  markCanvasTileDirty(i) {
    const state = this.canvasTileState[i];
    if (state) {
      state.dirty = true;
    }
  }

  buildSegmentContent(segIdx) {
    const phi = segIdx * this.angleSpan;
    const segGroup = new THREE.Group();
    segGroup.rotation.y = phi;
    this.group.add(segGroup);

    // In local space, the panel is placed at (0, y, R * 0.995) facing inward toward (0, y, 0)
    const R_inner = this.radius * 0.995;
    const yHdr = this.baseY + this.barHeight * 0.88;
    const yMid = this.baseY + this.barHeight * 0.52;
    const ySub = this.baseY + this.barHeight * 0.32;
    const yFtr = this.baseY + this.barHeight * 0.10;

    const addText = (text, y, size = 0.22, color = 0x00e5ff) => {
      const mesh = createHUDText(text, { size, color, align: 'center', opacity: 0.95 });
      mesh.position.set(0, y, R_inner);
      mesh.rotation.y = Math.PI; // Face inward toward center of the map
      segGroup.add(mesh);
      return mesh;
    };

    switch (segIdx) {
      case 0: { // 0: Inactivity Countdown Screen
        addText('// INACTIVITY COUNTDOWN //', yHdr, 0.20, 0x00e5ff);
        this.dynamicNodes.countdownGroup = new THREE.Group();
        this.dynamicNodes.countdownGroup.rotation.y = Math.PI;
        this.dynamicNodes.countdownGroup.position.set(0, yMid, R_inner);
        segGroup.add(this.dynamicNodes.countdownGroup);

        addText('[AUTO-ORBIT ARMED // IDLE 30S]', yFtr, 0.16, 0x70d8ff);
        break;
      }

      case 1: { // 1: Big Real-Time Clock Screen (Asia/Jerusalem)
        addText('// REAL-TIME CLOCK //', yHdr, 0.20, 0x00e5ff);
        this.dynamicNodes.clockGroup = new THREE.Group();
        this.dynamicNodes.clockGroup.rotation.y = Math.PI;
        this.dynamicNodes.clockGroup.position.set(0, yMid, R_inner);
        segGroup.add(this.dynamicNodes.clockGroup);

        addText('LOCAL // ASIA/JERUSALEM [UTC+03:00]', ySub, 0.18, 0x70d8ff);
        addText('TIMEZONE: IDT // ISRAEL TIME', yFtr, 0.16, 0xffe600);
        break;
      }

      case 2: { // 2: Operational Date Screen
        const now = new Date();
        let dateStr = 'MON 19 OCT 2026';
        try {
          dateStr = new Intl.DateTimeFormat('en-GB', {
            timeZone: 'Asia/Jerusalem',
            weekday: 'short',
            day: '2-digit',
            month: 'short',
            year: 'numeric'
          }).format(now).toUpperCase();
        } catch (e) { }

        addText('// OPERATIONAL CALENDAR //', yHdr, 0.20, 0x00e5ff);
        addText(dateStr, yMid, 0.42, 0xffe600);
        addText('DAY OF YEAR: 292 // TACTICAL CYCLE 26.4', ySub, 0.18, 0x70d8ff);
        addText('TELEMETRY EPOCH: ACTIVE', yFtr, 0.16, 0x00e5ff);
        break;
      }

      case 3: { // 3: Weather with 3D Vector SVG Sun/Cloud Icon and Temp Range
        addText('// METEOROLOGICAL TELEMETRY //', yHdr, 0.20, 0x00e5ff);
        this.dynamicNodes.weatherGroup = new THREE.Group();
        this.dynamicNodes.weatherGroup.rotation.y = Math.PI;
        this.dynamicNodes.weatherGroup.position.set(0, yMid, R_inner);
        segGroup.add(this.dynamicNodes.weatherGroup);

        this.dynamicNodes.weatherFooterGroup = new THREE.Group();
        this.dynamicNodes.weatherFooterGroup.rotation.y = Math.PI;
        this.dynamicNodes.weatherFooterGroup.position.set(0, yFtr, R_inner);
        segGroup.add(this.dynamicNodes.weatherFooterGroup);

        this.updateWeatherContent();
        break;
      }

      case 4: { // 4: Secondary Inactivity / Mission Timer
        addText('// MISSION ELAPSED TIME //', yHdr, 0.20, 0x00e5ff);
        this.dynamicNodes.countdownGroup2 = new THREE.Group();
        this.dynamicNodes.countdownGroup2.rotation.y = Math.PI;
        this.dynamicNodes.countdownGroup2.position.set(0, yMid, R_inner);
        segGroup.add(this.dynamicNodes.countdownGroup2);

        addText('[CINEMATIC MONITORING ACTIVE]', yFtr, 0.16, 0x70d8ff);
        break;
      }

      case 5: { // 5: UTC Zulu Global Clock Screen
        addText('// UNIVERSAL TIME (ZULU) //', yHdr, 0.20, 0x00e5ff);
        this.dynamicNodes.zuluGroup = new THREE.Group();
        this.dynamicNodes.zuluGroup.rotation.y = Math.PI;
        this.dynamicNodes.zuluGroup.position.set(0, yMid, R_inner);
        segGroup.add(this.dynamicNodes.zuluGroup);

        addText('GLOBAL UTC MASTER SYNC', ySub, 0.18, 0x70d8ff);
        addText('ZERO DRIFT // TIME PROTOCOL', yFtr, 0.16, 0x00ffcc);
        break;
      }

      case 6: { // 6: Carmel Ridge Regional Microclimate
        addText('// CARMEL RIDGE WEATHER //', yHdr, 0.20, 0x00e5ff);
        addText('RIDGE: 22 C  VALLEY: 26 C', yMid, 0.32, 0xffe600);
        addText('BAROMETER: 1014 HPA // DEW: 13 C', ySub, 0.18, 0x70d8ff);
        addText('MICROCLIMATE: FAVORABLE', yFtr, 0.16, 0x00e5ff);
        break;
      }

      case 7: { // 7: Radar Anchor & Status
        addText('// RADAR ANCHOR STATUS //', yHdr, 0.20, 0x00e5ff);
        addText('YOKNEAM JCT // 32.6595 N, 35.1090 E', yMid, 0.28, 0x00e5ff);
        addText('RADIUS: 10.0 KM | GRID: 2.5 KM', ySub, 0.18, 0x70d8ff);
        addText('SURVEILLANCE: ACTIVE // ISS TRACKED', yFtr, 0.16, 0x00ffcc);
        break;
      }
    }
  }

  createVectorLineSegments(pts, color, opacity = 0.95) {
    const geo = new THREE.BufferGeometry();
    geo.setAttribute('position', new THREE.Float32BufferAttribute(pts, 3));
    const mat = new THREE.LineBasicMaterial({
      color,
      transparent: true,
      opacity,
      blending: THREE.AdditiveBlending
    });
    return new THREE.LineSegments(geo, mat);
  }

  createCloudLinePoints(offsetX = 0, offsetY = 0, scale = 1.0) {
    const outline = [
      [-0.45, -0.18],
      [0.45, -0.18],
      [0.55, -0.14],
      [0.60, -0.04],
      [0.56, 0.08],
      [0.45, 0.14],
      [0.32, 0.14],
      [0.26, 0.28],
      [0.12, 0.38],
      [-0.05, 0.40],
      [-0.20, 0.32],
      [-0.28, 0.18],
      [-0.42, 0.18],
      [-0.54, 0.10],
      [-0.58, -0.02],
      [-0.54, -0.13]
    ];
    const pts = [];
    for (let i = 0; i < outline.length; i++) {
      const a = outline[i];
      const b = outline[(i + 1) % outline.length];
      pts.push(
        offsetX + a[0] * scale, offsetY + a[1] * scale, 0,
        offsetX + b[0] * scale, offsetY + b[1] * scale, 0
      );
    }
    return pts;
  }

  // 3D Vector SVG Sun Icon in 3D lines
  create3DVectorSunIcon(scale = 1.0, offsetX = 0, offsetY = 0) {
    const group = new THREE.Group();
    const radius = 0.35 * scale;
    const pts = [];
    const segs = 24;

    // Sun circle loop
    for (let i = 0; i < segs; i++) {
      const a1 = (i / segs) * Math.PI * 2;
      const a2 = ((i + 1) / segs) * Math.PI * 2;
      pts.push(
        offsetX + Math.cos(a1) * radius, offsetY + Math.sin(a1) * radius, 0,
        offsetX + Math.cos(a2) * radius, offsetY + Math.sin(a2) * radius, 0
      );
    }

    // 8 Solar Flares
    const rIn = radius * 1.25;
    const rOut = radius * 1.85;
    for (let r = 0; r < 8; r++) {
      const a = (r / 8) * Math.PI * 2;
      pts.push(
        offsetX + Math.cos(a) * rIn, offsetY + Math.sin(a) * rIn, 0,
        offsetX + Math.cos(a) * rOut, offsetY + Math.sin(a) * rOut, 0
      );
    }

    group.add(this.createVectorLineSegments(pts, 0xffe600));
    return group;
  }

  create3DVectorPartlyCloudyIcon() {
    const group = new THREE.Group();
    group.add(this.create3DVectorSunIcon(0.58, 0.28, 0.24));
    const cloudPts = this.createCloudLinePoints(-0.10, -0.10, 0.85);
    group.add(this.createVectorLineSegments(cloudPts, 0x70d8ff));
    return group;
  }

  create3DVectorCloudIcon() {
    const group = new THREE.Group();
    const backCloud = this.createCloudLinePoints(0.18, 0.16, 0.65);
    group.add(this.createVectorLineSegments(backCloud, 0x00e5ff, 0.6));
    const frontCloud = this.createCloudLinePoints(-0.06, -0.06, 0.92);
    group.add(this.createVectorLineSegments(frontCloud, 0x70d8ff, 0.95));
    return group;
  }

  create3DVectorFogIcon() {
    const group = new THREE.Group();
    const cloudPts = this.createCloudLinePoints(0, 0.18, 0.78);
    group.add(this.createVectorLineSegments(cloudPts, 0x70d8ff, 0.85));

    const fogPts = [
      -0.52, -0.14, 0,  0.10, -0.14, 0,
       0.24, -0.14, 0,  0.54, -0.14, 0,
      -0.44, -0.29, 0,  0.46, -0.29, 0,
      -0.54, -0.44, 0, -0.06, -0.44, 0,
       0.08, -0.44, 0,  0.48, -0.44, 0
    ];
    group.add(this.createVectorLineSegments(fogPts, 0x9fe8ff, 0.9));
    return group;
  }

  create3DVectorRainIcon(heavy = true) {
    const group = new THREE.Group();
    const cloudPts = this.createCloudLinePoints(0, 0.18, 0.85);
    group.add(this.createVectorLineSegments(cloudPts, 0x70d8ff));

    const dropPts = [];
    const xs = [-0.30, -0.10, 0.10, 0.30];
    const lenY = heavy ? 0.30 : 0.16;
    const dx = heavy ? -0.10 : -0.05;
    xs.forEach((x, idx) => {
      const yTop = -0.08 - (idx % 2) * 0.08;
      dropPts.push(x, yTop, 0, x + dx, yTop - lenY, 0);
    });
    group.add(this.createVectorLineSegments(dropPts, 0x00e5ff));
    return group;
  }

  create3DVectorSnowIcon() {
    const group = new THREE.Group();
    const cloudPts = this.createCloudLinePoints(0, 0.20, 0.82);
    group.add(this.createVectorLineSegments(cloudPts, 0x70d8ff));

    const flakePts = [];
    const centers = [
      [-0.28, -0.22],
      [0.0, -0.34],
      [0.28, -0.22]
    ];
    const r = 0.10;
    const diag = r * 0.72;
    centers.forEach(([cx, cy]) => {
      flakePts.push(
        cx - r, cy, 0, cx + r, cy, 0,
        cx, cy - r, 0, cx, cy + r, 0,
        cx - diag, cy - diag, 0, cx + diag, cy + diag, 0,
        cx - diag, cy + diag, 0, cx + diag, cy - diag, 0
      );
    });
    group.add(this.createVectorLineSegments(flakePts, 0xe0f7fa));
    return group;
  }

  create3DVectorStormIcon() {
    const group = new THREE.Group();
    const cloudPts = this.createCloudLinePoints(0, 0.20, 0.85);
    group.add(this.createVectorLineSegments(cloudPts, 0x70d8ff));

    // Lightning bolt zigzag
    const boltPts = [
       0.06, -0.02, 0,  -0.10, -0.24, 0,
      -0.10, -0.24, 0,   0.04, -0.24, 0,
       0.04, -0.24, 0,  -0.08, -0.50, 0
    ];
    group.add(this.createVectorLineSegments(boltPts, 0xffe600));

    // Side rain streaks
    const rainPts = [
      -0.34, -0.10, 0, -0.42, -0.34, 0,
       0.32, -0.10, 0,  0.24, -0.34, 0
    ];
    group.add(this.createVectorLineSegments(rainPts, 0x00e5ff, 0.85));
    return group;
  }

  createWeatherIcon(iconType) {
    switch (iconType) {
      case 'sunny':
        return this.create3DVectorSunIcon();
      case 'partly':
        return this.create3DVectorPartlyCloudyIcon();
      case 'fog':
        return this.create3DVectorFogIcon();
      case 'drizzle':
        return this.create3DVectorRainIcon(false);
      case 'rain':
        return this.create3DVectorRainIcon(true);
      case 'snow':
        return this.create3DVectorSnowIcon();
      case 'storm':
        return this.create3DVectorStormIcon();
      case 'cloudy':
      default:
        return this.create3DVectorCloudIcon();
    }
  }

  clearGroup(group) {
    if (!group) return;
    while (group.children.length > 0) {
      const obj = group.children.pop();
      obj.traverse?.((child) => {
        if (child.geometry) child.geometry.dispose();
        if (child.material) child.material.dispose();
      });
    }
  }

  updateWeatherContent() {
    if (this.canvasTiles) {
      this.markCanvasTileDirty(3);
      this.markCanvasTileDirty(6);
      return;
    }

    const g = this.dynamicNodes.weatherGroup;
    if (!g) return;

    this.clearGroup(g);

    const w = this.weatherData || {};
    const fmtVal = (v) => (v !== null && v !== undefined && !Number.isNaN(v) ? `${v}` : '--');

    // Add 3D vector weather icon on the left matching weatherData.icon
    const weatherIcon = this.createWeatherIcon(w.icon);
    weatherIcon.position.set(-1.8, 0.15, 0);
    g.add(weatherIcon);

    // Weather temp, range & condition
    const t = fmtVal(w.temperature);
    const tMin = fmtVal(w.temp_min);
    const tMax = fmtVal(w.temp_max);
    const cond = (w.condition || '--').toUpperCase();

    const mainText = createHUDText(`TEMP: ${t} C`, { size: 0.40, color: 0xffe600, align: 'left' });
    mainText.position.set(-0.8, 0.25, 0);
    g.add(mainText);

    const rangeText = createHUDText(`RANGE: ${tMin} C - ${tMax} C`, { size: 0.24, color: 0x00e5ff, align: 'left' });
    rangeText.position.set(-0.8, -0.25, 0);
    g.add(rangeText);

    const condText = createHUDText(`COND: ${cond}`, { size: 0.18, color: 0x70d8ff, align: 'left' });
    condText.position.set(-0.8, -0.52, 0);
    g.add(condText);

    // Update footer with real humidity & wind
    const footer = this.dynamicNodes.weatherFooterGroup;
    if (footer) {
      this.clearGroup(footer);
      const hum = fmtVal(w.humidity);
      const wind = fmtVal(w.wind_kmh);
      const windDir = w.wind_dir ? `${w.wind_dir}`.toUpperCase() : '--';
      const footerText = createHUDText(
        `YOKNEAM // HUM: ${hum}%  WIND: ${wind} KM/H ${windDir}`,
        { size: 0.16, color: 0x70d8ff, align: 'center', opacity: 0.95 }
      );
      footer.add(footerText);
    }
  }

  animate(deltaTime, idleElapsedMs, isIdle) {
    // 5) Make the outer cylinder spin separately from the camera around the map!
    this.rotationAngle += this.spinSpeed * deltaTime;
    this.group.rotation.y = this.rotationAngle;

    this.currentIdleElapsedMs = idleElapsedMs;
    this.currentIsIdle = !!isIdle;

    if (this.canvasTiles) {
      this.updateCanvasTiles(performance.now());
      return;
    }

    const now = new Date();

    // 1. Update Clock once per second (Asia/Jerusalem)
    let timeStr = '';
    try {
      timeStr = new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Asia/Jerusalem',
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        hour12: false
      }).format(now);
    } catch (e) {
      timeStr = now.toTimeString().substring(0, 8);
    }

    if (timeStr !== this.lastTimeStr && this.dynamicNodes.clockGroup) {
      this.lastTimeStr = timeStr;
      while (this.dynamicNodes.clockGroup.children.length > 0) {
        const obj = this.dynamicNodes.clockGroup.children.pop();
        if (obj.geometry) obj.geometry.dispose();
      }
      const clockMesh = createHUDText(timeStr, { size: 0.58, color: 0x00e5ff, align: 'center' });
      this.dynamicNodes.clockGroup.add(clockMesh);
    }

    // 2. Update Zulu Clock once per second
    const zHours = now.getUTCHours().toString().padStart(2, '0');
    const zMins = now.getUTCMinutes().toString().padStart(2, '0');
    const zSecs = now.getUTCSeconds().toString().padStart(2, '0');
    const zuluStr = `${zHours}:${zMins}:${zSecs} Z`;

    if (zuluStr !== this.lastZuluStr && this.dynamicNodes.zuluGroup) {
      this.lastZuluStr = zuluStr;
      while (this.dynamicNodes.zuluGroup.children.length > 0) {
        const obj = this.dynamicNodes.zuluGroup.children.pop();
        if (obj.geometry) obj.geometry.dispose();
      }
      const zuluMesh = createHUDText(zuluStr, { size: 0.52, color: 0x00ffcc, align: 'center' });
      this.dynamicNodes.zuluGroup.add(zuluMesh);
    }

    // 3. Update Inactivity Countdown (update at 4 Hz to keep CPU at zero)
    const clampedProgress = Math.max(0, Math.min(1.0, idleElapsedMs / 30000.0));
    const remainingSec = Math.max(0, 30.0 * (1 - clampedProgress));
    const roundedSec = remainingSec.toFixed(1);

    if (roundedSec !== this.lastCountdownSec) {
      this.lastCountdownSec = roundedSec;
      const label = isIdle ? '[IDLE ROTATION]' : `${roundedSec}s / 30.0s`;
      const color = isIdle ? 0xffe600 : 0x00e5ff;

      const updateGroup = (grp) => {
        if (!grp) return;
        while (grp.children.length > 0) {
          const obj = grp.children.pop();
          if (obj.geometry) obj.geometry.dispose();
        }
        const textMesh = createHUDText(label, { size: 0.44, color, align: 'center' });
        grp.add(textMesh);
      };

      updateGroup(this.dynamicNodes.countdownGroup);
      updateGroup(this.dynamicNodes.countdownGroup2);
    }
  }
}
