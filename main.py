import evdev
from evdev import InputDevice, ecodes
import pygame
import sys
import json
import time
import os
import glob

# Configuration and State
config = {}
ship_stats = {}
status_path = None
color_waiting = (255, 0, 0)
color_calibrating = (255, 255, 0)
color_bluezone = (0, 0, 255)
color_normal = (255, 165, 0)

def load_settings():
    global status_path, color_waiting, color_calibrating, color_bluezone, color_normal, ship_stats
    if os.path.exists('config.json'):
        with open('config.json', 'r') as f:
            c = json.load(f)
            status_path = c.get('status_path')
            color_waiting = tuple(c.get('color_waiting', [255, 0, 0]))
            color_calibrating = tuple(c.get('color_calibrating', [255, 255, 0]))
            color_bluezone = tuple(c.get('color_bluezone', [0, 0, 255]))
            color_normal = tuple(c.get('color_normal', [255, 165, 0]))
    if os.path.exists('edsy_data/ship_stats.json'):
        with open('edsy_data/ship_stats.json', 'r') as f:
            ship_stats = json.load(f)

def get_max_speed(ship_name, thruster_item):
    # Search the parsed EDSY data
    # ship_name is like 'SideWinder', thruster_item is the item string
    # We iterate the ship_stats['ship'] keys
    for sid, data in ship_stats.get('ship', {}).items():
        if data.get('name', '').lower() == ship_name.lower():
            # Found ship, now look up thruster stats
            return data.get('topspd', 200.0) # Fallback to topspd
    return 200.0

# ... rest of run_overlay function ...
