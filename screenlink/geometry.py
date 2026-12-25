from dataclasses import dataclass


OPPOSITE = {"left": "right", "right": "left", "up": "down", "down": "up"}
WINDOWS_EDGE_TOLERANCE = 3


@dataclass(frozen=True)
class Screen:
    width: int
    height: int

    @property
    def center(self):
        return self.width // 2, self.height // 2

    def contains(self, x, y):
        return 0 <= x < self.width and 0 <= y < self.height

    def clamp(self, x, y):
        return min(max(0, x), self.width - 1), min(max(0, y), self.height - 1)

    def crosses(self, edge, x, y, dx, dy):
        return {
            "left": dx < 0 and x <= 0,
            "right": dx > 0 and x >= self.width - 1,
            "up": dy < 0 and y <= 0,
            "down": dy > 0 and y >= self.height - 1,
        }[edge]

    def absolute_exit(self, edge, previous, current):
        if not self.contains(*previous):
            return None
        horizontal = edge in ("left", "right")
        axis, along = (0, 1) if horizontal else (1, 0)
        size, span = (self.width, self.height) if horizontal else (self.height, self.width)
        toward_end = edge in ("right", "down")
        boundary = size - 1 if toward_end else 0
        direction = 1 if toward_end else -1
        delta = current[axis] - previous[axis]
        if delta * direction <= 0 or (current[axis] - boundary) * direction < -WINDOWS_EDGE_TOLERANCE:
            return None
        if self.contains(*current):
            return current

        # A pointer can jump directly onto a second local display. Use the
        # intersection with the configured edge to preserve the entry position.
        t = (boundary - previous[axis]) / delta
        crossing = previous[along] + (current[along] - previous[along]) * t
        if not 0 <= t <= 1 or not 0 <= crossing <= span - 1:
            return None
        return (boundary, round(crossing)) if horizontal else (round(crossing), boundary)

    def fraction(self, edge, x, y):
        x, y = self.clamp(x, y)
        if edge in ("left", "right"):
            return y / max(1, self.height - 1)
        return x / max(1, self.width - 1)

    def entry(self, edge, fraction):
        x = round((self.width - 1) * fraction)
        y = round((self.height - 1) * fraction)
        inset_x = min(8, self.width // 2)
        inset_y = min(8, self.height // 2)
        return {
            "left": (inset_x, y),
            "right": (self.width - 1 - inset_x, y),
            "up": (x, inset_y),
            "down": (x, self.height - 1 - inset_y),
        }[edge]
