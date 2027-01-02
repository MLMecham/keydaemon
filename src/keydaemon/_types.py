LOOP_FOREVER = -1

GLOBAL_KILL_KEY = "<ctrl>+<shift>+<alt>+<f12>"

MOUSE_BUTTONS = {"left", "right", "middle"}

TAP_DURATION_MIN = 0.04
TAP_DURATION_MAX = 0.08
TAP_STOP_CHECK = 0.5  # a long tap notices a stop within this many seconds

POSITION_JITTER_PX = 5

SMOOTH_STEPS = 20
SMOOTH_STEP_DELAY = 0.01

SCHEDULER_TICK = 0.05
COLOR_METHOD = "channel"       # red, green and blue must each be close
COLOR_TOLERANCE = 4.0          # on hextol's 0 to 100 scale; 4 is 10 out of 255
HUE_TOLERANCE = 5.0            # hue measures an angle, and 5 is 9 degrees

COLOR_POLL_INTERVAL = 0.5      # how often wait_for_color looks, unless told otherwise
COLOR_POLL_FAST = 0.05         # looking more often than this gets a warning
COLOR_AREA_LARGE = 800 * 600   # so does checking more pixels than this
