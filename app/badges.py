"""Badge counters drawn on top of the dock's key icons.

The device has no overlay channel: a key shows exactly the one image that was
last uploaded, so a counter has to be composited into the page icon before it
is sent. That is what this module does, once per changed key.

Badges are page-independent. The D-Bus listener keeps the counters and every
page repaint asks apply() for the composited image of each key, so a counter
stays visible across page changes without the layer definitions knowing about
it.

Counters come from the Unity LauncherEntry API: apps (libunity based ones and
Electron apps) emit Update(app_uri, properties) with `count` and
`count-visible`. The entry only reports changes - there is no portable query
for the current value - so a badge appears with the app's first update after
this app started.
"""

import hashlib
import io
import os
import re
import shutil
import subprocess
import threading
import time

from PIL import Image, ImageDraw, ImageFont, ImageStat

try:
    from jeepney import MatchRule
    from jeepney.bus_messages import message_bus
    from jeepney.io.blocking import open_dbus_connection
except ImportError:  # badge support is optional; the rest of the app works
    MatchRule = None

APP_DIR = os.path.dirname(os.path.abspath(__file__))

UNITY_INTERFACE = "com.canonical.Unity.LauncherEntry"
UNITY_MEMBER = "Update"

# Default notification keys when a profile does not define any.
DEFAULT_NOTIFICATION_KEYS = ()

BADGE_RGB = (224, 27, 36)
BADGE_TEXT_RGB = (255, 255, 255)

# Plate drawn behind icon and counter. Which of the two is used depends on the
# icon's own pixels (see _plate_rgb), so the mark never sinks into the key.
PLATE_LIGHT_RGB = (248, 248, 248)
PLATE_DARK_RGB = (16, 16, 16)
FONT_PATH = "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"

# Share of the key's content left visible in a flash frame; the rest is white,
# so the whole panel lights up while the layout stays recognizable. Low enough
# that a key whose page icon shrank to the bottom-right corner still washes
# nearly white instead of averaging out to a dim grey.
FLASH_BLEND = 0.2

# Icon theme priority: every installed theme is indexed at startup, these four
# first, in this order. The active Plasma theme is not queried: its name lives
# in a KDE config the app has no other reason to read.
ICON_THEMES = ("breeze-dark", "breeze", "Adwaita", "hicolor")

def _cache_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache")
    return os.path.join(base, "streamdock")


def _clear_cache():
    """Drop the derived image caches at startup.

    Everything in here is rebuilt on demand: icons converted from the installed
    themes and badge composites from the current page. Starting empty means a
    changed drawing (badge size, colours) or a changed theme search list can
    never pick up files written by a previous run.
    """
    shutil.rmtree(_cache_dir(), ignore_errors=True)


def _desktop_id(app_uri):
    """'application://slack.desktop' -> 'slack'.

    Flatpak and Chrome PWA entries use ids that already contain dots
    (com.google.Chrome.flextop...-Default), so only the scheme and the
    .desktop suffix are stripped.
    """
    uri = str(app_uri)
    if "://" in uri:
        uri = uri.split("://", 1)[1]
    if uri.endswith(".desktop"):
        uri = uri[:-len(".desktop")]
    return uri


def _unwrap(value):
    """Strip a jeepney variant tuple ('x', 3) down to its value."""
    if (isinstance(value, tuple) and len(value) == 2
            and isinstance(value[0], str) and len(value[0]) == 1):
        return value[1]
    return value


def _application_dirs():
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [os.path.join(data_home, "applications")]
    dirs += [os.path.join(d, "applications") for d in data_dirs.split(":") if d]
    dirs += [
        os.path.join(os.path.expanduser("~"), ".local", "share", "flatpak",
                     "exports", "share", "applications"),
        "/var/lib/flatpak/exports/share/applications",
    ]
    return [d for d in dirs if os.path.isdir(d)]


def _read_desktop_entry(path):
    """Return {'name': ..., 'icon': ...} from a .desktop file.

    Hand parsed: some entries on this machine are not valid UTF-8 and
    configparser aborts on them.
    """
    try:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return {}

    entry = {}
    in_section = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            in_section = line == "[Desktop Entry]"
            continue
        if not in_section or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "Name" and "name" not in entry:
            entry["name"] = value.strip()
        elif key == "Icon" and "icon" not in entry:
            entry["icon"] = value.strip()
    return entry


def _find_desktop_file(app_id):
    filename = app_id + ".desktop"
    for base in _application_dirs():
        direct = os.path.join(base, filename)
        if os.path.exists(direct):
            return direct
        for root, _dirs, files in os.walk(base):
            if filename in files:
                return os.path.join(root, filename)
    return None


def _icon_size(path):
    """Nominal size of the icon directories in a path.

    A scalable icon renders at any size, so it outranks every fixed variant;
    the @2x directories count double (24x24@2x is a 48 px icon); breeze names
    its size directories with the bare number (apps/22, apps/24).
    """
    for part in path.split(os.sep):
        if part == "scalable":
            return 4096
        match = re.match(r"^(\d+)x(\d+)(?:@(\d+)x)?$", part)
        if match:
            return int(match.group(1)) * int(match.group(3) or 1)
        match = re.match(r"^(\d+)$", part)
        if match:
            return int(match.group(1))
    return 0


def _scandir(path):
    try:
        return list(os.scandir(path))
    except OSError:
        return []


def _icon_dirs(theme_dir):
    """The directories one theme keeps its application icons in.

    Covers the two layouts themes use - <size>/apps/<file> and
    apps/<size>/<file> - without walking icon categories that cannot hold app
    icons.
    """
    dirs = []
    for entry in _scandir(theme_dir):
        if not entry.is_dir():
            continue
        if entry.name == "apps":
            dirs.append(entry.path)
            dirs += [sub.path for sub in _scandir(entry.path) if sub.is_dir()]
        else:
            apps = os.path.join(entry.path, "apps")
            if os.path.isdir(apps):
                dirs.append(apps)
                dirs += [sub.path for sub in _scandir(apps) if sub.is_dir()]
    return dirs


def _scan_theme(theme_dirs, taken):
    """Best icon file per icon name across a theme's app directories.

    `taken` holds the names an earlier, higher-priority theme already settled;
    those are skipped outright, which matters on machines carrying several
    copies of the same large theme set.
    """
    best = {}
    for theme_dir in theme_dirs:
        for directory in _icon_dirs(theme_dir):
            # Nominal size is a property of the directory, not of each file.
            size = _icon_size(directory)
            for entry in _scandir(directory):
                name, ext = os.path.splitext(entry.name)
                if name in taken:
                    continue
                ext = ext.lower()
                if ext not in (".png", ".svg") or not entry.is_file():
                    continue
                # PNG over SVG at equal nominal size: no conversion needed.
                rank = (size, ext == ".png")
                if name not in best or rank > best[name][0]:
                    best[name] = (rank, entry.path)
    return {name: path for name, (rank, path) in best.items()}


def _theme_tag(themes):
    """Cache tag for the set of themes and their order."""
    return hashlib.sha1(
        "|".join(name for name, _dirs in themes).encode("utf-8")).hexdigest()[:8]


def _theme_dirs(preferred=None):
    """Installed themes and their directories, in lookup order.

    The configured theme comes first when it is installed, then the themes the
    desktop environments ship in the order of ICON_THEMES, then everything else
    alphabetically. A theme present in both icon roots keeps the user's copy
    ahead of the system's.
    """
    data_home = os.environ.get("XDG_DATA_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "share")
    by_theme = {}
    for root in (os.path.join(data_home, "icons"), "/usr/share/icons"):
        for entry in _scandir(root):
            if entry.is_dir():
                by_theme.setdefault(entry.name, []).append(entry.path)

    order = []
    if preferred in by_theme:
        order.append(preferred)
    order += [name for name in ICON_THEMES
              if name in by_theme and name not in order]
    order += sorted((name for name in by_theme if name not in order),
                    key=str.casefold)
    return [(name, by_theme[name]) for name in order]


def _build_icon_index(themes):
    """Icon name -> icon file, one entry per name, in theme lookup order.

    Built once at startup. The first theme that carries a name decides where
    that name comes from, so a badge paint only ever does a dict lookup and
    every theme on the machine is covered, not just a hardcoded few.
    """
    index = {}
    for _theme, dirs in themes:
        index.update(_scan_theme(dirs, index))
    return index


def _icon_colour(icon):
    """Mean colour of the icon's visible pixels.

    Transparent pixels are left out instead of being flattened onto a colour:
    an icon that is mostly holes around a solid mark must report the mark's
    colour, not the white a naive RGB conversion would average in.
    """
    mask = icon.getchannel("A").point(lambda alpha: 255 if alpha >= 96 else 0)
    if mask.getbbox() is None:
        return None
    return tuple(ImageStat.Stat(icon.convert("RGB"), mask).mean)


def _relative_luminance(rgb):
    def linear(value):
        value /= 255.0
        return (value / 12.92 if value <= 0.04045
                else ((value + 0.055) / 1.055) ** 2.4)

    red, green, blue = (linear(value) for value in rgb)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _contrast_ratio(rgb_a, rgb_b):
    a, b = _relative_luminance(rgb_a), _relative_luminance(rgb_b)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _plate_rgb(icon):
    """Plate colour with the higher contrast against the icon as a whole."""
    colour = _icon_colour(icon)
    if colour is None:
        return None
    if (_contrast_ratio(colour, PLATE_LIGHT_RGB)
            >= _contrast_ratio(colour, PLATE_DARK_RGB)):
        return PLATE_LIGHT_RGB
    return PLATE_DARK_RGB


class BadgeOverlay:
    """Keeps the badge counters and composites them onto key images."""

    def __init__(self, preferred_theme=None, notification_keys=None):
        self._lock = threading.Lock()
        self._counts = {}    # app_id -> count, active entries only
        self._entries = {}   # app_id -> .desktop entry (name, icon)
        self._icons = {}     # app_id -> icon file path, None if unresolved
        self._rendered = {}  # key -> (base, app_id, count, icon, path)
        self._flashed = {}   # key -> (base, (w, h), flash frame path)
        self._index = {}     # icon name -> icon file, filled at startup
        self._index_ready = threading.Event()
        self._cache_dir = os.path.join(_cache_dir(), "badges")
        self._icon_dir = os.path.join(_cache_dir(), "icons")
        self._stop = threading.Event()
        self._alert = False  # a counter rose; consumed by take_alert()
        self._notification_keys = tuple(
            notification_keys if notification_keys is not None
            else DEFAULT_NOTIFICATION_KEYS)
        themes = _theme_dirs(preferred_theme)
        if preferred_theme and preferred_theme not in {name for name, _ in themes}:
            print(f"Badge icon theme '{preferred_theme}' is not installed",
                  flush=True)
        self._theme_tag = _theme_tag(themes)
        _clear_cache()

        # Scanning every theme takes a second or two and has nothing to do with
        # the device, so it runs alongside startup; the listener waits for it
        # before resolving its first icon.
        if MatchRule is None:
            print("Badge support disabled: the 'jeepney' module is missing",
                  flush=True)
            return

        threading.Thread(target=self._load_icon_index, args=(themes,),
                         daemon=True).start()
        thread = threading.Thread(target=self._listen_loop, daemon=True)
        thread.start()

    # -- badge state -------------------------------------------------------

    def _listen_loop(self):
        # The session bus outlives this app in every normal case, but a killed
        # session bus or a failed AddMatch must not silently end badge
        # support for the rest of the process lifetime.
        while not self._stop.is_set():
            try:
                self._listen_once()
            except Exception as exc:
                print(f"Badge listener: {exc}", flush=True)
                time.sleep(2.0)

    def _listen_once(self):
        # No path filter: emitters use different object paths
        # (/com/canonical/Unity/LauncherEntry, per-app hashed paths, ...), only
        # interface and member are shared.
        rule = MatchRule(type="signal", interface=UNITY_INTERFACE,
                         member=UNITY_MEMBER)
        connection = open_dbus_connection(bus="SESSION")
        try:
            connection.send_and_get_reply(message_bus.AddMatch(rule))
            with connection.filter(rule) as queue:
                while not self._stop.is_set():
                    try:
                        message = connection.recv_until_filtered(
                            queue, timeout=1.0)
                    except TimeoutError:
                        continue
                    self._handle_update(message.body)
        finally:
            connection.close()

    def _handle_update(self, body):
        try:
            app_uri, properties = body
        except (TypeError, ValueError):
            return
        app_id = _desktop_id(app_uri)
        if not app_id:
            return

        count = _unwrap(properties.get("count", 0))
        visible = _unwrap(properties.get("count-visible", True))
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 0
        visible = bool(visible) and count > 0

        # Resolve name and icon here, on the listener thread: the icon lookup
        # touches the icon themes and may run rsvg-convert, which must not
        # happen inside a refresh tick that holds the device lock. Doing it
        # before the count becomes visible also means the first paint already
        # carries the icon, so an arrival costs one key write, not two.
        self._ensure_icon(app_id)

        with self._lock:
            previous = self._counts.get(app_id, 0)
            if visible:
                self._counts[app_id] = count
                # A rise, or an app entering the list, is what the panel
                # flashes for; a drop or a removal must stay quiet.
                if count > previous:
                    self._alert = True
            else:
                self._counts.pop(app_id, None)

    def _entry(self, app_id):
        """The .desktop entry of an app, cached; {} when there is none."""
        with self._lock:
            if app_id in self._entries:
                return self._entries[app_id]
        path = _find_desktop_file(app_id)
        entry = _read_desktop_entry(path) if path else {}
        with self._lock:
            self._entries[app_id] = entry
        return entry

    def _display_name(self, app_id):
        name = self._entry(app_id).get("name") or app_id
        return name

    def visible(self):
        """Active badges as (app_id, count), alphabetically by app name."""
        with self._lock:
            items = list(self._counts.items())
        items.sort(key=lambda item: (self._display_name(item[0]).casefold(),
                                     item[0]))
        return items[:len(self._notification_keys)]

    def take_alert(self):
        """True once after a counter rose or an app entered the badge list."""
        with self._lock:
            alert, self._alert = self._alert, False
        return alert

    # -- rendering ---------------------------------------------------------

    def apply(self, device, entries):
        """Draw notification icons (with counts) onto the configured keys.

        `entries` maps key -> image path (or None for a key without an icon on
        the current page). Returns the same mapping with a composited path for
        every key that carries a badge. A notification key that is also a page
        key composites over the page icon; any other key gets a standalone
        notification icon on a plain background.

        The badge list position N maps to the Nth key in ``self._notification_keys``.
        """
        badges = self.visible()
        if not badges:
            self._rendered.clear()
            return entries

        result = dict(entries)
        rendered = {}
        for idx, key in enumerate(self._notification_keys):
            if idx >= len(badges):
                break
            app_id, count = badges[idx]
            base = result.get(key)
            icon = self._icon(app_id)
            cached = self._rendered.get(key)
            if cached and cached[:4] == (base, app_id, count, icon):
                rendered[key] = cached
                result[key] = cached[4]
                continue
            try:
                path = self._render(device, base, app_id, count, icon)
            except Exception as exc:
                # A broken icon or an unreadable base image must never take
                # the refresh loop down; that key just keeps its plain icon.
                print(f"Badge render failed for {app_id}: {exc}", flush=True)
                continue
            rendered[key] = (base, app_id, count, icon, path)
            result[key] = path

        self._rendered = rendered
        return result

    def _render(self, device, base, app_id, count, icon):
        # Draw straight onto the page icon in plain display orientation: the
        # SDK rotates every key image on upload, so a file that is correct for
        # a key without badge is correct for a key with one too. Pre-rotating
        # here would turn the badge into the device's frame and show it tipped.
        image = self._base_image(device, base)
        if base:
            # A badge takes the top-left corner, so the page icon gives up that
            # space and moves, shrunk, to the bottom-right half of the key.
            side = min(image.size)
            main_px = max(1, round(side / 2))
            main = image.copy()
            main.thumbnail((main_px, main_px), Image.LANCZOS)
            image = Image.new("RGBA", image.size, (0, 0, 0, 255))
            image.paste(main, (image.size[0] - main.width,
                               image.size[1] - main.height), main)
        self._draw_badge(image, icon, count, base)
        return self._write(image)

    def _write(self, image):
        # Hash the composed pixels, not its inputs: a change to how a frame is
        # drawn then produces new files instead of silently serving the cached
        # output of the previous drawing code.
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        data = buffer.getvalue()
        name = hashlib.sha1(data).hexdigest()[:16]
        path = os.path.join(self._cache_dir, name + ".png")
        if not os.path.exists(path):
            os.makedirs(self._cache_dir, exist_ok=True)
            with open(path, "wb") as f:
                f.write(data)
        return path

    def flash(self, device, entries):
        """A bright frame for every notification key, built from its image.

        Used as the visual alert when a counter rises: the page icon (with its
        badge, if any) is washed out over white, and a key without an icon
        becomes a plain white frame. Keys outside ``_notification_keys`` keep
        their normal image. Frames go through the same pixel-hash cache as the
        badge composites.
        """
        size = device.key_image_format()["size"]
        white = Image.new("RGB", size, (255, 255, 255))
        result = dict(entries)
        flashed = {}
        for key in self._notification_keys:
            base = entries.get(key)
            cached = self._flashed.get(key)
            if cached and cached[:2] == (base, size):
                flashed[key] = cached
                result[key] = cached[2]
                continue
            frame = Image.new("RGBA", size, (255, 255, 255, 255))
            if base:
                path = base if os.path.isabs(base) else os.path.join(
                    APP_DIR, base)
                try:
                    shot = Image.open(path).convert("RGBA").resize(
                        size, Image.LANCZOS)
                except Exception as exc:
                    # Same rule as the badge render: a broken image must never
                    # take the refresh loop down, the key keeps its plain icon.
                    print(f"Flash render failed for {base}: {exc}", flush=True)
                    continue
                frame = Image.alpha_composite(frame, shot)
            try:
                out = self._write(Image.blend(white, frame.convert("RGB"),
                                              FLASH_BLEND))
            except Exception as exc:
                print(f"Flash write failed for {base}: {exc}", flush=True)
                continue
            flashed[key] = (base, size, out)
            result[key] = out
        self._flashed = flashed
        return result

    def _base_image(self, device, base):
        if not base:
            return Image.new("RGB", device.key_image_format()["size"],
                             (0, 0, 0))
        path = base if os.path.isabs(base) else os.path.join(APP_DIR, base)
        return Image.open(path).convert("RGBA")

    def _draw_badge(self, image, icon_path, count, base):
        draw = ImageDraw.Draw(image)
        # Everything is a fraction of the image, so a badge looks the same on
        # the 128/256/512 px page icons and on an icon-less black key.
        # The icon takes up 1/2 of the button side (was 0.34 ≈ 1/3).
        side = min(image.size) if base else min(image.size) * 2
        icon_px = max(6, round(side / 2))
        margin = max(1, round(0.02 * side)) if base else 0
        bubble = max(10, round(0.26 * side))

        label = "99+" if count > 99 else str(count)
        font = None

        if icon_path:
            icon = Image.open(icon_path).convert("RGBA")
            icon.thumbnail((icon_px, icon_px), Image.LANCZOS)
            # Bubble rides on the icon's bottom-right corner.
            bubble_x = margin + icon.width - round(0.06 * side) if base else margin + icon.width / 2
            bubble_y = margin + icon.height - bubble / 2
        else:
            icon = None
            bubble_x = margin + bubble // 2
            bubble_y = margin + bubble // 2

        radius = bubble // 2

        # One plate behind icon and counter, coloured against what the icon
        # actually shows. Without it a dark logo disappears into a dark key
        # and a light one into a light page icon.
        if icon is not None:
            plate = _plate_rgb(icon)
            if plate is not None:
                pad = max(1, round(0.03 * side)) if base else 0
                left = max(0, margin - pad)
                top = max(0, margin - pad)
                right = min(image.width,
                            max(margin + icon.width, bubble_x + radius) + pad)
                bottom = min(image.height,
                             max(margin + icon.height, bubble_y + radius) + pad)
                draw.rounded_rectangle(
                    [left, top, right, bottom],
                    radius=max(2, round(0.22 * min(right - left,
                                                   bottom - top))),
                    fill=plate)
                image.paste(icon, (margin, margin), icon)

        draw.ellipse(
            [bubble_x - radius, bubble_y - radius,
             bubble_x + radius, bubble_y + radius],
            fill=BADGE_RGB)

        inner = bubble - max(2, round(0.12 * bubble))
        for size in range(max(8, round(bubble * 0.62)), 6, -1):
            font = ImageFont.truetype(FONT_PATH, size)
            box = draw.textbbox((0, 0), label, font=font)
            text_w, text_h = box[2] - box[0], box[3] - box[1]
            if text_w <= inner and text_h <= inner:
                break
        if font is None:
            return
        draw.text(
            (bubble_x - text_w / 2 - box[0], bubble_y - text_h / 2 - box[1]),
            label, font=font, fill=BADGE_TEXT_RGB)

    # -- icon lookup -------------------------------------------------------

    def _icon(self, app_id):
        """Resolved icon file for an app, or None; never does the lookup."""
        with self._lock:
            return self._icons.get(app_id)

    def _load_icon_index(self, themes):
        try:
            self._index = _build_icon_index(themes)
        except Exception as exc:
            print(f"Badge icon index failed: {exc}", flush=True)
        finally:
            self._index_ready.set()

    def _ensure_icon(self, app_id):
        """Resolve one app's icon once, and remember it (also when none)."""
        with self._lock:
            if app_id in self._icons:
                return self._icons[app_id]
        # Only the listener thread gets here, so waiting for the startup scan
        # costs nothing that matters and guarantees the first paint of a badge
        # already carries its icon.
        self._index_ready.wait()
        try:
            path = self._resolve_icon(app_id)
        except Exception as exc:
            print(f"Badge icon lookup failed for {app_id}: {exc}", flush=True)
            path = None
        with self._lock:
            self._icons[app_id] = path
        return path

    def _resolve_icon(self, app_id):
        os.makedirs(self._icon_dir, exist_ok=True)
        cached = os.path.join(
            self._icon_dir, f"{app_id}.{self._theme_tag}.png")
        if os.path.exists(cached):
            return cached

        # An Icon= value is either an absolute path (Chrome PWAs, JetBrains,
        # hand-made entries) or a theme name. A dead absolute path is a stale
        # entry rather than "no icon", so its basename, then the entry's Name
        # as a theme name, get a try before the desktop id does. Every name is
        # looked up in the startup index, never on disk.
        entry = self._entry(app_id)
        icon = entry.get("icon")
        names = []
        if icon and os.path.isabs(icon):
            if os.path.exists(icon):
                return self._convert_icon(icon, cached)
            names.append(os.path.splitext(os.path.basename(icon))[0])
        elif icon:
            names.append(icon)
        if entry.get("name"):
            names.append(entry["name"].lower().replace(" ", "-"))
        names.append(app_id)

        for name in names:
            source = self._index.get(name)
            if source:
                return self._convert_icon(source, cached)
        return None

    def set_notification_keys(self, notification_keys):
        self._notification_keys = notification_keys

    @staticmethod
    def _convert_icon(source, cached):
        if source.lower().endswith(".svg"):
            converter = shutil.which("rsvg-convert")
            if not converter:
                return None
            subprocess.run(
                [converter, "-w", "256", "-h", "256", source, "-o", cached],
                check=True, timeout=10)
        else:
            Image.open(source).convert("RGBA").save(cached, "PNG")
        return cached
