"""Procedural amber iris. Animation uses elapsed time, independent of frame rate."""
import math
import random
import time
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

STATES = ('idle', 'wake', 'listening', 'thinking', 'speaking', 'error')

class IrisWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = 'idle'
        self.openness = .68
        self.started = self.last_frame = time.monotonic()
        self.gaze = QPointF()
        self.idle_motion = 1.0
        self.idle_elapsed = 0.0
        self.glance_started = None
        self.glance_duration = 6.0
        self.glance_direction = QPointF()
        self.gaze_rng = random.Random(91)
        self.next_glance = self.gaze_rng.uniform(7, 12)
        rng = random.Random(37)
        self.fibres = [(rng.random()*math.tau, rng.uniform(.22,.44),
                        rng.uniform(.78,1), rng.random()) for _ in range(760)]
        self.setMinimumSize(240, 240)
        self.setAccessibleName('Amber iris — idle')
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.start(16)

    def set_state(self, state):
        if state not in STATES:
            raise ValueError('Unknown eye state')
        if state != self.state:
            self.idle_elapsed = 0.0
            self.glance_started = None
            self.next_glance = self.gaze_rng.uniform(7, 12)
        self.state = state
        self.setAccessibleName(f'Amber iris — {state}')

    def advance_gaze(self, dt):
        """Long rests and slow, bounded excursions; never accumulate rotation."""
        target = QPointF()
        idle = self.state == 'idle'
        if idle:
            self.idle_elapsed += dt
            if self.glance_started is None and self.idle_elapsed >= self.next_glance:
                self.glance_started = self.idle_elapsed
                self.glance_duration = self.gaze_rng.uniform(5, 7)
                angle = self.gaze_rng.uniform(0, math.tau)
                distance = self.gaze_rng.uniform(.012, .024)
                self.glance_direction = QPointF(math.cos(angle)*distance,
                                               math.sin(angle)*distance*.7)
            if self.glance_started is not None:
                phase = (self.idle_elapsed-self.glance_started)/self.glance_duration
                if phase >= 1:
                    self.glance_started = None
                    self.next_glance = self.idle_elapsed+self.gaze_rng.uniform(7, 13)
                else:
                    # Zero velocity at both ends and at the furthest glance.
                    target = self.glance_direction * math.sin(math.pi*phase)**2
        easing = 1-math.exp(-dt*3)
        self.gaze += (target-self.gaze)*easing
        self.idle_motion += (float(idle)-self.idle_motion)*easing

    def advance(self):
        now = time.monotonic()
        dt, self.last_frame = min(now-self.last_frame, .1), now
        t = now-self.started
        target = dict(idle=.68, wake=1.16, listening=.96, thinking=.49,
                      speaking=.83, error=.30)[self.state]
        target += .025*math.sin(t*1.4)
        if self.state == 'speaking':
            target += .065*math.sin(t*9)*math.sin(t*3.7)
        self.openness += (target-self.openness)*(1-math.exp(-dt*5))
        self.advance_gaze(dt)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#070809'))
        p.translate(self.width()/2, self.height()/2)
        scale = min(self.width(), self.height())/2.45
        p.scale(scale, scale)
        t = time.monotonic()-self.started
        # A faint halo leaves the eye suspended in an otherwise empty field.
        halo = QRadialGradient(0,0,1.12)
        halo.setColorAt(0, QColor(100,48,4,60))
        halo.setColorAt(.75, QColor(78,37,3,30))
        halo.setColorAt(1, QColor(7,8,9,0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(0,0),1.12,1.12)
        # Move only the iris and pupil; the soft aperture remains fixed.
        p.save()
        p.translate(self.gaze)
        iris = QRadialGradient(0,0,.86)
        for pos, color in [(0,'#100904'),(.23,'#301402'),(.40,'#ae6416'),
                           (.65,'#79400c'),(.86,'#382008'),(1,'#0b0b09')]:
            iris.setColorAt(pos,QColor(color))
        p.setBrush(iris)
        p.drawEllipse(QPointF(0,0),.86,.86)
        p.save()
        p.rotate(1.6*math.sin(t*.25))
        for a, inner, outer, variation in self.fibres:
            path = QPainterPath(QPointF(math.cos(a)*inner,math.sin(a)*inner))
            drift = .003*self.idle_motion*math.sin(t*.65+variation*math.tau)
            bend = a+.025*math.sin(a*17+variation*9)+drift
            path.quadTo(QPointF(math.cos(bend)*.59,math.sin(bend)*.59),
                        QPointF(math.cos(a)*outer*.85,math.sin(a)*outer*.85))
            p.setPen(QPen(QColor(165+int(variation*65),85+int(variation*40),22,int(35+variation*75)),.0018))
            p.drawPath(path)
        p.restore()
        pupil = .22 + .025*math.sin(t*1.2)
        p.setPen(QPen(QColor('#502a09'),.009))
        p.setBrush(QColor('#020303'))
        p.drawEllipse(QPointF(0,0),pupil,pupil)
        p.restore()
        # Curved overlapping leaves form a mechanical diaphragm around the iris.
        opening = .33 + self.openness*.48
        p.save()
        rim = QPainterPath()
        rim.addEllipse(QPointF(0,0), .98, .98)
        p.setClipPath(rim)
        for i in range(10):
            p.save()
            p.rotate(i*36 + self.openness*18)
            blade = QPainterPath(QPointF(opening,-.08))
            blade.cubicTo(opening+.06,-.32,.79,-.65,1.0,-.38)
            blade.lineTo(1.16,.22)
            blade.quadTo(.72,.19,opening,-.08)
            p.setPen(QPen(QColor('#302b21'),.003))
            p.setBrush(QColor('#111315') if i%2 else QColor('#151719'))
            p.drawPath(blade)
            p.restore()
        p.restore()
        if self.state == 'thinking':
            p.rotate(t*35)
            p.setPen(QPen(QColor(184,111,36,120),.008))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(-.94,-.94,1.88,1.88),0,70*16)
        if self.state == 'error':
            p.setPen(QPen(QColor(183,69,35,int(100+60*math.sin(t*3))),.012))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(0,0),.9,.9)
