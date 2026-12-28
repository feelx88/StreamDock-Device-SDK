class StreamDock293sV3V1:
    """Profile for the 293sV3 device (15 main keys + 3 secondary screen keys).

    The 293sV3 has 15 display keys (1-15) and 3 secondary screen keys (16-18)
    that support display-only functionality. This profile maps the first 8 keys
    to scene controls and playback, and keys 16-18 to mic/output settings.

    display_keys: keys 1-18 (all display-capable keys)
    notification_keys: keys 1-8 receive badge counters; keys 16-18 show standalone
      notification icons on the secondary screen.
    """
    display_keys = tuple(range(1, 19))
    notification_keys = tuple(range(1, 9))

    def __init__(self, ydotool, pulse, hass, mpd, playerctl, loginctl, elite, layers):
        self.ydotool = ydotool
        self.pulse = pulse
        self.hass = hass
        self.mpd = mpd
        self.playerctl = playerctl
        self.loginctl = loginctl
        self.elite = elite
        self.layers = layers

    def get_mappings(self):
        return {
            "default": {
                1: self.hass.scene("phone"),
                2: self.hass.scene("meetingmodus"),
                3: self.hass.scene("day"),
                4: self.hass.scene("night"),
                5: self.hass.scene("pause"),
                6: self.mpd.previous(),
                7: self.mpd.toggle(),
                8: self.mpd.next(),
                9: self.hass.toggle_service(
                    "lock_lockscreen",
                ),
                10: self.pulse.toggle_default_source_mute(),
                11: self.pulse.change_default_source_volume(-5),
                12: self.pulse.change_default_source_volume(5),
                13: self.hass.toggle_service(
                    "output_switch",
                ),
                14: self.pulse.switch_default_source(),
                15: self.hass.toggle_service(
                    "mic_mute",
                ),
                # Secondary screen keys 16-18: mic and output stuff
                16: self.hass.toggle_service(
                    "mic_mute",
                ),
                17: self.pulse.switch_default_source(),
                18: self.hass.toggle_service(
                    "output_switch",
                ),
            },
            "layers": {
                0: [
                    {
                        1: self.hass.scene("phone"),
                        2: self.hass.scene("meetingmodus"),
                        3: self.hass.scene("day"),
                        4: self.hass.scene("night"),
                        5: self.hass.scene("pause"),
                        6: self.mpd.previous(),
                        7: self.mpd.toggle(),
                        8: self.mpd.next(),
                        9: self.hass.toggle_service(
                            "lock_lockscreen",
                        ),
                        10: self.pulse.toggle_default_source_mute(),
                        11: self.pulse.change_default_source_volume(-5),
                        12: self.pulse.change_default_source_volume(5),
                        13: self.hass.toggle_service(
                            "output_switch",
                        ),
                        14: self.pulse.switch_default_source(),
                        15: self.hass.toggle_service(
                            "mic_mute",
                        ),
                        16: self.hass.toggle_service(
                            "mic_mute",
                        ),
                        17: self.pulse.switch_default_source(),
                        18: self.hass.toggle_service(
                            "output_switch",
                        ),
                    }
                ]
            }
        }