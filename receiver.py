#!/usr/bin/env python3
"""
AirSentinel receiver dashboard.

This script listens to the ESP32-C6 firmware over USB serial, parses each
reading, stores it in CSV, and exposes a small Flask-based dashboard for
visualizing the distributed air quality network.

Typical workflow:
  1. Build and flash the firmware with cargo run --release
  2. Start this receiver with python3 receiver.py
  3. Open http://localhost:5000 in a browser

If the serial port is locked by another process, stop it with:
  pkill -f espflash
"""

import os, re, csv, time, threading
from datetime import datetime
from flask import Flask, request, jsonify, render_template_string

# ── Config ───────────────────────────────────────────────────────────────────
BAUD      = 115200
DATA_FILE = "airsentinel_data.csv"
PORTS     = ["/dev/ttyACM0", "/dev/ttyUSB0", "/dev/ttyACM1", "/dev/ttyUSB1"]

# Node location labels — edit these to match where your nodes are placed
# Format: "node-id": {"name": "Display Name", "lat": float, "lon": float}
NODE_LOCATIONS = {
    "node-1": {"name": "Lab / Desk",       "lat": 12.9716, "lon": 77.5946},
    "node-2": {"name": "Classroom",        "lat": 12.9717, "lon": 77.5947},
    "node-3": {"name": "Corridor",         "lat": 12.9718, "lon": 77.5948},
    "node-4": {"name": "Outdoor",          "lat": 12.9719, "lon": 77.5949},
}

# ── State ────────────────────────────────────────────────────────────────────
app   = Flask(__name__)
rows  = []        # all readings, newest last
nodes = {}        # node_id -> latest reading
lock  = threading.Lock()

# ── CSV ──────────────────────────────────────────────────────────────────────
FIELDS = ["time","node","location","num","raw","mv","rs","ppm","aqi","cat","up_s","alert"]
if not os.path.exists(DATA_FILE):
    with open(DATA_FILE, "w", newline="") as f:
        csv.DictWriter(f, fieldnames=FIELDS).writeheader()

def save(row):
    # Attach location name
    loc = NODE_LOCATIONS.get(row["node"], {})
    row["location"] = loc.get("name", row["node"])
    row["lat"]      = loc.get("lat", 0.0)
    row["lon"]      = loc.get("lon", 0.0)

    with lock:
        rows.append(row)
        if len(rows) > 5000: rows.pop(0)
        nodes[row["node"]] = row

    try:
        with open(DATA_FILE, "a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
            w.writerow(row)
        alert_mark = "  *** ALERT ***" if row["alert"] else ""
        print(f"[{row['time'][11:]}] "
              f"{row['location']:<16} "
              f"#{row['num']:>4}  "
              f"CO2={row['ppm']:>7.1f}ppm  "
              f"AQI={row['aqi']:>3}  "
              f"{row['cat']:<12}"
              f"{alert_mark}")
    except Exception as e:
        print(f"[save error] {e}")

# ── Serial parser ─────────────────────────────────────────────────────────────
# Parses: AIRSENTINEL|num=5|raw=2341|ok=64/64|mv=1774|rs=6.53|ppm=487.3|aqi=5|cat=GOOD|up=55|alert=0
PAT = re.compile(
    r"AIRSENTINEL\|num=(\d+)\|raw=(\d+)\|ok=(\d+)/(\d+)\|"
    r"mv=([\d.]+)\|rs=([\d.]+)\|ppm=([\d.]+)\|aqi=(\d+)\|"
    r"cat=(\w+(?:\.\w+)?)\|up=(\d+)\|alert=(\d+)"
)

def parse_line(line, node_id):
    m = PAT.search(line)
    if not m: return None
    return {
        "time":   datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "node":   node_id,
        "num":    int(m[1]),
        "raw":    int(m[2]),
        "ok":     int(m[3]),
        "total":  int(m[4]),
        "mv":     float(m[5]),
        "rs":     float(m[6]),
        "ppm":    float(m[7]),
        "aqi":    int(m[8]),
        "cat":    m[9],
        "up_s":   int(m[10]),
        "alert":  bool(int(m[11])),
    }

def serial_thread(port, node_id):
    curr_port = port
    while True:
        try:
            import serial
            if curr_port is None or not os.path.exists(curr_port):
                curr_port = find_port()
                if curr_port:
                    print(f"[serial] Auto-detected port {curr_port} for {node_id}")
                else:
                    print("[serial] No serial port found — scanning again in 3s...")
                    time.sleep(3)
                    continue

            print(f"[serial] Connecting to {curr_port} as {node_id}...")
            with serial.Serial(curr_port, BAUD, timeout=3) as s:
                print(f"[serial] Connected. Waiting for AIRSENTINEL| data lines...")
                while True:
                    try:
                        raw = s.readline()
                        if not raw:
                            continue
                        line = raw.decode("utf-8", errors="replace").strip()
                        if line:
                            print(f"  {line}")
                            row = parse_line(line, node_id)
                            if row:
                                save(row)
                            else:
                                print(f"[parse fail] {line}")
                    except Exception as e:
                        print(f"[read error] {e}")
                        break
        except ImportError:
            print("ERROR: pip install pyserial")
            return
        except Exception as e:
            msg = str(e)
            if "Errno 16" in msg or "busy" in msg.lower():
                print(f"[serial] Port busy — run: pkill -f espflash")
                print(f"         Retrying in 8s...")
                time.sleep(8)
            else:
                print(f"[serial] {e} — retrying in 3s...")
                curr_port = None
                time.sleep(3)

# ── REST API ─────────────────────────────────────────────────────────────────

@app.route("/data", methods=["POST"])
def http_post():
    """WiFi POST — for future wireless nodes."""
    try:
        d = request.get_json(force=True)
        node_id = d.get("node", request.remote_addr.replace(".", "-"))
        save({
            "time":  datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "node":  node_id,
            "num":   int(d.get("num", 0)),
            "raw":   int(d.get("raw", 0)),
            "ok":    64, "total": 64,
            "mv":    float(d.get("mv", 0)),
            "rs":    float(d.get("rs", 0)),
            "ppm":   float(d.get("ppm", 0)),
            "aqi":   int(d.get("aqi", 0)),
            "cat":   str(d.get("cat", "?")),
            "up_s":  int(d.get("up", 0)),
            "alert": bool(d.get("alert", False)),
        })
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "err": str(e)}), 400

@app.route("/api/latest")
def api_latest():
    with lock: return jsonify(rows[-1] if rows else {})

@app.route("/api/nodes")
def api_nodes():
    with lock: return jsonify(list(nodes.values()))

@app.route("/api/history")
def api_history():
    n = int(request.args.get("n", 200))
    with lock: return jsonify(list(rows[-n:]))

@app.route("/api/stats")
def api_stats():
    with lock:
        if not rows:
            return jsonify({})
        ppms = [r["ppm"] for r in rows]
        aqis = [r["aqi"] for r in rows]
        return jsonify({
            "total_readings": len(rows),
            "active_nodes":   len(nodes),
            "avg_ppm":        round(sum(ppms)/len(ppms), 1),
            "max_ppm":        round(max(ppms), 1),
            "min_ppm":        round(min(ppms), 1),
            "avg_aqi":        round(sum(aqis)/len(aqis)),
            "max_aqi":        max(aqis),
            "alerts_total":   sum(1 for r in rows if r["alert"]),
        })

# ── Dashboard ─────────────────────────────────────────────────────────────────

DASH = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>AirSentinel — Distributed Air Quality Network</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
/* ── Reset & base ─────────────────────────────────────────── */
*{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#04080a;
  --surface:#080f12;
  --card:#0b1418;
  --card2:#0f1c22;
  --border:#1a2e38;
  --border2:#254050;
  --accent:#00d4ff;
  --accent2:#00ff9d;
  --accent3:#ff6b35;
  --warn:#ffb700;
  --danger:#ff2d55;
  --txt:#cce8f0;
  --txt2:#6a9aaa;
  --txt3:#3a6070;
  --good:#00e676;
  --mod:#ffea00;
  --unh:#ff9100;
  --vun:#ff1744;
  --haz:#d500f9;
}
body{
  font-family:'Courier New',Courier,monospace;
  background:var(--bg);
  color:var(--txt);
  min-height:100vh;
  overflow-x:hidden;
}

/* ── Scanline overlay ─────────────────────────────────────── */
body::before{
  content:'';
  position:fixed;top:0;left:0;right:0;bottom:0;
  background:repeating-linear-gradient(
    0deg,
    transparent,
    transparent 2px,
    rgba(0,212,255,0.015) 2px,
    rgba(0,212,255,0.015) 4px
  );
  pointer-events:none;
  z-index:0;
}

/* ── Layout ───────────────────────────────────────────────── */
.shell{
  position:relative;
  z-index:1;
  max-width:1400px;
  margin:0 auto;
  padding:1rem;
}

/* ── Top bar ──────────────────────────────────────────────── */
.topbar{
  display:flex;
  align-items:center;
  gap:1rem;
  padding:.6rem 1rem;
  background:var(--surface);
  border:1px solid var(--border);
  border-radius:4px;
  margin-bottom:1rem;
  flex-wrap:wrap;
}
.logo{
  font-size:1rem;
  font-weight:bold;
  letter-spacing:.2em;
  color:var(--accent);
  text-transform:uppercase;
}
.logo span{color:var(--accent2);}
.status-pill{
  display:flex;
  align-items:center;
  gap:.4rem;
  font-size:.65rem;
  letter-spacing:.1em;
  color:var(--txt2);
  border:1px solid var(--border);
  padding:.2rem .6rem;
  border-radius:2px;
}
.live-dot{
  width:6px;height:6px;border-radius:50%;
  background:var(--accent2);
  animation:livepulse 1.4s ease-in-out infinite;
}
@keyframes livepulse{0%,100%{opacity:1;box-shadow:0 0 0 0 rgba(0,255,157,.4)}
  50%{opacity:.7;box-shadow:0 0 0 4px rgba(0,255,157,0)}}
.topbar-right{margin-left:auto;font-size:.6rem;color:var(--txt3);letter-spacing:.05em;}

/* ── Alert strip ─────────────────────────────────────────── */
.alert-strip{
  background:rgba(255,45,85,.15);
  border:1px solid var(--danger);
  color:var(--danger);
  padding:.5rem 1rem;
  margin-bottom:1rem;
  font-size:.75rem;
  letter-spacing:.1em;
  border-radius:3px;
  animation:alertblink 1s ease-in-out infinite;
}
@keyframes alertblink{0%,100%{opacity:1}50%{opacity:.6}}

/* ── Metric row ───────────────────────────────────────────── */
.metric-row{
  display:grid;
  grid-template-columns:repeat(auto-fit,minmax(140px,1fr));
  gap:.6rem;
  margin-bottom:1rem;
}
.metric{
  background:var(--card);
  border:1px solid var(--border);
  border-top:2px solid var(--accent);
  padding:.75rem .85rem;
  border-radius:3px;
  position:relative;
  overflow:hidden;
}
.metric::after{
  content:'';
  position:absolute;bottom:0;left:0;right:0;height:1px;
  background:linear-gradient(90deg,transparent,var(--accent),transparent);
  opacity:.3;
}
.metric .mlbl{
  font-size:.58rem;letter-spacing:.12em;color:var(--txt2);
  text-transform:uppercase;margin-bottom:.4rem;
}
.metric .mval{
  font-size:1.8rem;font-weight:bold;line-height:1;
  color:var(--txt);
}
.metric .munit{font-size:.6rem;color:var(--txt3);margin-top:.2rem;}

/* ── Main grid ────────────────────────────────────────────── */
.main-grid{
  display:grid;
  grid-template-columns:1fr 340px;
  gap:1rem;
  margin-bottom:1rem;
}
@media(max-width:900px){.main-grid{grid-template-columns:1fr;}}

/* ── Nodes panel ─────────────────────────────────────────── */
.panel{
  background:var(--card);
  border:1px solid var(--border);
  border-radius:3px;
  overflow:hidden;
}
.panel-hdr{
  display:flex;align-items:center;gap:.5rem;
  padding:.5rem .85rem;
  background:var(--card2);
  border-bottom:1px solid var(--border);
  font-size:.65rem;letter-spacing:.12em;color:var(--txt2);
  text-transform:uppercase;
}
.panel-hdr .dot{width:5px;height:5px;border-radius:50%;background:var(--accent);}

/* ── Node card ───────────────────────────────────────────── */
.node-list{padding:.5rem;}
.node-item{
  background:var(--card2);
  border:1px solid var(--border);
  border-left:3px solid var(--border2);
  border-radius:3px;
  padding:.65rem .75rem;
  margin-bottom:.4rem;
  cursor:default;
  transition:border-color .2s;
}
.node-item:hover{border-color:var(--accent);}
.node-item.alert-node{border-left-color:var(--danger);}
.node-top{display:flex;align-items:baseline;justify-content:space-between;margin-bottom:.3rem;}
.node-name{font-size:.75rem;font-weight:bold;color:var(--txt);letter-spacing:.05em;}
.node-id{font-size:.55rem;color:var(--txt3);}
.node-ppm{font-size:1.35rem;font-weight:bold;line-height:1;}
.node-aqi-badge{
  display:inline-block;
  font-size:.6rem;
  padding:.1rem .4rem;
  border-radius:2px;
  font-weight:bold;
  margin-left:.4rem;
  vertical-align:middle;
}
.node-meta{
  display:grid;
  grid-template-columns:1fr 1fr 1fr;
  gap:.2rem;
  margin-top:.35rem;
}
.node-meta-item{font-size:.55rem;color:var(--txt3);}
.node-meta-item span{display:block;color:var(--txt2);font-size:.62rem;}
.node-loc{
  font-size:.55rem;color:var(--accent);
  letter-spacing:.06em;margin-top:.25rem;
}

/* ── Chart panel ─────────────────────────────────────────── */
.chart-panel{
  background:var(--card);
  border:1px solid var(--border);
  border-radius:3px;
  overflow:hidden;
}
.chart-wrap{
  padding:1rem;
  height:240px;
  position:relative;
}
canvas{display:block;width:100%!important;height:100%!important;}

/* ── History table ───────────────────────────────────────── */
.tbl-panel{
  background:var(--card);
  border:1px solid var(--border);
  border-radius:3px;
  overflow:hidden;
  margin-bottom:1rem;
}
.tbl-wrap{overflow-x:auto;}
table{width:100%;border-collapse:collapse;font-size:.67rem;}
th{
  background:var(--card2);
  color:var(--txt2);text-align:left;
  padding:.4rem .6rem;
  border-bottom:1px solid var(--border);
  letter-spacing:.08em;font-weight:normal;
  white-space:nowrap;
}
td{padding:.3rem .6rem;border-bottom:1px solid var(--border);color:var(--txt);white-space:nowrap;}
tr:last-child td{border:none;}
tr:hover td{background:rgba(0,212,255,.04);}
.c-good{color:var(--good);}
.c-mod{color:var(--mod);}
.c-unh{color:var(--unh);}
.c-vun{color:var(--vun);}
.c-haz{color:var(--haz);}

/* ── AQI bar ─────────────────────────────────────────────── */
.aqi-bar-wrap{margin-bottom:1rem;}
.aqi-scale{
  display:flex;
  height:24px;
  border-radius:3px;
  overflow:hidden;
  border:1px solid var(--border);
}
.aqi-seg{
  flex:1;display:flex;align-items:center;justify-content:center;
  font-size:.55rem;letter-spacing:.06em;font-weight:bold;
  color:rgba(0,0,0,.7);
  transition:flex .4s;
}
.aqi-marker{
  height:6px;
  border-radius:3px;
  background:var(--card2);
  border:1px solid var(--border);
  position:relative;
  margin-top:.3rem;
}
.aqi-fill{
  height:100%;border-radius:3px;
  transition:width .5s ease;
}
.aqi-scale-labels{
  display:flex;justify-content:space-between;
  font-size:.5rem;color:var(--txt3);margin-top:.2rem;
  letter-spacing:.04em;
}

/* ── Waiting state ───────────────────────────────────────── */
.waiting{
  text-align:center;padding:4rem 2rem;
  color:var(--txt3);
}
.waiting h2{
  color:var(--accent);font-size:1rem;letter-spacing:.15em;
  margin-bottom:1rem;
}
.waiting code{
  background:var(--card2);border:1px solid var(--border);
  padding:.2rem .5rem;border-radius:2px;color:var(--accent2);
  font-size:.8rem;
}

/* ── Footer ──────────────────────────────────────────────── */
footer{
  text-align:center;font-size:.55rem;color:var(--txt3);
  letter-spacing:.08em;padding:.75rem;
  border-top:1px solid var(--border);
}

/* ── Colour helpers ──────────────────────────────────────── */
.good{color:var(--good)!important;}
.mod{color:var(--mod)!important;}
.unh{color:var(--unh)!important;}
.vun{color:var(--vun)!important;}
.haz{color:var(--haz)!important;}
</style>
</head>
<body>
<div class="shell">

<!-- TOP BAR -->
<div class="topbar">
  <div class="logo">Air<span>Sentinel</span></div>
  <div class="status-pill"><div class="live-dot"></div>LIVE</div>
  {% if rows %}
  <div class="status-pill">NODES: {{ node_list|length }}</div>
  <div class="status-pill">READINGS: {{ rows|length }}</div>
  {% endif %}
  <div class="topbar-right" id="clock">{{ now }}</div>
</div>

<!-- ALERT STRIP -->
{% if alert_nodes %}
<div class="alert-strip">
  &#9888; POLLUTION ALERT — {{ alert_nodes|join(' | ') }} — AQI ABOVE SAFE THRESHOLD
</div>
{% endif %}

{% if rows %}
{% set r = rows[-1] %}
{% set cls = 'good' if r.aqi<=50 else ('mod' if r.aqi<=100 else ('unh' if r.aqi<=150 else ('vun' if r.aqi<=200 else 'haz'))) %}
{% set col = '#00e676' if r.aqi<=50 else ('#ffea00' if r.aqi<=100 else ('#ff9100' if r.aqi<=150 else ('#ff1744' if r.aqi<=200 else '#d500f9'))) %}

<!-- METRIC ROW -->
<div class="metric-row">
  <div class="metric" style="border-top-color:{{ col }}">
    <div class="mlbl">AQI Index</div>
    <div class="mval {{ cls }}">{{ r.aqi }}</div>
    <div class="munit">{{ r.cat }}</div>
  </div>
  <div class="metric" style="border-top-color:var(--accent2)">
    <div class="mlbl">CO2 Equivalent</div>
    <div class="mval">{{ r.ppm|round|int }}</div>
    <div class="munit">ppm</div>
  </div>
  <div class="metric">
    <div class="mlbl">Sensor Voltage</div>
    <div class="mval">{{ r.mv|round|int }}</div>
    <div class="munit">mV</div>
  </div>
  <div class="metric">
    <div class="mlbl">Sensor Rs</div>
    <div class="mval">{{ r.rs|round(1) }}</div>
    <div class="munit">kΩ</div>
  </div>
  <div class="metric">
    <div class="mlbl">ADC Raw</div>
    <div class="mval" style="font-size:1.2rem">{{ r.raw }}</div>
    <div class="munit">/ 4095</div>
  </div>
  <div class="metric" style="border-top-color:var(--accent)">
    <div class="mlbl">Active Nodes</div>
    <div class="mval" style="color:var(--accent)">{{ node_list|length }}</div>
    <div class="munit">online</div>
  </div>
</div>

<!-- AQI BAR -->
<div class="aqi-bar-wrap">
  <div class="aqi-scale">
    <div class="aqi-seg" style="background:#1b5e20">GOOD</div>
    <div class="aqi-seg" style="background:#f57f17">MOD</div>
    <div class="aqi-seg" style="background:#e65100">UNH</div>
    <div class="aqi-seg" style="background:#b71c1c">V.UNH</div>
    <div class="aqi-seg" style="background:#4a0072">HAZ</div>
  </div>
  <div class="aqi-marker">
    <div class="aqi-fill" style="width:{{ [r.aqi*100//500,100]|min }}%;background:{{ col }}"></div>
  </div>
  <div class="aqi-scale-labels">
    <span>0 — GOOD</span><span>100</span><span>200</span><span>300</span><span>400</span><span>500 — HAZARDOUS</span>
  </div>
</div>

<!-- MAIN GRID: chart + nodes -->
<div class="main-grid">

  <!-- LIVE CHART -->
  <div class="chart-panel">
    <div class="panel-hdr"><div class="dot"></div>PPM History — Last 30 readings</div>
    <div class="chart-wrap">
      <canvas id="ppmChart"></canvas>
    </div>
  </div>

  <!-- NODE LIST -->
  <div class="panel">
    <div class="panel-hdr"><div class="dot"></div>Active Sensor Nodes</div>
    <div class="node-list">
    {% for nd in node_list %}
    {% set nc = 'good' if nd.aqi<=50 else ('mod' if nd.aqi<=100 else ('unh' if nd.aqi<=150 else ('vun' if nd.aqi<=200 else 'haz'))) %}
    {% set nc_col = '#00e676' if nd.aqi<=50 else ('#ffea00' if nd.aqi<=100 else ('#ff9100' if nd.aqi<=150 else ('#ff1744' if nd.aqi<=200 else '#d500f9'))) %}
    <div class="node-item {% if nd.alert %}alert-node{% endif %}" style="border-left-color:{{ nc_col }}">
      <div class="node-top">
        <div class="node-name">{{ nd.location }}</div>
        <div class="node-id">{{ nd.node }}</div>
      </div>
      <div>
        <span class="node-ppm {{ nc }}">{{ nd.ppm|round|int }}</span>
        <span style="font-size:.65rem;color:var(--txt2)">ppm</span>
        <span class="node-aqi-badge" style="background:{{ nc_col }}20;color:{{ nc_col }};border:1px solid {{ nc_col }}40">
          AQI {{ nd.aqi }}
        </span>
        {% if nd.alert %}<span style="color:var(--danger);font-size:.6rem;margin-left:.3rem">&#9888; ALERT</span>{% endif %}
      </div>
      <div class="node-meta">
        <div class="node-meta-item"><span>VOLTAGE</span>{{ nd.mv|round|int }} mV</div>
        <div class="node-meta-item"><span>Rs</span>{{ nd.rs|round(1) }} kΩ</div>
        <div class="node-meta-item"><span>RAW</span>{{ nd.raw }}</div>
      </div>
      <div class="node-loc">&#9656; {{ nd.location }}
        &nbsp;|&nbsp; UP {{ nd.up_s//60 }}m{{ nd.up_s%60 }}s
      </div>
    </div>
    {% endfor %}
    </div>
  </div>
</div>

<!-- HISTORY TABLE -->
<div class="tbl-panel">
  <div class="panel-hdr"><div class="dot"></div>Reading History — Latest 25</div>
  <div class="tbl-wrap">
  <table>
  <thead>
    <tr>
      <th>TIME</th><th>LOCATION</th><th>NODE</th><th>#</th>
      <th>CO2 PPM</th><th>AQI</th><th>VOLTAGE</th><th>Rs kΩ</th>
      <th>ADC RAW</th><th>OK/N</th><th>STATUS</th><th>!</th>
    </tr>
  </thead>
  <tbody>
  {% for r in rows[-25:]|reverse %}
  {% set c='good' if r.aqi<=50 else ('mod' if r.aqi<=100 else ('unh' if r.aqi<=150 else ('vun' if r.aqi<=200 else 'haz'))) %}
  <tr>
    <td>{{ r.time[11:] }}</td>
    <td>{{ r.get('location', r.node) }}</td>
    <td style="color:var(--txt3)">{{ r.node }}</td>
    <td style="color:var(--txt3)">{{ r.num }}</td>
    <td class="{{ c }}">{{ r.ppm|round|int }}</td>
    <td class="{{ c }}">{{ r.aqi }}</td>
    <td>{{ r.mv|round|int }}</td>
    <td>{{ r.rs|round(1) }}</td>
    <td style="color:var(--txt3)">{{ r.raw }}</td>
    <td style="color:var(--txt3)">{{ r.get('ok','?') }}/{{ r.get('total','?') }}</td>
    <td class="{{ c }}">{{ r.cat }}</td>
    <td style="color:var(--danger)">{{ '!' if r.alert else '' }}</td>
  </tr>
  {% endfor %}
  </tbody>
  </table>
  </div>
</div>

{% else %}
<!-- WAITING STATE -->
<div class="waiting">
  <h2>&#9632; AIRSENTINEL NETWORK ONLINE</h2>
  <p style="margin-bottom:1.5rem;font-size:.75rem;color:var(--txt2);letter-spacing:.08em">
    Waiting for sensor node data...
  </p>
  <div style="text-align:left;display:inline-block;font-size:.75rem;line-height:2">
    <div style="color:var(--txt2)">STARTUP SEQUENCE:</div>
    <div>1. <code>cargo run --release</code> &nbsp; ← flash firmware</div>
    <div>2. <code>Ctrl+C</code> &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; ← release serial port</div>
    <div>3. <code>python3 receiver.py</code> &nbsp; ← start this receiver</div>
  </div>
  <p style="margin-top:1.5rem;font-size:.6rem;color:var(--txt3)">
    PORT BUSY? &nbsp; <code>pkill -f espflash</code>
  </p>
</div>
{% endif %}

<footer>
  AIRSENTINEL v1.0 &nbsp;|&nbsp; ESP32-C6 RISC-V &nbsp;|&nbsp;
  no_std Rust &nbsp;|&nbsp; MQ135 Sensor &nbsp;|&nbsp;
  ILI9341 LCD &nbsp;|&nbsp; Distributed Air Quality Mapping
  &nbsp;&nbsp; — &nbsp;&nbsp; Auto-refresh 15s
</footer>
</div>

<!-- CHART.JS -->
<script src="https://cdnjs.cloudflare.com/ajax/libs/Chart.js/4.4.1/chart.umd.min.js"></script>
<script>
// Live clock
setInterval(function(){
  var el = document.getElementById('clock');
  if(el) el.textContent = new Date().toLocaleTimeString();
}, 1000);

// Auto-refresh
var _t = 15;
setInterval(function(){ _t--; if(_t<=0) window.location.reload(); }, 1000);

// PPM Chart
{% if rows %}
(function(){
  var history = {{ chart_data | safe }};
  var labels  = history.map(function(r){ return r.t; });
  var ppms    = history.map(function(r){ return r.p; });
  var aqis    = history.map(function(r){ return r.a; });

  function aqiColor(aqi){
    if(aqi<=50)  return '#00e676';
    if(aqi<=100) return '#ffea00';
    if(aqi<=150) return '#ff9100';
    if(aqi<=200) return '#ff1744';
    return '#d500f9';
  }

  var ctx = document.getElementById('ppmChart');
  if(!ctx) return;

  new Chart(ctx, {
    type: 'line',
    data: {
      labels: labels,
      datasets: [{
        label: 'CO2 ppm',
        data: ppms,
        borderColor: '#00d4ff',
        backgroundColor: 'rgba(0,212,255,0.08)',
        borderWidth: 1.5,
        pointRadius: 3,
        pointBackgroundColor: aqis.map(aqiColor),
        pointBorderColor: 'transparent',
        tension: 0.3,
        fill: true,
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode:'index', intersect:false },
      plugins: {
        legend: { display:false },
        tooltip: {
          backgroundColor: '#0b1418',
          borderColor: '#1a2e38',
          borderWidth: 1,
          titleColor: '#6a9aaa',
          bodyColor: '#cce8f0',
          callbacks: {
            label: function(ctx){
              return ' ' + ctx.parsed.y.toFixed(0) + ' ppm';
            }
          }
        }
      },
      scales: {
        x: {
          ticks: { color:'#3a6070', font:{size:9}, maxRotation:0, maxTicksLimit:8 },
          grid:  { color:'rgba(26,46,56,.5)' },
          border:{ color:'#1a2e38' }
        },
        y: {
          ticks: { color:'#3a6070', font:{size:9} },
          grid:  { color:'rgba(26,46,56,.5)' },
          border:{ color:'#1a2e38' },
          beginAtZero: false
        }
      }
    }
  });
})();
{% endif %}
</script>
</body>
</html>"""

# ── Template context builder ──────────────────────────────────────────────────

CAT_COLOR = {
    "GOOD":"#00e676","MODERATE":"#ffea00","UNHEALTHY":"#ff9100",
    "V.UNHEALTHY":"#ff1744","HAZARDOUS":"#d500f9",
}

@app.route("/")
@app.route("/dashboard")
def dash():
    with lock:
        snap      = list(rows)
        node_snap = list(nodes.values())

    last      = snap[-1] if snap else None
    cat       = last["cat"] if last else "GOOD"
    dot_color = CAT_COLOR.get(cat, "#00e676")
    bar_color = CAT_COLOR.get(cat, "#00e676")
    alert_nodes = [n.get("location", n["node"]) for n in node_snap if n.get("alert")]

    # Build chart data from last 30 readings
    import json
    chart_rows = snap[-30:]
    chart_data = json.dumps([
        {"t": r["time"][11:16], "p": round(r["ppm"], 1), "a": r["aqi"]}
        for r in chart_rows
    ])

    return render_template_string(
        DASH,
        rows=snap,
        node_list=node_snap,
        now=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        dot_color=dot_color,
        bar_color=bar_color,
        alert_nodes=alert_nodes,
        chart_data=chart_data,
    )

# ── Entry point ───────────────────────────────────────────────────────────────

def find_port():
    # Try fixed port hints first, then auto-scan common serial device paths.
    for p in PORTS:
        if os.path.exists(p):
            return p
    import glob
    candidates = sorted(glob.glob('/dev/ttyACM*') + glob.glob('/dev/ttyUSB*'))
    for p in candidates:
        if os.path.exists(p):
            return p
    return None

if __name__ == "__main__":
    import argparse
    pa = argparse.ArgumentParser(description="AirSentinel Receiver v5")
    pa.add_argument("--port",      help="Serial port (auto-detected if not given)")
    pa.add_argument("--node",      default="node-1", help="Node ID")
    pa.add_argument("--no-serial", action="store_true", help="WiFi POST mode only")
    pa.add_argument("--web-port",  type=int, default=5000)
    args = pa.parse_args()

    print("=" * 62)
    print("  AirSentinel v5 — Distributed Air Quality Network")
    print("=" * 62)

    if not args.no_serial:
        port = args.port or find_port()
        if port:
            t = threading.Thread(
                target=serial_thread, args=(port, args.node), daemon=True)
            t.start()
            print(f"  Serial:    {port}  (node={args.node})")
            loc = NODE_LOCATIONS.get(args.node, {})
            if loc:
                print(f"  Location:  {loc.get('name','?')}")
        else:
            print("  [!] No serial port found — check: ls /dev/tty*")
            print("  [!] Running in WiFi-POST-only mode")

    print(f"  Dashboard: http://localhost:{args.web_port}")
    print(f"  POST data: http://localhost:{args.web_port}/data")
    print(f"  API:       http://localhost:{args.web_port}/api/latest")
    print()
    print("  CORRECT ORDER:")
    print("    1.  cargo run --release   ← flash, watch boot messages")
    print("    2.  Ctrl+C               ← stop espflash monitor")
    print("    3.  python3 receiver.py  ← start this dashboard")
    print()
    print("  PORT BUSY?  →  pkill -f espflash")
    print("=" * 62)

    app.run(host="0.0.0.0", port=args.web_port, debug=False, threaded=True)