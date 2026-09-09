"""
Speed Camera Detector — Configuration
All tuneable parameters in one place.
"""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class GPSConfig:
    # Serial GPS module (e.g. u-blox NEO-M8N)
    serial_port: str = "/dev/ttyUSB0"
    serial_baud: int = 9600
    # Or use gpsd daemon
    use_gpsd: bool = True
    gpsd_host: str = "127.0.0.1"
    gpsd_port: int = 2947
    # Poll interval (seconds) — GPS typically updates at 1Hz
    poll_interval: float = 1.0


@dataclass
class AlertConfig:
    # Distance thresholds in metres
    warn_distance: float = 500.0      # First alert
    critical_distance: float = 200.0   # Urgent alert
    # Re-alert cooldown per camera (seconds)
    cooldown: float = 60.0
    # Only alert if speed exceeds limit by this margin (mph)
    speed_margin: float = 2.0
    # Alert when over limit regardless of camera proximity
    overspeed_alert: bool = True
    # Audio
    audio_enabled: bool = True
    warn_sound: str = "sounds/warn.wav"
    critical_sound: str = "sounds/critical.wav"
    # TTS (espeak)
    tts_enabled: bool = True
    tts_voice: str = "en-gb"
    # GPIO buzzer (RPi only)
    gpio_buzzer_pin: int | None = None  # e.g. 18


@dataclass
class DatabaseConfig:
    # Where to store the camera DB
    db_path: Path = Path("data/cameras.json")
    # Overpass API
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    overpass_timeout: int = 120
    # Lufop API (set your key after registering)
    lufop_api_key: str = ""
    lufop_base_url: str = "https://api.lufop.net/v1"
    # Country filter for Overpass
    country_code: str = "GB"
    # Auto-update interval (hours)
    update_interval_hours: int = 168  # weekly
    # Spatial index
    proximity_radius_m: float = 600.0  # query radius for KD-tree


@dataclass
class AverageSpeedConfig:
    """Tracking for SPECS / VECTOR average speed zones."""
    # Known average speed zone pairs: list of {entry: {lat, lon}, exit: {lat, lon}, limit_mph: int}
    zones_path: Path = Path("data/avg_speed_zones.json")
    # Tolerance for matching entry/exit points (metres)
    match_tolerance_m: float = 50.0


@dataclass
class DisplayConfig:
    # OLED / e-ink display (SSD1306 via I2C)
    oled_enabled: bool = False
    oled_width: int = 128
    oled_height: int = 64
    oled_i2c_address: int = 0x3C
    # Console output
    console_enabled: bool = True
    # Log to CSV
    log_enabled: bool = True
    log_path: Path = Path("data/trip_log.csv")


@dataclass
class Config:
    gps: GPSConfig = field(default_factory=GPSConfig)
    alert: AlertConfig = field(default_factory=AlertConfig)
    db: DatabaseConfig = field(default_factory=DatabaseConfig)
    avg_speed: AverageSpeedConfig = field(default_factory=AverageSpeedConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)
