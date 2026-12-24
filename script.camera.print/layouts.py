# Name, columns, rows. Slots follow the sheet from left to right, then down.
LAYOUTS = {
    'Full photo': (1, 1),
    'Bookmarks': (2, 1),
    'Funreels': (2, 3),
    'Split': (1, 2),
    'Four photos': (2, 2),
    'Eight minis': (2, 4),
}


def positions(name):
    columns, rows = LAYOUTS[name]
    sides = ('Left', 'Right') if columns == 2 else ('',)
    levels = {1: ('',), 2: ('Top', 'Bottom'), 3: ('Top', 'Middle', 'Bottom'),
              4: ('Row 1', 'Row 2', 'Row 3', 'Row 4')}[rows]
    return [' '.join(filter(None, (level, side))) for level in levels for side in sides]
