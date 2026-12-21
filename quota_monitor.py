#!/usr/bin/env python3
"""Antigravity quota dashboard and tray monitor."""
import os
import json
import logging
from logging.handlers import RotatingFileHandler
import subprocess
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer, QProcess, QProcessEnvironment, QRectF, QPointF, QLockFile, QSize, QStandardPaths
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPalette
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMainWindow, QMenu, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget)

from quota_core import History, countdown, data_dir, parse_usage, restored, panel_summary
from panel_visual import MODES, HOURS, read_settings, read_refresh_seconds, read_provider_settings, atomic_json, panel_groups, graphical_active, source_label
from codex_quota import decode_buckets, PREFIX

UTC = timezone.utc
VERSION = "1.6"
PANEL_RETRY_MS = 15 * 1000
PANEL_START_TIMEOUT_MS = 10 * 1000
LOG = logging.getLogger("gnome-ai-quota")
TIMEOUT_MS = 30 * 1000
APP_NAME = 'GNOME AI Quota'


def label(text='', wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setWordWrap(wrap)
    return w


def bold(w, size=None):
    f = w.font(); f.setBold(True)
    if size: f.setPointSize(size)
    w.setFont(f)
    return w


def muted(w):
    p = w.palette()
    # Blend active foreground with background rather than using disabled text.
    fg=p.color(QPalette.ColorRole.WindowText); bg=p.color(QPalette.ColorRole.Window)
    mix=lambda a,b: round(.78*a+.22*b)
    p.setColor(QPalette.ColorRole.WindowText,QColor(mix(fg.red(),bg.red()),mix(fg.green(),bg.green()),mix(fg.blue(),bg.blue())))
    w.setPalette(p)
    return w


def percent(b):
    return '—' if b.fraction is None else f'{100*b.fraction:.1f}%'


def state_color(b):
    if b.disabled or b.fraction is None: return '#9298a3'
    if b.fraction <= .1: return '#e05d64'
    if b.fraction <= .3: return '#d89b42'
    return '#35a875'


def provider_logo(group):
    name = group.lower()
    brand = ('openai' if 'openai' in name or 'codex' in name else
             'gemini' if 'gemini' in name else
             'claude' if 'claude' in name else None)
    if brand:
        root = Path(__file__).parent
        icon = root / 'icons' / f'{brand}.svg'
        if not icon.is_file():
            icon = root / 'gnome-extension' / 'icons' / f'{brand}.svg'
        if icon.is_file():
            pixmap = QPixmap(str(icon))
            if not pixmap.isNull():
                return pixmap.scaled(24, 24, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
    return None


def icon_for(buckets, stale=False):
    pix = QPixmap(64,64); pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix); p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor('#253248')); p.drawRoundedRect(QRectF(1,1,62,62),12,12)
    weekly = [b for b in buckets if b.window == 'weekly']
    if not weekly:
        p.setPen(QColor('#f3f5f8')); p.setFont(QFont('Sans Serif',22,QFont.Weight.Bold)); p.drawText(QRectF(0,0,64,64),Qt.AlignmentFlag.AlignCenter,'?')
    else:
        # Two familiar groups fit into a 24px panel icon. Extra groups are visible in the dashboard.
        chosen = weekly[:2]
        h = 54 / len(chosen)
        p.setFont(QFont('Sans Serif',14,QFont.Weight.Bold))
        for i,b in enumerate(chosen):
            y = 5 + i*h
            short = 'G' if 'gemini' in b.group.lower() else 'C' if 'claude' in b.group.lower() else b.group[:1].upper()
            value = '–' if b.fraction is None or b.disabled else str(round(b.fraction*100))
            p.setPen(QColor('#b8c6d9')); p.drawText(QRectF(4,y,18,h-3),Qt.AlignmentFlag.AlignCenter,short)
            p.setPen(QColor(state_color(b) if not stale else '#a5acb8')); p.drawText(QRectF(22,y,39,h-3),Qt.AlignmentFlag.AlignCenter,value)
    if stale:
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor('#f0bb61')); p.drawEllipse(QRectF(51,1,12,12))
    p.end(); return QIcon(pix)


class HistoryChart(QWidget):
    def __init__(self):
        super().__init__(); self.setMinimumHeight(0); self.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Expanding); self.points=[]; self.days=7

    def sizeHint(self):
        return QSize(400,240)

    def update_data(self, points, days):
        self.points=points; self.days=days; self.update()

    def paintEvent(self,event):
        p=QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg=self.palette().color(QPalette.ColorRole.WindowText)
        grid=QColor(fg); grid.setAlpha(48)
        left,top,right,bottom=46,20,self.width()-38,self.height()-38
        w=max(1,right-left); h=max(1,bottom-top)
        end=time.time(); start=end-self.days*86400
        for y in (0,25,50,75,100):
            py=bottom-h*y/100; p.setPen(QPen(grid,1)); p.drawLine(QPointF(left,py),QPointF(right,py)); p.setPen(fg); p.drawText(QRectF(0,py-10,left-5,20),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,f'{y}%')
        for i in range(5):
            ts=start+(end-start)*i/4; x=left+w*i/4
            p.setPen(QPen(grid,1)); p.drawLine(QPointF(x,top),QPointF(x,bottom))
            p.setPen(fg); stamp=datetime.fromtimestamp(ts).strftime('%H:%M' if self.days==1 else '%d %b'); p.drawText(QRectF(max(0,x-30),bottom+5,60,22),Qt.AlignmentFlag.AlignCenter,stamp)
        previous=None; count=0
        for ts,fraction,disabled in self.points:
            if disabled or fraction is None or not start<=ts<=end:
                previous=None; continue
            point=QPointF(left+w*(ts-start)/(end-start),bottom-h*fraction)
            p.setPen(QPen(QColor('#3989df'),2)); p.setBrush(QColor('#3989df'))
            if previous and ts-previous[0] <= 900: p.drawLine(previous[1],point)
            p.drawEllipse(point,2.5,2.5); previous=(ts,point); count+=1
        if not count:
            p.setPen(fg); p.drawText(QRectF(left,top,w,h),Qt.AlignmentFlag.AlignCenter,'No enabled samples in this period')
        p.end()


class Monitor(QMainWindow):
    def __init__(self, history, start_hidden=False):
        super().__init__(); self.history=history; self.buckets=[]; self.ag_buckets=[]; self.codex_buckets=[]; self.codex_problem="Waiting for Codex"; self.codex_last_ok=None; self.last_ok=None; self.error=None; self.rows=[]; self.reset_attempts=set(); self.busy=False; self.quitting=False; self.icon_state=None; self.timed_out_flag=False
        self.folder=data_dir(); self.mode,self.hours=read_settings(self.folder); self.refresh_seconds=read_refresh_seconds(self.folder); self.providers=read_provider_settings(self.folder); self.codex_problem='Waiting for Codex' if self.providers['codex']['enabled'] else 'Disabled'; self.graphical=False; self.visual_cache=None; self.visual_groups=[]; self.last_publish=0
        self.setWindowTitle(f'{APP_NAME} v{VERSION}'); self.resize(760,680); self.setMinimumSize(520,540)
        root=QWidget(); self.setCentralWidget(root); layout=QVBoxLayout(root); layout.setContentsMargins(20,18,20,16); layout.setSpacing(12)
        head=QHBoxLayout(); head.addWidget(bold(label(APP_NAME),19)); head.addStretch(); self.refresh_button=QPushButton('Refresh now'); self.refresh_button.clicked.connect(self.refresh); head.addWidget(self.refresh_button); layout.addLayout(head)
        self.status=label('Waiting for official CLI…',True); layout.addWidget(self.status)
        self.panel_status=muted(label('Panel: starting…',True)); layout.addWidget(self.panel_status)
        self.codex_status=muted(label('Codex / ChatGPT: waiting…',True)); layout.addWidget(self.codex_status)
        panel_controls=QHBoxLayout(); panel_controls.addWidget(label('Panel display:')); self.mode_select=QComboBox()
        for name,mode in zip(('Dual meters','History strips','Hybrid (meters + numbers)','Text only'),MODES): self.mode_select.addItem(name,mode)
        self.mode_select.setCurrentIndex(MODES.index(self.mode)); panel_controls.addWidget(self.mode_select,1)
        self.hours_select=QComboBox()
        for hours in HOURS: self.hours_select.addItem(f'{hours}h history',hours)
        self.hours_select.setCurrentIndex(HOURS.index(self.hours)); self.hours_select.setEnabled(self.mode=='sparklines'); panel_controls.addWidget(self.hours_select)
        panel_controls.addWidget(label('Refresh every:'))
        self.refresh_select=QSpinBox(); self.refresh_select.setRange(15,3600); self.refresh_select.setSuffix(' s'); self.refresh_select.setValue(self.refresh_seconds); panel_controls.addWidget(self.refresh_select)
        layout.addLayout(panel_controls)
        self.mode_select.currentIndexChanged.connect(self.change_display); self.hours_select.currentIndexChanged.connect(self.change_display)
        self.refresh_select.valueChanged.connect(self.change_refresh)
        self.refresh_select.lineEdit().returnPressed.connect(self.finish_refresh_edit)
        provider_controls=QGridLayout()
        provider_controls.addWidget(label('Source'),0,0)
        provider_controls.addWidget(label('Enabled'),0,1)
        provider_controls.addWidget(label('Show in panel'),0,2)
        self.provider_checks={}
        for row,source in enumerate(('antigravity','codex'),1):
            provider_controls.addWidget(label(source_label(source)),row,0)
            enabled=QCheckBox(); enabled.setChecked(self.providers[source]['enabled'])
            visible=QCheckBox(); visible.setChecked(self.providers[source]['show_in_panel'])
            provider_controls.addWidget(enabled,row,1); provider_controls.addWidget(visible,row,2)
            self.provider_checks[source]=(enabled,visible)
            enabled.toggled.connect(lambda checked, name=source: self.change_provider(name, 'enabled', checked))
            visible.toggled.connect(lambda checked, name=source: self.change_provider(name, 'show_in_panel', checked))
        layout.addLayout(provider_controls)
        self.tabs=QTabWidget(); layout.addWidget(self.tabs,1)
        scroll=QScrollArea(); scroll.setWidgetResizable(True); self.cards=QWidget(); self.cards_layout=QVBoxLayout(self.cards); self.cards_layout.setContentsMargins(8,10,8,10); self.cards_layout.setSpacing(12); scroll.setWidget(self.cards); self.tabs.addTab(scroll,'Overview')
        hist=QWidget(); hl=QVBoxLayout(hist); controls=QHBoxLayout(); self.source_select=QComboBox(); self.series_select=QComboBox(); self.range_select=QComboBox(); self.range_select.addItems(['24 hours','7 days','30 days','90 days']); self.range_select.setCurrentIndex(1); controls.addWidget(self.source_select); controls.addWidget(self.series_select,1); controls.addWidget(self.range_select); hl.addLayout(controls); self.chart=HistoryChart(); hl.addWidget(self.chart,1); note=muted(label('Successful observations only. Disabled buckets and long sampling gaps are not connected. History stays on this computer (90 days).',True)); note.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Minimum); hl.addWidget(note); self.tabs.addTab(hist,'History')
        self.source_select.currentIndexChanged.connect(self.change_history_source); self.series_select.currentIndexChanged.connect(self.update_chart); self.range_select.currentIndexChanged.connect(self.update_chart); self.tabs.currentChanged.connect(self.update_chart)
        layout.addWidget(muted(label('Sources: Antigravity CLI and Codex app-server · Local time',True)))
        self.tray=QSystemTrayIcon(icon_for([]),self); self.tray.setToolTip(APP_NAME); self.menu=QMenu(); self.tray_summary=self.menu.addAction('Waiting for quota data…'); self.tray_summary.setEnabled(False); self.menu.addSeparator()
        open_action=self.menu.addAction('Open dashboard'); open_action.triggered.connect(self.show_dashboard); self.tray_refresh=self.menu.addAction('Refresh now'); self.tray_refresh.triggered.connect(self.refresh); self.menu.addSeparator(); quit_action=self.menu.addAction('Quit'); quit_action.triggered.connect(self.quit); self.tray.setContextMenu(self.menu); self.tray.activated.connect(self.tray_activated); self.tray.show()
        self.panel_ready=False; self.panel_last=None; self.panel_buffer=b''
        self.panel_problem='Starting native text indicator'
        self.panel=QProcess(self); self.panel.readyReadStandardOutput.connect(self.panel_output)
        self.panel.readyReadStandardError.connect(self.panel_stderr)
        self.panel.finished.connect(self.panel_ended)
        self.panel.errorOccurred.connect(self.panel_error)
        self.panel_retry=QTimer(self); self.panel_retry.setInterval(PANEL_RETRY_MS); self.panel_retry.timeout.connect(self.start_panel)
        self.panel_deadline=QTimer(self); self.panel_deadline.setSingleShot(True); self.panel_deadline.timeout.connect(self.panel_start_timeout)
        if not os.environ.get('AGQ_ICON_ONLY'):
            self.panel_retry.start(); QTimer.singleShot(0,self.start_panel)
        else: self.panel_problem='Icon-only mode requested by AGQ_ICON_ONLY'
        self.process=QProcess(self); self.process.finished.connect(self.finished); self.process.errorOccurred.connect(self.process_error)
        self.codex_process=QProcess(self); self.codex_process.finished.connect(self.codex_finished)
        self.codex_process.errorOccurred.connect(self.codex_error)
        self.codex_timeout=QTimer(self); self.codex_timeout.setSingleShot(True); self.codex_timeout.timeout.connect(self.codex_timed_out)
        self.timeout=QTimer(self); self.timeout.setSingleShot(True); self.timeout.timeout.connect(self.timed_out)
        self.poll=QTimer(self); self.poll.timeout.connect(self.refresh); self.poll.start(self.refresh_seconds * 1000)
        self.tick_timer=QTimer(self); self.tick_timer.timeout.connect(self.tick); self.tick_timer.start(1000)
        self.rebuild_cards(); self.populate_history(); self.update_chart()
        if not start_hidden or not self.has_tray(): self.show_dashboard()
        if not self.has_tray(): self.status.setText('System tray unavailable; dashboard will stay open. Waiting for CLI…')
        QTimer.singleShot(0,self.refresh)

    def has_tray(self):
        return self.graphical or self.panel_ready or QSystemTrayIcon.isSystemTrayAvailable()

    def start_panel(self):
        if self.quitting or self.graphical or self.panel_ready or self.panel.state()!=QProcess.ProcessState.NotRunning:
            return
        self.panel_buffer=b''; self.panel_last=None
        self.panel.start(sys.executable,[str(Path(__file__).with_name('panel_indicator.py'))])
        self.panel_deadline.start(PANEL_START_TIMEOUT_MS)

    def panel_stderr(self):
        detail=bytes(self.panel.readAllStandardError()).decode('utf-8','replace').strip()
        if detail: LOG.warning('Indicator helper: %s',detail[:2000])

    def panel_error(self,error):
        if self.quitting: return
        if error==QProcess.ProcessError.FailedToStart:
            self.panel_deadline.stop()
            self.panel_problem='Native indicator could not start; retrying'
            LOG.warning('%s: %s',self.panel_problem,self.panel.errorString())

    def panel_start_timeout(self):
        if not self.panel_ready and self.panel.state()!=QProcess.ProcessState.NotRunning:
            LOG.warning('Native indicator startup timed out')
            self.panel.kill()

    def panel_output(self):
        self.panel_buffer+=bytes(self.panel.readAllStandardOutput())
        while b'\n' in self.panel_buffer:
            raw,self.panel_buffer=self.panel_buffer.split(b'\n',1)
            action=raw.strip()
            if action==b'ready':
                if self.graphical: continue
                self.panel_deadline.stop(); self.panel_ready=True; self.tray.hide(); self.panel_last=None; LOG.info('Native text indicator ready'); self.tick()
            elif action==b'open': self.show_dashboard()
            elif action==b'refresh': self.refresh()
            elif action==b'quit': self.quit()

    def panel_ended(self,*_):
        self.panel_deadline.stop(); self.panel_ready=False
        if not self.quitting and not self.graphical:
            self.panel_problem='Native text indicator unavailable; retrying every 15s'
            LOG.warning('Native indicator exited: %s',_)
            self.tray.show()
            if not self.has_tray(): self.show_dashboard()

    def notify(self,title,message):
        if (self.graphical or self.panel_ready) and shutil.which('notify-send'):
            try:
                subprocess.Popen(['notify-send','-a',APP_NAME,title,message],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                return
            except OSError: pass
        self.tray.showMessage(title,message,QSystemTrayIcon.MessageIcon.Information,7000)

    def show_dashboard(self):
        self.showNormal(); self.raise_(); self.activateWindow()

    def tray_activated(self,reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger,QSystemTrayIcon.ActivationReason.DoubleClick): self.show_dashboard()

    def closeEvent(self,event):
        if self.quitting or not self.has_tray():
            event.accept(); self.quit()
        else:
            event.ignore(); self.hide()

    def quit(self):
        if self.quitting: return
        self.quitting=True;
        try: (self.folder/'panel-state.json').unlink(missing_ok=True)
        except OSError: pass
        self.poll.stop(); self.tick_timer.stop(); self.timeout.stop(); self.codex_timeout.stop(); self.panel_retry.stop(); self.panel_deadline.stop(); self.tray.hide()
        if self.panel.state()!=QProcess.ProcessState.NotRunning:
            self.panel.closeWriteChannel()
            if not self.panel.waitForFinished(500):
                self.panel.kill(); self.panel.waitForFinished(500)
        if self.process.state()!=QProcess.ProcessState.NotRunning:
            self.process.kill(); self.process.waitForFinished(1000)
        if self.codex_process.state()!=QProcess.ProcessState.NotRunning:
            self.codex_process.kill(); self.codex_process.waitForFinished(1000)
        self.history.close(); QApplication.instance().quit()

    def set_busy(self,value):
        self.busy=value; self.refresh_button.setEnabled(not value); self.tray_refresh.setEnabled(not value)

    def refresh_codex(self):
        if self.quitting or not self.providers['codex']['enabled'] or self.codex_process.state()!=QProcess.ProcessState.NotRunning: return
        self.codex_process.setProgram(sys.executable)
        self.codex_process.setArguments([str(Path(__file__).with_name('codex_quota.py'))])
        self.codex_timeout.start(30_000); self.codex_process.start()
        self.codex_process.closeWriteChannel()

    def codex_timed_out(self):
        self.codex_problem='Codex request timed out'
        self.codex_process.kill()

    def codex_error(self,error):
        if not self.quitting and error==QProcess.ProcessError.FailedToStart:
            self.codex_timeout.stop(); self.codex_unavailable('Could not start Codex helper')

    def codex_unavailable(self,message):
        self.codex_problem=message; self.codex_last_ok=None; self.codex_buckets=[]
        self.buckets=self.ag_buckets[:]
        self.rebuild_cards(); self.tick()

    def codex_finished(self,code,status):
        self.codex_timeout.stop()
        if self.quitting or not self.providers['codex']['enabled']: return
        try:
            data=json.loads(bytes(self.codex_process.readAllStandardOutput()))
            if not data.get('ok'):
                self.codex_unavailable(data.get('error') or self.codex_problem); return
            if code or status!=QProcess.ExitStatus.NormalExit: raise ValueError()
            new=decode_buckets(data['buckets'])
            if not new: raise ValueError()
        except (ValueError,KeyError,TypeError):
            self.codex_unavailable('Codex response unavailable. Check codex login and CLI version.'); return
        old={b.key:b for b in self.codex_buckets}
        self.codex_buckets=new; self.buckets=self.ag_buckets+new
        self.codex_last_ok=datetime.now(UTC); self.codex_problem=None
        try:
            self.history.record(new,int(self.codex_last_ok.timestamp()))
            self.populate_history(); self.update_chart()
        except sqlite3.Error: LOG.exception('Could not save Codex history')
        for b in new:
            if b.key in old and restored(old[b.key],b,self.codex_last_ok):
                self.notify('Codex quota restored',f'{b.group} · {b.name}: {percent(b)}')
        self.rebuild_cards(); self.tick()

    def refresh(self):
        if self.quitting: return
        self.refresh_codex()
        if not self.providers['antigravity']['enabled'] or self.busy: return
        cli=os.environ.get('AGY_BIN') or shutil.which('agy')
        if not cli:
            for candidate in (Path.home()/'.local/bin/agy',Path.home()/'.local/share/agy/bin/agy'):
                if candidate.is_file() and os.access(candidate,os.X_OK): cli=str(candidate); break
        if not cli:
            self.failed('agy not found. Install the official CLI or set AGY_BIN.'); return
        env=QProcessEnvironment.systemEnvironment(); env.insert('PATH',str(Path.home()/'.local/bin')+':'+env.value('PATH')); env.insert('NO_COLOR','1')
        self.process.setProcessEnvironment(env); self.process.setWorkingDirectory(str(Path.home())); self.process.setProgram(cli); self.process.setArguments(['usage','--json'])
        self.timed_out_flag=False; self.set_busy(True); self.status.setText('Refreshing from official CLI…'); self.timeout.start(TIMEOUT_MS); self.process.start(); self.process.closeWriteChannel()

    def timed_out(self):
        self.timed_out_flag=True; self.process.kill()

    def process_error(self,error):
        if self.quitting: return
        if error==QProcess.ProcessError.FailedToStart:
            self.timeout.stop(); self.failed('Could not start agy. Check installation and permissions.')

    def finished(self,code,exit_status):
        self.timeout.stop()
        if self.quitting or not self.providers['antigravity']['enabled']: return
        raw=bytes(self.process.readAllStandardOutput()).decode('utf-8','replace'); self.process.readAllStandardError()
        if code or exit_status!=QProcess.ExitStatus.NormalExit:
            self.failed('CLI timed out after 30 seconds. Check agy usage --json in a terminal.' if self.timed_out_flag else f'CLI exited with code {code}. Run agy usage --json in a terminal.'); return
        try: new=parse_usage(raw)
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            self.failed(f'Invalid CLI usage response ({type(exc).__name__}). Check CLI version and login in a terminal.'); return
        old={b.key:b for b in self.ag_buckets}; self.ag_buckets=new; self.buckets=new+self.codex_buckets; self.last_ok=datetime.now(UTC); self.error=None; self.set_busy(False)
        try:
            self.history.record(new,int(self.last_ok.timestamp())); self.populate_history(); self.update_chart()
        except Exception:
            self.error='Quota loaded, but local history could not be saved.'
        for b in new:
            if b.key in old and restored(old[b.key],b,self.last_ok):
                self.notify('Antigravity quota restored',f'{b.group} · {b.name}: {percent(b)}')
        # Retain only reset keys still returned by server, bounding memory.
        self.reset_attempts.intersection_update({(b.key,b.reset) for b in new if b.reset})
        self.rebuild_cards(); self.tick()

    def failed(self,message):
        self.error=message; self.set_busy(False); self.tick()

    def rebuild_cards(self):
        while self.cards_layout.count():
            item=self.cards_layout.takeAt(0); widget=item.widget()
            if widget: widget.deleteLater()
        self.rows=[]
        groups={}
        for b in self.buckets: groups.setdefault((b.source,b.group),[]).append(b)
        if not groups: self.cards_layout.addWidget(label('All sources are disabled.' if not any(p['enabled'] for p in self.providers.values()) else 'No data yet. Check source sign-in and click Refresh now.',True))
        last_source=None
        for (source,name),bs in groups.items():
            if source!=last_source:
                self.cards_layout.addWidget(bold(label(source_label(source)),16))
                last_source=source
            frame=QFrame(); frame.setFrameShape(QFrame.Shape.StyledPanel); v=QVBoxLayout(frame); v.setContentsMargins(14,14,14,14); v.setSpacing(8)
            heading=QHBoxLayout(); logo=provider_logo(name)
            if logo:
                mark=QLabel(); mark.setPixmap(logo); heading.addWidget(mark)
            heading.addWidget(bold(label(name),15)); heading.addStretch(); v.addLayout(heading)
            if bs[0].group_description: v.addWidget(muted(label(bs[0].group_description,True)))
            for b in sorted(bs,key=lambda x: 0 if x.window=='weekly' else 1 if x.window=='5h' else 2):
                row=QHBoxLayout(); row.addWidget(bold(label(b.name))); row.addStretch(); value=percent(b); row.addWidget(bold(label(('Disabled · ' if b.disabled else '')+value))); v.addLayout(row)
                bar=QProgressBar(); bar.setRange(0,1000); bar.setValue(round((b.fraction or 0)*1000)); bar.setTextVisible(False); bar.setFixedHeight(9); bar.setStyleSheet('QProgressBar { border: 0; border-radius: 4px; background: rgba(140,145,155,55); } QProgressBar::chunk { border-radius: 4px; background: '+state_color(b)+'; }'); v.addWidget(bar)
                reset=muted(label('',True)); v.addWidget(reset); self.rows.append((b,reset))
                if b.description: v.addWidget(muted(label(b.description,True)))
                v.addSpacing(5)
            self.cards_layout.addWidget(frame)
        self.cards_layout.addStretch(1)

    def preferences(self):
        return {'mode':self.mode,'hours':self.hours,'refresh_seconds':self.refresh_seconds,
                'providers':self.providers}

    def panel_buckets(self):
        return [b for b in self.buckets if self.providers.get(b.source, {}).get('show_in_panel', True)]

    def change_provider(self, source, setting, checked):
        self.providers[source][setting]=checked
        try: atomic_json(self.folder/'panel-settings.json',self.preferences())
        except OSError: LOG.exception('Could not save provider preferences')
        if setting=='enabled':
            if not checked:
                if source=='antigravity':
                    self.ag_buckets=[]; self.error=None; self.last_ok=None
                    if self.process.state()!=QProcess.ProcessState.NotRunning: self.process.kill()
                    self.timeout.stop(); self.set_busy(False)
                    self.status.setText('Antigravity disabled')
                else:
                    self.codex_buckets=[]; self.codex_problem='Disabled'; self.codex_last_ok=None
                    if self.codex_process.state()!=QProcess.ProcessState.NotRunning: self.codex_process.kill()
                    self.codex_timeout.stop()
                self.buckets=self.ag_buckets+self.codex_buckets
                self.rebuild_cards(); self.tick()
            else:
                if source=='codex': self.codex_problem='Waiting for Codex'
                self.refresh()
        else:
            self.visual_cache=None; self.last_publish=0; self.tick()

    def change_display(self,*_):
        self.mode=self.mode_select.currentData(); self.hours=self.hours_select.currentData()
        self.hours_select.setEnabled(self.mode=='sparklines')
        try: atomic_json(self.folder/'panel-settings.json',self.preferences())
        except OSError: LOG.exception('Could not save panel preferences')
        self.last_publish=0; self.visual_cache=None; self.tick()

    def change_refresh(self, value):
        self.refresh_seconds=value
        self.poll.setInterval(value * 1000)
        try: atomic_json(self.folder/'panel-settings.json',self.preferences())
        except OSError: LOG.exception('Could not save refresh preference')

    def finish_refresh_edit(self):
        self.refresh_select.lineEdit().deselect()
        self.refresh_button.setFocus()

    def update_visual_panel(self, now, stale):
        ts=now.timestamp()
        # Publish independently of panel availability; GNOME can attach at any time.
        visible=self.panel_buckets()
        cache=(tuple(visible),self.mode,self.hours,self.last_ok,stale)
        if cache!=self.visual_cache or ts-self.last_publish>=5:
            try:
                if cache!=self.visual_cache:
                    self.visual_groups=panel_groups(visible,self.history,ts,self.hours)
                    self.visual_cache=cache
                atomic_json(self.folder/'panel-state.json',{'mode':'text' if os.environ.get('AGQ_ICON_ONLY') else self.mode,'hours':self.hours,'groups':self.visual_groups,'stale':stale,'published':ts})
                self.last_publish=ts
            except (OSError,ValueError,sqlite3.Error): LOG.exception('Could not publish panel state')
        active=self.mode!='text' and bool(visible) and graphical_active(self.folder,ts) and not os.environ.get('AGQ_ICON_ONLY')
        if active!=self.graphical:
            self.graphical=active
            if active:
                self.tray.hide(); self.panel_ready=False; self.panel_deadline.stop()
                if self.panel.state()!=QProcess.ProcessState.NotRunning: self.panel.terminate()
                LOG.info('GNOME graphical panel active')
            else:
                LOG.info('Graphical panel unavailable or text mode selected; restoring tray')
                self.tray.show();
                if not os.environ.get('AGQ_ICON_ONLY'): self.start_panel()

    def tick(self):
        now=datetime.now(UTC)
        for b,w in self.rows:
            if b.disabled: message='Inactive · raw percentage is not usable quota'
            elif b.reset: message=f'{countdown(b.reset,now)}  ·  {b.reset.astimezone().strftime("%a %d %b, %H:%M:%S %Z")}'
            else: message='Reset time unavailable'
            w.setText(message)
        age=(now-self.last_ok).total_seconds() if self.last_ok else None
        stale=(bool(self.error) or age is None or age>self.refresh_seconds+60) if self.ag_buckets else not bool(self.codex_buckets)
        self.update_visual_panel(now,stale)
        if self.codex_problem:
            self.codex_status.setText('Codex / ChatGPT: '+self.codex_problem)
        elif self.codex_last_ok:
            self.codex_status.setText('Codex / ChatGPT: last read '+self.codex_last_ok.astimezone().strftime('%H:%M:%S'))
        self.panel_status.setText('Panel: GNOME graphics active' if self.graphical else 'Panel: native text indicator active'+(' (graphics unavailable)' if self.mode!='text' else '') if self.panel_ready else 'Panel: '+self.panel_problem)
        if not self.busy:
            if not self.providers['antigravity']['enabled']: status='Antigravity disabled'
            elif age is None: status=self.error or 'Waiting for official CLI…'
            else:
                status=f'Last successful refresh: {self.last_ok.astimezone().strftime("%H:%M:%S")} · {int(max(0,age))//60}m ago'
                if stale: status+=' · stale / warning'
                if self.error: status+=' · '+self.error
            self.status.setText(status)
        visible=self.panel_buckets()
        icon_state=(tuple(visible),stale)
        if self.icon_state!=icon_state:
            self.icon_state=icon_state; icon=icon_for(visible,stale); self.tray.setIcon(icon)
        lines=[f'{b.group}: {b.window or b.name} {"disabled" if b.disabled else percent(b)}'+(f' · {countdown(b.reset,now)}' if b.reset else '') for b in visible]
        self.tray.setToolTip(('Stale / unavailable\n' if stale else '')+'\n'.join(lines) if lines else APP_NAME+' · no quota data')
        self.tray_summary.setText(panel_summary(visible,stale))
        if self.panel_ready:
            panel_lines=[]
            if stale: panel_lines.append('Warning: quota data stale or unavailable')
            panel_lines.append('Weekly / 5-hour remaining')
            for b in visible:
                window={'weekly':'Weekly','5h':'5-hour'}.get(b.window,b.name)
                value='Disabled' if b.disabled else percent(b)
                reset=' · resets '+b.reset.astimezone().strftime('%a %H:%M') if b.reset and not b.disabled else ''
                panel_lines.append(f'{b.group} · {window}: {value}{reset}')
            data=json.dumps({'label':panel_summary(visible,stale),'lines':panel_lines},ensure_ascii=False)
            if data!=self.panel_last:
                self.panel_last=data; self.panel.write((data+'\n').encode('utf-8'))
        if not self.busy:
            due=[(b.key,b.reset) for b in self.buckets if not b.disabled and b.reset and b.reset<=now and (b.key,b.reset) not in self.reset_attempts]
            if due: self.reset_attempts.update(due); self.refresh()

    def populate_history(self):
        current_source=self.source_select.currentData(); current_key=self.series_select.currentData()
        keys=self.history.keys()
        sources=list(dict.fromkeys(k[0] for k in keys))
        self.source_select.blockSignals(True); self.source_select.clear()
        for source in sources: self.source_select.addItem(source_label(source),source)
        if current_source in sources: self.source_select.setCurrentIndex(sources.index(current_source))
        elif current_key and current_key[0] in sources: self.source_select.setCurrentIndex(sources.index(current_key[0]))
        else: self.source_select.setCurrentIndex(0 if sources else -1)
        self.source_select.blockSignals(False)
        self.populate_history_series(keys,current_key)

    def populate_history_series(self, keys=None, current=None):
        if keys is None: keys=self.history.keys()
        if current is None: current=self.series_select.currentData()
        source=self.source_select.currentData()
        filtered=[k for k in keys if k[0]==source] if source else []
        names={b.key:b.name for b in self.buckets}
        self.series_select.blockSignals(True); self.series_select.clear()
        for key in filtered: self.series_select.addItem(f'{key[1]} · {names.get(key,key[2])}',key)
        preferred=next((i for i,k in enumerate(filtered) if 'gemini' in k[1].lower() and 'weekly' in k[2]),next((i for i,k in enumerate(filtered) if 'weekly' in k[2]),0))
        idx=filtered.index(current) if current in filtered else preferred
        self.series_select.setCurrentIndex(idx if filtered else -1)
        self.series_select.blockSignals(False)

    def change_history_source(self,*_):
        self.populate_history_series(); self.update_chart()

    def update_chart(self,*_):
        key=self.series_select.currentData(); days=[1,7,30,90][max(0,self.range_select.currentIndex())]; points=self.history.series(key,int(time.time())-days*86400) if key else []; self.chart.update_data(points,days)


def main():
    if '--version' in sys.argv:
        print(f'{APP_NAME} {VERSION}'); return 0
    app=QApplication(sys.argv); app.setApplicationName(APP_NAME); app.setApplicationVersion(VERSION); app.setDesktopFileName('gnome-ai-quota'); app.setWindowIcon(QIcon(str(Path(__file__).with_name('icon.svg')))); app.setQuitOnLastWindowClosed(False)
    folder=data_dir(); folder.mkdir(parents=True,exist_ok=True)
    runtime=QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation) or str(folder)
    name=str(Path(runtime)/f'gnome-ai-quota-{os.getuid()}.sock')
    lock=QLockFile(str(Path(runtime)/f'gnome-ai-quota-{os.getuid()}.lock')); lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        sock=QLocalSocket(); sock.connectToServer(name)
        if sock.waitForConnected(1500): sock.write(b'quit' if '--quit' in sys.argv else b'refresh' if '--refresh' in sys.argv else b'show'); sock.flush(); sock.waitForBytesWritten(500); sock.disconnectFromServer(); return 0
        print('Quota monitor is already running (or is starting).',file=sys.stderr); return 0
    if '--quit' in sys.argv or '--refresh' in sys.argv:
        lock.unlock(); return 0
    handler=RotatingFileHandler(folder/'monitor.log',maxBytes=256*1024,backupCount=1,encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s')); LOG.addHandler(handler); LOG.setLevel(logging.INFO)
    LOG.info('Starting version %s; refresh every %ss',VERSION,read_refresh_seconds(data_dir()))
    QLocalServer.removeServer(name); server=QLocalServer(); server.listen(name)
    history=History(folder/'history.sqlite3'); monitor=Monitor(history,'--tray' in sys.argv)
    def show_existing():
        while server.hasPendingConnections():
            s=server.nextPendingConnection()
            def handle(sock=s):
                command=bytes(sock.readAll()).strip()
                if not command: return
                if command==b'quit': monitor.quit()
                elif command==b'refresh': monitor.refresh()
                else: monitor.show_dashboard()
                sock.disconnectFromServer()
            s.disconnected.connect(s.deleteLater)
            s.readyRead.connect(handle)
            if s.bytesAvailable(): handle()
    server.newConnection.connect(show_existing)
    try: return app.exec()
    finally: server.close(); QLocalServer.removeServer(name); lock.unlock()


if __name__=='__main__': sys.exit(main())
