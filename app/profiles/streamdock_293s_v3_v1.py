class StreamDock293sV3V1:
    """Profile for the 293sV3 device (15 main keys + 3 secondary screen keys).

    The 293sV3 has 15 display keys (1-15) and 3 secondary screen keys (16-18)
    that support display-only functionality.

    display_keys: keys 1-18 (all display-capable keys)
    notification_keys: keys 1-8 receive badge counters; keys 16-18 show standalone
      notification icons on the secondary screen.
    """
    display_keys = tuple(range(1, 16))
    notification_keys = tuple(range(16, 19))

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
            "default": self._transpose_button_matrix({
                16: (),
                17: (),
                18: (),
            }),
            "layers": {
                0: [
                    self._transpose_button_matrix({
                        1: self.hass.scene("meetingmodus_ohne_kamera"),
                        2: self.hass.scene("meetingmodus"),
                        3: self.hass.scene("vogelmodus"),
                        4: self.hass.scene("nachtmodus"),
                        5: self.hass.scene("pause"),

                        6: self.mpd.previous(),
                        7: self.mpd.toggle(),
                        8: self.mpd.next(),
                        9: self.playerctl.toggle(),
                        10: self.loginctl.toggle_lock(),

                        11: self.pulse.toggle_default_sink_mute(),
                        12: self.pulse.switch_default_source(),
                        13: self.ydotool.action("freeze", "56:1 42:1 33:1 wait 56:0 42:0 33:0"),
                        15: (
                            lambda: self.layers.set_layer(10),
                            "images/layers.png",
                        ),
                    })
                ],
                10: [
                    self._transpose_button_matrix({
                        5: (
                            lambda: self._sleep(),
                            "images/screen_off.png"
                        ),

                        6: (
                            lambda: self.layers.set_layer(20),
                            "images/elite_dangerous.png",
                        ),
                        7: (
                            lambda: self.layers.set_layer(21),
                            "images/x4_foundations.png",
                        ),
                        15: (
                            lambda: self.layers.set_layer(0),
                            "images/home.png",
                        ),
                    })
                ],
                20: [
                    self._transpose_button_matrix({
                        1: self.elite.cockpit_mode(),
                        2: self.elite.cargo_scoop(),

                        4: self.elite.landing_gear(),
                        5: self.elite.lights(),

                        9: self.elite.night_vision(),
                        10: self.elite.hardpoints(),

                        6: self.elite.fire_group(0),
                        7: self.elite.fire_group(1),
                        8: self.elite.fire_group(2),
                        11: self.elite.fire_group(3),

                        12: self.elite.fire_group(4),
                        13: self.elite.fire_group(5),

                        15: (
                            lambda: self.layers.set_layer(10),
                            "images/layers.png",
                        ),
                    })
                ],
                21: [
                    self._transpose_button_matrix({
                        1: self.ydotool.action("short_scan", "42:1 3:1 wait 42:0 3:0", toggle=False),
                        2: self.ydotool.action("long_scan", "42:1 4:1 wait 42:0 4:0", toggle=False),
                        3: self.ydotool.action("seta", "42:1 5:1 wait 42:0 5:0", toggle=False),
                        4: self.ydotool.action("comms", "46:1 wait 46:0", toggle=False),

                        15: (
                            lambda: self.layers.set_layer(10),
                            "images/layers.png",
                        ),
                    })
                ],

                99: [
                    self._transpose_button_matrix({
                        index: (
                            lambda: self.layers.set_layer(10),
                            "",
                        ) for index in range(1, 16)
                    })
                ],
            }
        }

    def _transpose_button_matrix(self, buttons):

        return {k: v for k, v in {
            13: buttons.get(1),
            10: buttons.get(2),
            7: buttons.get(3),
            4: buttons.get(4),
            1: buttons.get(5),

            14: buttons.get(6),
            11: buttons.get(7),
            8: buttons.get(8),
            5: buttons.get(9),
            2: buttons.get(10),

            15: buttons.get(11),
            12: buttons.get(12),
            9: buttons.get(13),
            6: buttons.get(14),
            3: buttons.get(15),

            16: buttons.get(16),
            17: buttons.get(17),
            18: buttons.get(18),
        }.items() if v is not None}

    def _sleep(self):
        self.layers.set_layer(99)
        self.layers.device.sleepScreen()
