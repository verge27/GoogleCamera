# Speed Camera Detector

GPS-based speed camera detection system for Raspberry Pi / Linux. No subscriptions, no telemetry, no accounts. Privacy-first by design.

## Architecture

```
┌─────────────────────────────────────────────────────┐
│                    main.py (loop)                    │
│                                                     │
│  GPS Fix ──► Spatial Index ──► Direction Filter ──►  │
│              (KD-tree)         (heading check)       │
│                                      │               │
│                              Alert Pipeline           │
│                              ├─ Console display       │
│                              ├─ Audio (WAV)           │
│                              ├─ TTS (espeak)          │
│                              ├─ GPIO buzzer           │
│                              └─ CSV logger            │
│                                                       │
│  Average Speed Zone Tracker (SPECS/VECTOR)            │
│  ├─ Entry detection                                   │
│  ├─ Running average calculation                       │
│  └─ Exit detection + pass/fail                        │
└───────────────────────────────────────────────────────┘

Data Sources:
  ├─ OpenStreetMap (Overpass API) ─── ~8,000+ UK cameras
  ├─ Lufop API (optional) ────────── 20+ countries
  └─ Manual entries (JSON) ────────── user-defined
```

## Quick Start

### 1. Install dependencies

```bash
# On Raspberry Pi / Debian / Ubuntu
sudo apt update
sudo apt install -y gpsd gpsd-clients espeak-ng python3-pip

# Python packages
pip install -r requirements.txt --break-system-packages

# Generate alert sounds
python generate_sounds.py
```

### 2. Configure GPS

**Option A: gpsd (recommended)**
```bash
# Plug in USB GPS module, then:
sudo systemctl enable gpsd
sudo systemctl start gpsd

# Verify GPS is working
cgps -s
```

**Option B: Direct serial**
Edit `config.py`:
```python
@dataclass
class GPSConfig:
    use_gpsd: bool = False
    serial_port: str = "/dev/ttyUSB0"  # or /dev/ttyACM0
    serial_baud: int = 9600
```

### 3. Fetch camera database

```bash
# Initial fetch (takes ~60s, queries Overpass API)
python update_db.py --force --stats
```

### 4. Run

```bash
# Normal operation
python main.py

# Test without GPS hardware
python main.py --simulate

# Silent mode (no audio/TTS)
python main.py --no-audio --no-tts
```

## Modules

| File | Purpose |
|------|---------|
| `main.py` | Entry point, detection loop |
| `config.py` | All tuneable parameters |
| `gps_reader.py` | GPS abstraction (gpsd / serial / simulator) |
| `camera_db.py` | Fetch & cache cameras from Overpass + Lufop |
| `spatial_index.py` | KD-tree for fast proximity queries |
| `geo_utils.py` | Haversine, bearing, direction matching |
| `alerter.py` | Multi-output alert system with cooldowns |
| `average_speed.py` | SPECS/VECTOR zone tracker |
| `trip_logger.py` | CSV logging of GPS + alerts |
| `display.py` | Terminal dashboard |
| `update_db.py` | Standalone DB refresh tool |
| `route_planner.py` | Camera-aware routing via Google Directions API |
| `generate_sounds.py` | Generate alert WAV files |

## Camera Database

### Sources

**OpenStreetMap** (primary): Queries all `highway=speed_camera` and `enforcement=maxspeed` nodes in the UK via the Overpass API. Typically returns 7,000-9,000 cameras.

**Lufop API** (optional): Register at [lufop.net](https://lufop.net) for a free API key. Add to `config.py`:
```python
lufop_api_key: str = "your_key_here"
```

**Manual entries**: Add cameras to `data/manual_cameras.json`:
```json
[
  {
    "lat": 50.8284,
    "lon": -0.1395,
    "speed_limit_mph": 30,
    "camera_type": "fixed",
    "direction": 0,
    "road_name": "A259 Brighton seafront",
    "source": "manual"
  }
]
```

### Auto-update

The database caches locally at `data/cameras.json` and refreshes weekly by default. Force refresh:
```bash
python update_db.py --force
```

Set up a cron job:
```bash
crontab -e
# Weekly Sunday 3am refresh
0 3 * * 0 cd /home/pi/speed-camera-detector && python update_db.py --force
```

### Export to GPX

Export for use in other GPS apps/devices:
```bash
python update_db.py --export-gpx
# Output: data/cameras.gpx
```

## Average Speed Zones

SPECS/VECTOR average speed cameras are tracked separately. Define zones in `data/avg_speed_zones.json`:

```json
[
  {
    "zone_id": "m1_j25_j28",
    "entry_lat": 52.8730,
    "entry_lon": -1.3090,
    "exit_lat": 53.0620,
    "exit_lon": -1.3150,
    "limit_mph": 50,
    "road_name": "M1 J25-J28 roadworks"
  }
]
```

The tracker:
- Detects zone entry by GPS proximity
- Calculates running average speed from GPS samples
- Warns if your average exceeds the limit
- Reports pass/fail on zone exit

## Direction-Aware Filtering

The detector uses heading data to filter out irrelevant cameras:
- Cameras on the opposite carriageway are ignored
- Only cameras you're approaching trigger alerts
- Cameras with unknown direction (common in OSM) are treated as bidirectional

This significantly reduces false positives vs. simple radius-based systems.

## Hardware

### Minimum (phone-as-GPS)
- Any Linux box + phone sharing GPS via gpsd

### Recommended (standalone)
- Raspberry Pi Zero 2W or Pi 4 (~£15-35)
- u-blox NEO-M8N USB GPS module (~£15)
- Small speaker or 3.5mm amp (~£5)
- Optional: SSD1306 OLED 128x64 (~£5)
- Optional: Piezo buzzer on GPIO (~£1)
- USB power from car 12V adapter

### Auto-start on boot

```bash
# Create systemd service
sudo tee /etc/systemd/system/speed-detector.service << 'EOF'
[Unit]
Description=Speed Camera Detector
After=gpsd.service network.target
Wants=gpsd.service

[Service]
Type=simple
User=pi
WorkingDirectory=/home/pi/speed-camera-detector
ExecStart=/usr/bin/python3 main.py --no-display
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl enable speed-detector
sudo systemctl start speed-detector
```

## Camera-Aware Route Planner

The `route_planner.py` module adds Google Maps integration:

### Route scoring

Fetches alternative routes from the Directions API, walks each polyline against the camera spatial index, and ranks by camera exposure:

```bash
# Set your API key
export GOOGLE_MAPS_API_KEY="your_key_here"
# Or save to file
echo "your_key_here" > data/google_api_key.txt

# Compare routes by camera exposure
python route_planner.py "Brighton" "London"
python route_planner.py "Brighton" "Gatwick Airport" --proximity 150

# JSON output for piping to other tools
python route_planner.py "Brighton" "London" --json

# Get a Google Maps URL for the recommended route
python route_planner.py "Brighton" "London" --open-maps
```

### Scoring weights

| Camera type    | Weight | Rationale                           |
|----------------|--------|-------------------------------------|
| Average speed  | 3.0x   | Sustained enforcement, hardest to manage |
| Fixed          | 1.5x   | Known position, easy to slow for     |
| Mobile zone    | 1.0x   | May or may not be active             |
| Traffic light  | 0.5x   | Only triggers on red light running   |

### Google My Maps camera overlay

Export all cameras as a KML layer visible while navigating:

```bash
python route_planner.py --export-kml
```

Then import into Google My Maps:
1. Go to https://www.google.com/maps/d/
2. Create new map → Import → Upload `data/speed_cameras.kml`
3. Enable the layer — cameras appear as coloured pins while you navigate
4. Red = fixed, Orange = average speed, Yellow = mobile zone, Purple = traffic light

This doesn't affect routing but gives you visual awareness of every camera on your journey. The 3,146-camera KML is pre-generated and included.

### Limitations

Google doesn't expose custom avoidance criteria via their API. The planner works by requesting alternative routes (Google returns 1-3), scoring each against the camera DB, and recommending the cleanest one. For routes with obvious alternative paths this works well; for motorway-only journeys with no alternatives, the value is in the camera breakdown rather than route selection.

## Legality

Passive GPS-based speed camera detectors are **fully legal in the UK**. They use database lookups, not radar/laser interception. Active radar jammers are illegal — this system does not use any active RF.

## License

MIT. Do what you want with it.
