from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap


def paint_badge(painter, bounds, connected=False):
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.save()
    painter.translate(bounds.x(), bounds.y())
    painter.scale(bounds.width() / 56, bounds.height() / 56)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(24, 39, 52, 35))
    painter.drawEllipse(QRectF(3, 5, 50, 50))
    painter.setBrush(QColor("#17323e"))
    painter.drawEllipse(QRectF(3, 2, 50, 50))
    painter.setPen(QPen(QColor("#78e6b8"), 1.5))
    painter.drawEllipse(QRectF(5.5, 4.5, 45, 45))

    # Two overlapping screens, with the front screen filled to clear the overlap.
    painter.setPen(QPen(QColor("#d5f9e8"), 1.8))
    painter.setBrush(QColor("#17323e"))
    painter.drawRoundedRect(QRectF(21, 16, 16, 12), 2, 2)
    painter.drawRoundedRect(QRectF(15, 23, 17, 12), 2, 2)
    painter.drawLine(21, 38, 26, 38)
    if connected:
        painter.setPen(QPen(QColor("#17323e"), 1.5))
        painter.setBrush(QColor("#78e6b8"))
        painter.drawEllipse(QRectF(39, 38, 9, 9))
    painter.restore()


def badge_image(size=128):
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    paint_badge(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


def badge_icon():
    return QIcon(QPixmap.fromImage(badge_image()))
