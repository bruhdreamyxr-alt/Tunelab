"""TuneLab desktop palettes, custom colors and contrast calculations."""
from functools import lru_cache
import re
from typing import Optional


def _rel_luminance(color: str) -> float:
    """WCAG relative luminance of a ``#rrggbb`` color (0.0 .. 1.0)."""
    c = str(color).lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    try:
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return 0.0

    def _lin(ch: float) -> float:
        return ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4

    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _contrast(fg: str, bg: str) -> float:
    """WCAG contrast ratio between two colors (1.0 .. 21.0)."""
    a, b = _rel_luminance(fg), _rel_luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


@lru_cache(maxsize=4096)
def _mix(a: str, b: str, t: float) -> str:
    """Blend two '#rrggbb' colors; ``t``=0 keeps ``a``, ``t``=1 gives ``b``."""
    def rgb(c):
        c = (c or "#000000").strip().lstrip("#")
        if len(c) == 3:
            c = "".join(ch * 2 for ch in c)
        try:
            return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
        except ValueError:
            return (0, 0, 0)

    ca, cb = rgb(a), rgb(b)
    return "#%02x%02x%02x" % tuple(
        int(round(ca[i] + (cb[i] - ca[i]) * t)) for i in range(3))


COLOR_THEMES = {
    'MediaDrop Dark': {
        'bg': '#101216', 'surface': '#191c22', 'sidebar': '#13161b',
        'sidebar_active': '#222920', 'hover': '#2b3038',
        'accent': '#b9f45e', 'accent_hover': '#a5df4c',
        'text': '#edf0f5', 'sub': '#8792a6',
        'success': '#b9f45e', 'success_hover': '#a5df4c',
        'warning': '#f0b57f', 'warning_hover': '#d99b62',
        'danger': '#fa7185', 'danger_hover': '#db5d70',
        'purple': '#ad8ae8', 'purple_hover': '#9573cf',
        'mode': 'dark',
    },
    'TuneLab Dark': {
        'bg': '#1e1e24', 'surface': '#2b2b2b', 'sidebar': '#1b2532',
        'sidebar_active': '#2c3e50', 'hover': '#34495e',
        'accent': '#3498db', 'accent_hover': '#2980b9',
        'text': '#ecf0f1', 'sub': '#9baaab',
        'success': '#27ae60', 'success_hover': '#229954',
        'warning': '#f39c12', 'warning_hover': '#d68910',
        'danger': '#e74c3c', 'danger_hover': '#c0392b',
        'purple': '#9e56bc', 'purple_hover': '#7d3c98',
        'mode': 'dark',
    },
    'Serika Dark': {
        'bg': '#323437', 'surface': '#2c2e31', 'sidebar': '#2c2e31',
        'sidebar_active': '#3c4043', 'hover': '#3c4043',
        'accent': '#e2b714', 'accent_hover': '#c9a512',
        'text': '#d1d0c5', 'sub': '#a9aaad',
        'success': '#9ece6a', 'success_hover': '#86c05b',
        'warning': '#e0af68', 'warning_hover': '#c99a55',
        'danger': '#f7768e', 'danger_hover': '#dd6578',
        'purple': '#bb9af7', 'purple_hover': '#a586dd',
        'mode': 'dark',
    },
    'Midnight': {
        'bg': '#0f1220', 'surface': '#161b2c', 'sidebar': '#121728',
        'sidebar_active': '#202842', 'hover': '#1e2740',
        'accent': '#5b8cff', 'accent_hover': '#4a78e0',
        'text': '#dde5f5', 'sub': '#8590a8',
        'success': '#3fd08f', 'success_hover': '#36b67c',
        'warning': '#ffb454', 'warning_hover': '#e09c3f',
        'danger': '#ff5d73', 'danger_hover': '#e04f63',
        'purple': '#a78bfa', 'purple_hover': '#8f74e0',
        'mode': 'dark',
    },
    'Moon': {
        'bg': '#22243a', 'surface': '#2a2c46', 'sidebar': '#26283f',
        'sidebar_active': '#343655', 'hover': '#313350',
        'accent': '#b4b4fc', 'accent_hover': '#9c9ce8',
        'text': '#e4e4f4', 'sub': '#9fa1bc',
        'success': '#8fd6a4', 'success_hover': '#77bd8c',
        'warning': '#f0c987', 'warning_hover': '#d8b06c',
        'danger': '#ef8a9a', 'danger_hover': '#d76f81',
        'purple': '#c9b8ff', 'purple_hover': '#b09ceb',
        'mode': 'dark',
    },
    'Nord': {
        'bg': '#2e3440', 'surface': '#333b4a', 'sidebar': '#2b313c',
        'sidebar_active': '#3b4252', 'hover': '#434c5e',
        'accent': '#88c0d0', 'accent_hover': '#74aec0',
        'text': '#eceff4', 'sub': '#a7afbe',
        'success': '#a3be8c', 'success_hover': '#90aa7b',
        'warning': '#ebcb8b', 'warning_hover': '#d4b574',
        'danger': '#c36a73', 'danger_hover': '#a8535c',
        'purple': '#b48ead', 'purple_hover': '#9e7a97',
        'mode': 'dark',
    },
    'Gruvbox Dark': {
        # ``sidebar`` was bg (#282828): the rail had no fill of its own and read
        # as a hairline outline drawn on the window rather than as a panel.
        # bg0_hard is the same family one step down, like every other palette.
        'bg': '#282828', 'surface': '#32302f', 'sidebar': '#1d2021',
        'sidebar_active': '#3c3836', 'hover': '#45403d',
        'accent': '#fabd2f', 'accent_hover': '#e3a91c',
        'text': '#ebdbb2', 'sub': '#aca195',
        'success': '#b8bb26', 'success_hover': '#a4a71f',
        'warning': '#fe8019', 'warning_hover': '#e56f10',
        'danger': '#fb4934', 'danger_hover': '#e13c28',
        'purple': '#d3869b', 'purple_hover': '#bd6f84',
        'mode': 'dark',
    },
    'Dracula': {
        'bg': '#282a36', 'surface': '#2d2f3d', 'sidebar': '#21222c',
        'sidebar_active': '#44475a', 'hover': '#44475a',
        'accent': '#bd93f9', 'accent_hover': '#a67fd6',
        'text': '#f8f8f2', 'sub': '#aeb7d0',
        'success': '#50fa7b', 'success_hover': '#40d466',
        'warning': '#f1fa8c', 'warning_hover': '#d4dd72',
        'danger': '#ff5555', 'danger_hover': '#e04646',
        'purple': '#ff79c6', 'purple_hover': '#e066ad',
        'mode': 'dark',
    },
    'Tokyo Night': {
        'bg': '#1a1b26', 'surface': '#1f2335', 'sidebar': '#16161e',
        'sidebar_active': '#24283b', 'hover': '#292e42',
        'accent': '#7aa2f7', 'accent_hover': '#668ad6',
        'text': '#c0caf5', 'sub': '#8890b4',
        'success': '#9ece6a', 'success_hover': '#86b655',
        'warning': '#e0af68', 'warning_hover': '#c8954f',
        'danger': '#f7768e', 'danger_hover': '#dd6078',
        'purple': '#bb9af7', 'purple_hover': '#a282dd',
        'mode': 'dark',
    },
    'Catppuccin Mocha': {
        'bg': '#1e1e2e', 'surface': '#25273a', 'sidebar': '#181825',
        'sidebar_active': '#313244', 'hover': '#45475a',
        'accent': '#89b4fa', 'accent_hover': '#7098d6',
        'text': '#cdd6f4', 'sub': '#979aab',
        'success': '#a6e3a1', 'success_hover': '#8ec688',
        'warning': '#f9e2af', 'warning_hover': '#dcc792',
        'danger': '#f38ba8', 'danger_hover': '#d6738f',
        'purple': '#cba6f7', 'purple_hover': '#b08cd6',
        'mode': 'dark',
    },
    'Solarized Light': {
        'bg': '#fdf6e3', 'surface': '#eee8d5', 'sidebar': '#eee8d5',
        'sidebar_active': '#d6cdb7', 'hover': '#c9bfa5',
        'accent': '#268bd2', 'accent_hover': '#1f74b0',
        'text': '#073642', 'sub': '#485a60',
        'success': '#7a8c00', 'success_hover': '#6f8000',
        'warning': '#a87f00', 'warning_hover': '#9a7500',
        'danger': '#dc322f', 'danger_hover': '#c22a27',
        'purple': '#6c71c4', 'purple_hover': '#5a5eae',
        'mode': 'light',
    },
    'Gruvbox Light': {
        'bg': '#fbf1c7', 'surface': '#f2e5bc', 'sidebar': '#f2e5bc',
        'sidebar_active': '#e5d4a8', 'hover': '#d6c594',
        'accent': '#b57614', 'accent_hover': '#9a6410',
        'text': '#3c3836', 'sub': '#635850',
        'success': '#79740e', 'success_hover': '#65600b',
        'warning': '#af3a03', 'warning_hover': '#943002',
        'danger': '#9d0006', 'danger_hover': '#850005',
        'purple': '#8f3f71', 'purple_hover': '#7a355f',
        'mode': 'light',
    },


    'Monokai': {
        'bg': '#272822', 'surface': '#2f3028', 'sidebar': '#24251f',
        'sidebar_active': '#3e3d32', 'hover': '#49483e',
        'accent': '#f92672', 'accent_hover': '#e01d61',
        'text': '#f8f8f2', 'sub': '#aba796',
        'success': '#a6e22e', 'success_hover': '#92ca24',
        'warning': '#e6db74', 'warning_hover': '#cfc765',
        'danger': '#ff5c57', 'danger_hover': '#e64b46',
        'purple': '#ae81ff', 'purple_hover': '#9568e8',
        'mode': 'dark',
    },
    'Metropolis': {
        'bg': '#100f12', 'surface': '#19181c', 'sidebar': '#141317',
        'sidebar_active': '#26242b', 'hover': '#211f26',
        'accent': '#f5c66b', 'accent_hover': '#dfae53',
        'text': '#e6e6e6', 'sub': '#8d8b93',
        'success': '#7ad2af', 'success_hover': '#63bd97',
        'warning': '#e6a532', 'warning_hover': '#cd8f24',
        'danger': '#ed5c65', 'danger_hover': '#d24952',
        'purple': '#b195ca', 'purple_hover': '#987cb0',
        'mode': 'dark',
    },
    'Horizon': {
        'bg': '#1c1e26', 'surface': '#252837', 'sidebar': '#191b24',
        'sidebar_active': '#2e3040', 'hover': '#31344a',
        'accent': '#ee6a8c', 'accent_hover': '#d55677',
        'text': '#d5d6da', 'sub': '#9599a7',
        'success': '#59d3b2', 'success_hover': '#47bb9c',
        'warning': '#f0975c', 'warning_hover': '#d67f45',
        'danger': '#e95678', 'danger_hover': '#cf4463',
        'purple': '#b877db', 'purple_hover': '#9f5fc2',
        'mode': 'dark',
    },
    'Laserbeam': {
        'bg': '#181c22', 'surface': '#212730', 'sidebar': '#161a20',
        'sidebar_active': '#242c37', 'hover': '#2b3441',
        'accent': '#5cf2ff', 'accent_hover': '#3fd9e6',
        'text': '#d8dee7', 'sub': '#8996a4',
        'success': '#5cf2b4', 'success_hover': '#43d89a',
        'warning': '#ffd166', 'warning_hover': '#e6b94f',
        'danger': '#ff6b81', 'danger_hover': '#e64f66',
        'purple': '#c792ea', 'purple_hover': '#ad74d6',
        'mode': 'dark',
    },
    'Botanical': {
        'bg': '#141b16', 'surface': '#1c2620', 'sidebar': '#111814',
        'sidebar_active': '#22302a', 'hover': '#2a3a31',
        'accent': '#a3cfa4', 'accent_hover': '#8ab98b',
        'text': '#dce8dd', 'sub': '#859989',
        'success': '#8fce91', 'success_hover': '#79b67c',
        'warning': '#d9b56a', 'warning_hover': '#c19e51',
        'danger': '#e08c8c', 'danger_hover': '#c97272',
        'purple': '#b9a3d1', 'purple_hover': '#a189bc',
        'mode': 'dark',
    },
    'Velvet Purple': {
        'bg': '#1a1424', 'surface': '#241c30', 'sidebar': '#16101e',
        'sidebar_active': '#3a2e52', 'hover': '#2e2442',
        'accent': '#a855f7', 'accent_hover': '#9333ea',
        'text': '#e9dff5', 'sub': '#a499b2',
        'success': '#4ade80', 'success_hover': '#22c55e',
        'warning': '#fbbf24', 'warning_hover': '#f59e0b',
        'danger': '#f87171', 'danger_hover': '#ef4444',
        'purple': '#c084fc', 'purple_hover': '#a855f7',
        'mode': 'dark',
    },
    'Pure Purple': {
        'bg': '#1a0a2e', 'surface': '#2d1b4e', 'sidebar': '#150826',
        'sidebar_active': '#4c1d95', 'hover': '#3b2670',
        'accent': '#a855f7', 'accent_hover': '#9333ea',
        'text': '#f3e8ff', 'sub': '#b09fcb',
        'success': '#c084fc', 'success_hover': '#a855f7',
        'warning': '#e879f9', 'warning_hover': '#d946ef',
        'danger': '#f472b6', 'danger_hover': '#ec4899',
        'purple': '#e879f9', 'purple_hover': '#d946ef',
        'mode': 'dark',
    },
    'Crimson': {
        'bg': '#1a1012', 'surface': '#241618', 'sidebar': '#160d0f',
        'sidebar_active': '#3a1f23', 'hover': '#352024',
        'accent': '#ef4444', 'accent_hover': '#dc2626',
        'text': '#f5e6e8', 'sub': '#a5888c',
        'success': '#4ade80', 'success_hover': '#22c55e',
        'warning': '#fbbf24', 'warning_hover': '#f59e0b',
        'danger': '#f87171', 'danger_hover': '#ef4444',
        'purple': '#c084fc', 'purple_hover': '#a855f7',
        'mode': 'dark',
    },
    'Soft Lilac Light': {
        'bg': '#f5f0fa', 'surface': '#ffffff', 'sidebar': '#ebe3f2',
        'sidebar_active': '#d6c8e6', 'hover': '#e0d2ec',
        'accent': '#9333ea', 'accent_hover': '#7e22ce',
        'text': '#2d1f3d', 'sub': '#5e506c',
        'success': '#149644', 'success_hover': '#15803d',
        'warning': '#c56c05', 'warning_hover': '#b45309',
        'danger': '#dc2626', 'danger_hover': '#b91c1c',
        'purple': '#a855f7', 'purple_hover': '#9333ea',
        'mode': 'light',
    },
    'Serika Light': {
        'bg': '#e8e8e8', 'surface': '#f4f4f4', 'sidebar': '#dddddd',
        'sidebar_active': '#cccccc', 'hover': '#d4d4d4',
        'accent': '#444444', 'accent_hover': '#2f2f2f',
        'text': '#323437', 'sub': '#555758',
        'success': '#398c64', 'success_hover': '#35855d',
        'warning': '#a07625', 'warning_hover': '#b07f24',
        'danger': '#c94949', 'danger_hover': '#ad3c3c',
        'purple': '#7d5bb5', 'purple_hover': '#694a9e',
        'mode': 'light',
    },
}

CUSTOM_THEME_NAME = 'My Theme'

# The roles a user picks. Order is the display order: structure first, then the
# text that sits on it, then the semantics that colour status.
CUSTOM_THEME_ROLES = (
    'bg', 'surface', 'sidebar',
    'text', 'sub', 'accent',
    'success', 'warning', 'danger', 'purple',
)

# Roles that are never offered, because a hand-picked palette cannot get them
# right and should not pretend to. ``sidebar_active`` is the selected-nav fill
# and ``hover`` is the one-pixel step between a card and the window behind it;
# both have to stay close to their own neighbours, which is a judgement the
# derivation can make and a colour picker cannot. Deriving them is also what
# keeps the card from growing two more rows the user would have to understand.
CUSTOM_DERIVED_ROLES = {
    # derived role -> (source role, how far to lift it)
    # sidebar_active is capped low deliberately. It is the selected-nav pill, and
    # it has to hold 'sub' at 4.5:1 while the pill is a *lighter* step than the
    # sidebar it sits on. Every preset still passes at 0.06; 0.08 and above
    # push 'sub' on sidebar_active under 4.5 on at least one seeded palette.
    'sidebar_active': ('sidebar', 0.06),
    'hover': ('surface', 0.14),
}

# base role -> the hover role derived from it.
CUSTOM_THEME_HOVERS = {
    'accent': 'accent_hover', 'success': 'success_hover',
    'warning': 'warning_hover', 'danger': 'danger_hover',
    'purple': 'purple_hover',
}

CUSTOM_CONTRAST_PAIRS = (
    ('text', 'bg', 4.5), ('text', 'surface', 4.5), ('text', 'sidebar', 4.5),
    ('text', 'sidebar_active', 4.5),
    ('sub', 'bg', 4.5), ('sub', 'surface', 4.5), ('sub', 'sidebar', 4.5),
    ('sub', 'sidebar_active', 4.5),
    ('accent', 'surface', 3.0), ('accent', 'bg', 3.0), ('accent', 'sidebar', 3.0),
    ('success', 'surface', 3.0), ('warning', 'surface', 3.0),
    ('danger', 'surface', 3.0), ('purple', 'surface', 3.0),
)

# "Further from the window" is what a hover means, and which way that is depends
# on the mode: a dark card lifts toward the light text, a light card drops
# toward the dark text. The named colours are only the direction of travel - the
# hue always comes from the source role, so an accent hover still looks like its
# accent and a surface hover still looks like its surface.
CUSTOM_LIFT_TARGET = {'dark': '#ffffff', 'light': '#000000'}


def _lift(color: str, amount: float, mode: str) -> str:
    """Move *color* one step away from the window, in the sense *mode* implies."""
    return _mix(color, CUSTOM_LIFT_TARGET.get(mode, '#ffffff'), amount)

_HEX_RE = re.compile(r'^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$')


def _normalize_hex(value) -> Optional[str]:
    """Return *value* as a lowercase ``#rrggbb``, or None if it is not a colour."""
    text = str(value or '').strip()
    if not _HEX_RE.match(text):
        return None
    if len(text) == 4:  # #abc -> #aabbcc
        text = '#' + ''.join(ch * 2 for ch in text[1:])
    return text.lower()


def custom_palette(overrides: Optional[dict] = None,
                   mode: str = 'dark') -> dict:
    """Build a complete palette dict from a partial set of role overrides.

    Missing roles fall back to TuneLab Dark (dark) or TuneLab Light's own
    background family (light), so a half-configured custom theme is always
    complete and renderable rather than missing keys the role walk would then
    leave on whatever value it had before.
    """
    # A light base takes Serika Light wholesale rather than only its
    # backgrounds: swapping the surfaces alone would leave the dark theme's
    # blue accent and green success sitting on them, which is exactly the
    # unreadable pairing the contrast report exists to warn about. Starting
    # from the whole palette means the default custom light theme passes.
    base = dict(COLOR_THEMES['TuneLab Dark']
                if mode != 'light' else COLOR_THEMES['Serika Light'])
    pal = dict(base)
    # Stamped before the derivations below read it. The base's own 'mode' agrees
    # today only because the base is chosen by the same flag; setting it here
    # means _lift follows the mode the caller actually asked for.
    pal['mode'] = 'light' if mode == 'light' else 'dark'
    for role, value in (overrides or {}).items():
        if role in CUSTOM_THEME_ROLES:
            norm = _normalize_hex(value)
            if norm:
                pal[role] = norm
    # Derive hovers from the (possibly just-edited) base roles, so a custom
    # palette can never be left with a hover that belongs to a different colour.
    # Lifted, not mixed toward bg: a card is usually *lighter* than the window in
    # dark mode, so mixing toward bg made every hover recede into the background
    # and the row looked like it was being erased rather than pressed.
    for base_role, hover_role in CUSTOM_THEME_HOVERS.items():
        pal[hover_role] = _lift(pal[base_role], 0.18, pal['mode'])
    # ... and the two structural steps nobody is asked to pick.
    for derived, (source, amount) in CUSTOM_DERIVED_ROLES.items():
        pal[derived] = _lift(pal[source], amount, pal['mode'])
    return pal


def contrast_failures(pal: dict) -> list:
    """(fg, bg, needed, got) for every pair in *pal* that misses its bar."""
    bad = []
    for fg, bkey, need in CUSTOM_CONTRAST_PAIRS:
        if fg not in pal or bkey not in pal:
            continue
        got = _contrast(pal[fg], pal[bkey])
        if got < need:
            bad.append((fg, bkey, need, got))
    return bad
