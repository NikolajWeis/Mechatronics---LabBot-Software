import sys
import os
import json

# Fortæl Python den nøjagtige sti til mappen, hvor gantry_controller.py ligger
sys.path.append(r"c:\Users\Frederik Bank\OneDrive - Aarhus universitet\Christian Damms filer - Mechatronics grp1\Pull request\LabBot\src\Python code")

from typing import Callable, Optional
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                             QHBoxLayout, QPushButton, QLabel, QLineEdit,
                             QTabWidget, QGridLayout, QFormLayout, QGroupBox,
                             QDoubleSpinBox, QSpinBox, QComboBox, QDialog, QDialogButtonBox,
                             QMessageBox, QListWidget, QScrollArea)
from PyQt6.QtCore import Qt, QTimer, QRunnable, QThreadPool, pyqtSignal as Signal, QObject, pyqtSlot as Slot, QThread
from PyQt6.QtGui import QFont, QPixmap, QImage, QDoubleValidator
import cv2
import numpy as np
import serial.tools.list_ports
from gantry_controller import GantryController, Position

import tube_handler
from tube_handler import TubeHandler, PipetteHandler, PipetteRackConfig
from tip_manager import TipManager, TipRackConfig, EjectorConfig, BufferFluidHandler, BufferFluidConfig
from centrifuge_loader import CentrifugeLoader, CentrifugeConfig
from vision_station import VisionStation, VisionStationConfig
import tube_opener_station as _tube_opener_mod
from tube_opener_station import TubeOpenerStation
from phase_detector import (init_camera, release_camera, get_frame as _camera_get_frame,
                            TUBE_BOTTOM as _OV_TUBE_BOTTOM, TUBE_TOP as _OV_TUBE_TOP,
                            TUBE_LENGTH_MM as _OV_TUBE_LENGTH_MM,
                            EPPENDORF_LENGTH_MM as _OV_EPPENDORF_LENGTH_MM,
                            MIN_GRADIENT_THRESHOLD as _OV_MIN_GRADIENT_THRESHOLD)
from recipe import RecipeRunner

_SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")

# ── Camera overlay helpers ──

def _overlay_find_phase_line(frame):
    N  = 300
    xs = np.linspace(_OV_TUBE_BOTTOM[0], _OV_TUBE_TOP[0], N).astype(int)
    ys = np.linspace(_OV_TUBE_BOTTOM[1], _OV_TUBE_TOP[1], N).astype(int)
    h, w = frame.shape[:2]
    xs = np.clip(xs, 0, w - 1)
    ys = np.clip(ys, 0, h - 1)
    lab       = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    lightness = lab[ys, xs, 0].astype(float)
    kernel    = np.ones(25) / 25
    smoothed  = np.convolve(lightness, kernel, mode="same")
    gradient  = np.abs(np.gradient(smoothed))
    margin = int(N * 0.10)
    gradient[:margin]  = 0
    gradient[-margin:] = 0
    peak_strength = float(np.max(gradient))
    if peak_strength < _OV_MIN_GRADIENT_THRESHOLD:
        return None, None, None, peak_strength
    idx = int(np.argmax(gradient))
    return xs[idx], ys[idx], idx / N, peak_strength

def _overlay_draw(frame, line_x, line_y, fraction, strength):
    overlay = frame.copy()
    cv2.line(overlay, _OV_TUBE_BOTTOM, _OV_TUBE_TOP, (0, 220, 80), 2)
    if line_x is None:
        cv2.rectangle(overlay, (0, 0), (overlay.shape[1], 50), (0, 0, 0), -1)
        cv2.putText(overlay, "FAULTY SAMPLE — no clear phase boundary",
                    (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 60, 255), 2)
    else:
        pos_mm = round(_OV_EPPENDORF_LENGTH_MM - fraction * _OV_TUBE_LENGTH_MM, 1)
        dx = _OV_TUBE_TOP[0] - _OV_TUBE_BOTTOM[0]
        dy = _OV_TUBE_TOP[1] - _OV_TUBE_BOTTOM[1]
        L  = np.sqrt(dx**2 + dy**2)
        px, py = int(-dy / L * 22), int(dx / L * 22)
        cv2.line(overlay, (line_x - px, line_y - py), (line_x + px, line_y + py), (0, 60, 255), 3)
        cv2.circle(overlay, (line_x, line_y), 5, (255, 255, 255), -1)
        cv2.circle(overlay, (line_x, line_y), 5, (0, 60, 255), 2)
        cv2.rectangle(overlay, (0, 0), (overlay.shape[1], 50), (0, 0, 0), -1)
        cv2.putText(overlay,
                    f"Phase line: {pos_mm} mm from top  |  strength: {strength:.1f}",
                    (12, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (0, 230, 100), 2)
    bar_max, bar_h, bar_w, margin = 20.0, 12, 120, 8
    x0 = overlay.shape[1] - bar_w - margin
    y0 = 60
    filled = int(min(strength, bar_max) / bar_max * bar_w)
    colour = (0, 200, 80) if strength >= _OV_MIN_GRADIENT_THRESHOLD else (0, 60, 255)
    cv2.rectangle(overlay, (x0, y0), (x0 + bar_w, y0 + bar_h), (40, 40, 40), -1)
    cv2.rectangle(overlay, (x0, y0), (x0 + filled, y0 + bar_h), colour, -1)
    cv2.putText(overlay, "signal", (x0, y0 + bar_h + 14),
                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (160, 160, 160), 1)
    return cv2.addWeighted(overlay, 0.92, frame, 0.08, 0)

def _frame_to_pixmap(bgr_frame, target_size) -> QPixmap:
    rgb = cv2.cvtColor(bgr_frame, cv2.COLOR_BGR2RGB)
    h, w, ch = rgb.shape
    img = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888)
    return QPixmap.fromImage(img).scaled(target_size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

# ─────────────────────────────────────────────────────── threading helpers
class WorkerSignals(QObject):
    finished = Signal()
    error = Signal(str)
    result = Signal(object)

class Worker(QRunnable):
    """Kører en blokerende funktion i baggrunden, så GUI'en ikke fryser."""
    def __init__(self, fn: Callable, *args, **kwargs):
        super().__init__()
        self.setAutoDelete(False)
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            self.signals.result.emit(self.fn(*self.args, **self.kwargs))
        except Exception as e:
            self.signals.error.emit(str(e))
        finally:
            self.signals.finished.emit()

# ─────────────────────────────────────────────────────── port select dialog
class PortDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Vælg Serial Port")
        self.setMinimumWidth(320)
        ports = [p.device for p in serial.tools.list_ports.comports()]
        self._combo = QComboBox()
        self._combo.addItems(ports or ["(ingen porte fundet)"])
        self._combo.setEditable(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Serial port:"))
        lay.addWidget(self._combo)
        lay.addWidget(buttons)

    def selected_port(self) -> str:
        return self._combo.currentText()

class DNAMachineGUI(QMainWindow):
    # Tilføj Qt Signals til Event-drevet integration med QThread (Guide Sektion 2 & 4)
    sig_start_requested = Signal()
    sig_stop_requested = Signal()

    _RECIPE_FIELD_MAP = {
        "navn":                       "recept_navn",
        "antal_proever":              "recept_antal_proever",
        "buffer_vol_ul":              "recept_buffer_vol",
        "max_afpipettering_ul":       "recept_afpipettering_max",
        "pipette_hastighed":          "recept_pipette_hastighed",
        "centrifuge1_tid_sek":        "recept_centrifuge1_tid",
        "centrifuge1_rpm":            "recept_centrifuge1_rpm",
        "centrifuge2_tid_sek":        "recept_centrifuge2_tid",
        "centrifuge2_rpm":            "recept_centrifuge2_rpm",
        "vision_z_offset_mm":         "recept_vision_z_offset",
        "vision_threshold":           "recept_vision_threshold",
        "vision_rest_s":              "recept_vision_rest_s",
        "hastighed_xy_travel_mm_s":   "recept_speed_xy_travel",
        "hastighed_xy_approach_mm_s": "recept_speed_xy_approach",
        "hastighed_z_travel_mm_s":    "recept_speed_z_travel",
        "hastighed_z_approach_mm_s":  "recept_speed_z_approach",
        "hastighed_pip_mm_s":         "recept_speed_pip",
        "ul_per_mm":                  "recept_ul_per_mm",
    }

    def __init__(self):
        super().__init__()
        
        # =========================================================================
        # ⚙️ API TIL INTEGRATION MED HOVEDPROGRAMMET (main.py) ⚙️
        # Alle nødvendige variabler for at styre maskinen er samlet her (Inputs/Outputs).
        # =========================================================================
        
        # --- 1. INPUTS: Det som HOVEDPROGRAMMET fortæller GUI'en ---
        # (Brug de nye setter-metoder (f.eks. set_system_status) fra din main.py til at opdatere disse)
        self.sys_safety_ok: bool = False        # Viser "Sikkerhed OK" (Opdateres automatisk)
        
        self.cyklus_tray_idx: int = -1         # Fortæller GUI'en, hvilken prøvebakke I er nået til (0-2)
        self.cyklus_well_idx: int = -1         # Fortæller GUI'en, hvilket rør I er nået til (0-95)
        
        self.cyklus_status_text: str = "Klargøring påkrævet"   # Overskrift i statusteksten
        self.cyklus_step_text: str = "Klik på RESET for at klargøre"  # Detaljeret undertekst i GUI'en
        self.cyklus_status_color: str = "#FFA500"          # Farven på statusteksten ("green", "red", "#FFA500")
        
        self.gantry_com_port: Optional[str] = None         # Sæt manuel COM-port (None = maskinen finder den selv)

        # --- 2. OUTPUTS: Det som GUI'en fortæller HOVEDPROGRAMMET ---
        # (Brug de nye getter-metoder (f.eks. check_start_requested) i dit main-loop for at aflæse disse)
        self.is_running: bool = False          # Bliver True, når operatøren trykker "START CYKLUS"
        self.is_stop_requested: bool = False   # Bliver True, når operatøren trykker "STOP" (Nulstil den selv til False i main, når stoppet er kørt)
        self._paused: bool = False
        # =========================================================================

        self.runner_thread = None
        self.runner = None
        try:
            init_camera()
        except Exception as e:
            print(f"Advarsel: Kunne ikke starte kamera: {e}")

        # --- Gantry Controller State ---
        self._STEP_SIZES = [0.1, 0.5, 1.0, 5.0, 10.0, 50.0]
        self._AXIS_RANGES = {
            "x": (0.0, 610.0),
            "y": (0.0, 340.0),
            "z1": (0.0, 140.0),
            "z2": (0.0, 113.0),
            "pip": (0.0, 60.0),
        }
        self._gantry: Optional[GantryController] = None
        self._vision: Optional[VisionStation] = None
        self._pos = Position(x=0.0, y=0.0, z1=0.0, z2=0.0, pip=0.0)
        self._busy = False
        self._poll_active = False
        self._workers = set()
        self._pool = QThreadPool.globalInstance()
        self._abs_dirty = False
        self._abs_updating = False
        self._motion_btns = []

        self.setWindowTitle("DNA Ekstraktionsmaskine - Betjeningspanel")
        self.setGeometry(100, 50, 1100, 950) # Gjort højere (950) for at få plads til to rækker bakker
        
        self.central_widget = QWidget()
        self.setCentralWidget(self.central_widget)
        self.layout = QVBoxLayout(self.central_widget)
        
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("QTabBar::tab { height: 40px; width: 200px; font-size: 14px; font-weight: bold; }")
        self.layout.addWidget(self.tabs)
        
        # Opretter fanerne
        self.tab_operator = QWidget()
        self.tab_manuel = QWidget()
        self.tab_recept = QWidget()
        self.tab_positioner = QWidget()
        self.tab_quick = QWidget()

        self.tabs.addTab(self.tab_operator, "Automatisk Kørsel")
        self.tabs.addTab(self.tab_manuel, "Manuel Kørsel")
        self.tabs.addTab(self.tab_recept, "Recepter")
        self.tabs.addTab(self.tab_positioner, "Positioner")
        self.tabs.addTab(self.tab_quick, "Quick Kommandoer")

        self.trays = []
        self.pipette_trays = []
        self._quick_cmd_btns = []
        self._qc_handlers = None  # cached handlers for quick commands

        self.log_list = QListWidget()

        # Opsætning af faner
        self.setup_operator_tab()
        self.setup_manuel_tab()
        self.setup_recept_tab()
        self.setup_positioner_tab()
        self.setup_quick_commands_tab()
        
        self.set_admin_tabs_enabled(False)
        
        # Global Stylesheet
        self.setStyleSheet("""
            QWidget { background-color: #f0f0f0; }
            QPushButton { background-color: #005A9C; color: white; border-radius: 5px; padding: 10px; font-weight: bold; }
            QPushButton:hover { background-color: #004080; }
            QPushButton:disabled { background-color: #cccccc; color: #666666; }
            QLineEdit { padding: 5px; border: 1px solid #ccc; border-radius: 3px; }
            QLabel { font-size: 14px; }
            QGroupBox { font-weight: bold; border: 1px solid #aaa; margin-top: 10px; padding-top: 10px; }
            QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 3px; }
        """)

        # Polling af gantry-position og auto-connect
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll_status)
        self._poll_timer.start(500)

        self._live_timer = QTimer(self)
        self._live_timer.timeout.connect(self._update_live_feed)
        try:
            init_camera()
            self._live_timer.start(100)
        except Exception:
            pass

        self._safety_timer = QTimer(self)
        self._safety_timer.timeout.connect(self._check_safety_direct)
        self._safety_timer.start(200)

        self._try_connect(self.gantry_com_port)

        self.update_gui_status() # Opdaterer de visuelle labels med start-værdierne
        self._load_settings()

    # ---------------------------------------------------------
    # UC1: Start Cyklus (Operatør) - MED BAKKER OG PIPETTER
    # ---------------------------------------------------------
    def setup_operator_tab(self):
        layout = QVBoxLayout(self.tab_operator)
        
        title = QLabel("Automatisk Cyklus")
        title.setFont(QFont("Arial", 18, QFont.Weight.Bold))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        
        # Status og Login (Side om side i toppen)
        top_layout = QHBoxLayout()
        
        # 1. System Status (Venstre)
        status_group = QGroupBox("System Status")
        status_group.setFixedWidth(300)
        status_layout = QVBoxLayout()
        self.lbl_safety = QLabel('<font color="red">●</font> Sikkerhed afbrudt')
        status_layout.addWidget(self.lbl_safety)
        status_group.setLayout(status_layout)
        top_layout.addWidget(status_group)
        
        # 2. Driftsstatus (Midten)
        driftsstatus_group = QGroupBox("Driftsstatus")
        driftsstatus_group.setMinimumSize(600, 100) # Ændr tallene (bredde, højde) her for at styre boksens størrelse
        driftsstatus_group.setStyleSheet("""
            QGroupBox { background-color: white; border: 1px solid #aaa; margin-top: 10px; padding-top: 10px; }
        """)
        self.lbl_operation_status = QLabel("Status: Klar til drift")
        self.lbl_operation_status.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        self.lbl_operation_status.setStyleSheet("color: green; background-color: transparent;")
        self.lbl_operation_status.setWordWrap(True)

        self.lbl_current_step = QLabel("Nuværende trin: Venter på start...")
        self.lbl_current_step.setFont(QFont("Arial", 12))
        self.lbl_current_step.setStyleSheet("background-color: transparent;")
        self.lbl_current_step.setWordWrap(True)

        drift_content = QWidget()
        drift_content.setStyleSheet("background-color: transparent;")
        driftsstatus_layout = QVBoxLayout(drift_content)
        driftsstatus_layout.setContentsMargins(4, 4, 4, 4)
        driftsstatus_layout.addWidget(self.lbl_operation_status)
        driftsstatus_layout.addWidget(self.lbl_current_step)
        driftsstatus_layout.addStretch()

        drift_scroll = QScrollArea()
        drift_scroll.setWidgetResizable(True)
        drift_scroll.setWidget(drift_content)
        drift_scroll.setStyleSheet("QScrollArea { background-color: transparent; border: none; }")
        drift_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        drift_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        drift_outer = QVBoxLayout()
        drift_outer.setContentsMargins(0, 0, 0, 0)
        drift_outer.addWidget(drift_scroll)
        driftsstatus_group.setLayout(drift_outer)
        top_layout.addWidget(driftsstatus_group, alignment=Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        
        # 3. Administrator Login (Højre)
        login_group = QGroupBox("Administrator Login")
        login_group.setFixedWidth(300)
        login_layout = QVBoxLayout()
        self.login_form_widget = QWidget()
        form_layout = QFormLayout(self.login_form_widget)
        self.input_user = QLineEdit()
        self.input_pass = QLineEdit()
        self.input_pass.setEchoMode(QLineEdit.EchoMode.Password)
        form_layout.addRow("Brugernavn:", self.input_user)
        form_layout.addRow("Adgangskode:", self.input_pass)
        self.btn_login = QPushButton("Login")
        self.btn_login.clicked.connect(self.handle_login)
        self.btn_logout = QPushButton("Log ud")
        self.btn_logout.clicked.connect(self.handle_logout)
        self.btn_logout.hide()
        self.lbl_login_status = QLabel("")
        login_layout.addWidget(self.login_form_widget)
        login_layout.addWidget(self.btn_login)
        login_layout.addWidget(self.btn_logout)
        login_layout.addWidget(self.lbl_login_status)
        login_layout.addStretch() # Skubber indholdet op
        login_group.setLayout(login_layout)
        top_layout.addWidget(login_group)
        
        layout.addLayout(top_layout)
        
        # Knapper
        btn_layout = QHBoxLayout()
        self.btn_reset = QPushButton("RESET")
        self.btn_reset.setStyleSheet("background-color: #FFA500; font-size: 16px; font-weight: bold; height: 40px;")
        self.btn_reset.clicked.connect(self.reset_simulation)
        
        self.btn_start = QPushButton("START CYKLUS")
        self.btn_start.setStyleSheet("background-color: #28a745; font-size: 16px; font-weight: bold; height: 40px;")
        self.btn_start.clicked.connect(self.start_simulation)
        self.btn_start.setEnabled(False) # Skal være deaktiveret indtil RESET er trykket
        
        self.btn_stop = QPushButton("STOP")
        self.btn_stop.setStyleSheet("background-color: #dc3545; font-size: 16px; font-weight: bold; height: 40px; color: white;")
        self.btn_stop.clicked.connect(self.stop_simulation)
        self.btn_stop.setEnabled(False) # Deaktiveret indtil start

        self.btn_pause = QPushButton("PAUSE")
        self.btn_pause.setStyleSheet("background-color: #FFA500; font-size: 16px; font-weight: bold; height: 40px;")
        self.btn_pause.clicked.connect(self.toggle_pause)
        self.btn_pause.setEnabled(False) # Deaktiveret indtil start

        # Ved at give dem stretch=1 deler de alle 3 skærmens bredde ligeligt (1/3 hver)
        btn_layout.addWidget(self.btn_reset, 1)
        btn_layout.addWidget(self.btn_start, 1)
        btn_layout.addWidget(self.btn_pause, 1)
        btn_layout.addWidget(self.btn_stop, 1)
        layout.addLayout(btn_layout)
        
        # --- SEKTION 1: PRØVEBAKKER ---
        # Signaturforklaring (Legend) for Prøver
        legend_layout_samples = QHBoxLayout()
        legend_layout_samples.setAlignment(Qt.AlignmentFlag.AlignCenter)
        legend_layout_samples.addWidget(QLabel("<b>Prøver:</b>"))
        legend_layout_samples.addWidget(self.create_legend_item("white", "Klar (Venter)"))
        legend_layout_samples.addWidget(self.create_legend_item("#FFD700", "I gang (Behandles)"))
        legend_layout_samples.addWidget(self.create_legend_item("#28a745", "Færdig"))
        legend_layout_samples.addWidget(self.create_legend_item("red", "Fejl"))
        legend_layout_samples.addWidget(self.create_legend_item("#cccccc", "Ikke i brug"))
        layout.addLayout(legend_layout_samples)

        # 3 Bakker (96 prøver hver) — 12 kolonner x 8 rækker
        trays_layout = QHBoxLayout()
        for tray_idx in range(3):
            t = []
            trays_layout.addWidget(self._create_tray(f"Prøvebakke {tray_idx + 1} (96 stk)", 8, 12, t))
            self.trays.append(t)
        layout.addLayout(trays_layout)

        # --- SEKTION 2: PIPETTESPIDSER OG VISION ---
        bottom_layout = QHBoxLayout()

        # Pipette trays + legend wrapped together so legend centers above the trays only
        pip_container = QWidget()
        pip_vlay = QVBoxLayout(pip_container)
        pip_vlay.setContentsMargins(0, 0, 0, 0)

        legend_layout_pipettes = QHBoxLayout()
        legend_layout_pipettes.setAlignment(Qt.AlignmentFlag.AlignCenter)
        legend_layout_pipettes.addWidget(QLabel("<b>Pipettespidser:</b>"))
        legend_layout_pipettes.addWidget(self.create_legend_item("white", "Klar (Ubrugt)"))
        legend_layout_pipettes.addWidget(self.create_legend_item("gray", "Brugt / Tom"))
        pip_vlay.addLayout(legend_layout_pipettes)

        pip_trays_row = QHBoxLayout()
        for p_tray_idx in range(2):
            t = []
            tray_widget = self._create_tray(f"Pipettebakke {p_tray_idx + 1} (96 stk)", 8, 12, t, compact=True, tip_numbering=True)
            pip_trays_row.addWidget(tray_widget, 1)
            self.pipette_trays.append(t)
        pip_vlay.addLayout(pip_trays_row)

        bottom_layout.addWidget(pip_container, 2)

        # --- VISION KAMERA SEKTION ---
        vision_group = QGroupBox("Kamera")
        v_lay = QVBoxLayout()

        # Two camera feeds side by side
        cam_row = QHBoxLayout()

        live_col = QVBoxLayout()
        lbl_live_title = QLabel("<b>Live billede</b>")
        lbl_live_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_live_feed = QLabel("Kamera ikke tilsluttet")
        self.lbl_live_feed.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_live_feed.setFixedSize(480, 360)
        self.lbl_live_feed.setStyleSheet("background-color: #1a1a1a; border: 1px solid #aaa; color: white;")
        live_col.addWidget(lbl_live_title)
        live_col.addWidget(self.lbl_live_feed, alignment=Qt.AlignmentFlag.AlignCenter)

        scan_col = QVBoxLayout()
        lbl_scan_title = QLabel("<b>Seneste scanning</b>")
        lbl_scan_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_vision_image = QLabel("Intet billede taget endnu")
        self.lbl_vision_image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_vision_image.setFixedSize(480, 360)
        self.lbl_vision_image.setStyleSheet("background-color: #e0e0e0; border: 1px solid #aaa;")
        scan_col.addWidget(lbl_scan_title)
        scan_col.addWidget(self.lbl_vision_image, alignment=Qt.AlignmentFlag.AlignCenter)

        cam_row.addLayout(live_col)
        cam_row.addLayout(scan_col)
        v_lay.addLayout(cam_row)
        vision_group.setLayout(v_lay)
        bottom_layout.addWidget(vision_group, 3)

        layout.addLayout(bottom_layout)

        layout.addStretch()

    def _create_tray(self, title, rows, cols, storage, compact=False, tip_numbering=False):
        """Hjælpefunktion til lynhurtigt at bygge et grid af cirkler (brønde)."""
        group = QGroupBox(title)
        grid = QGridLayout()
        spacing   = 2 if compact else 4
        well_size = 11 if compact else 16
        font_size = 7  if compact else 10
        grid.setSpacing(spacing)
        if tip_numbering:
            wells = {}
            for row in range(rows):
                for col in range(cols):
                    tip_nr = (cols - 1 - col) * rows + (rows - 1 - row) + 1
                    well = QLabel(str(tip_nr))
                    well.setFixedSize(well_size, well_size)
                    well.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    well.setStyleSheet(
                        f"background-color: white; border: 1px solid #666; border-radius: 8px;"
                        f" font-size: {font_size}px;"
                    )
                    grid.addWidget(well, row, col)
                    wells[(row, col)] = well
            for col in range(cols - 1, -1, -1):
                for row in range(rows - 1, -1, -1):
                    storage.append(wells[(row, col)])
        else:
            for row in range(rows):
                for col in range(cols):
                    well = QLabel(str(row * cols + col + 1))
                    well.setFixedSize(well_size, well_size)
                    well.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    well.setStyleSheet(
                        f"background-color: white; border: 1px solid #666; border-radius: 8px;"
                        f" font-size: {font_size}px;"
                    )
                    grid.addWidget(well, row, col)
                    storage.append(well)
        group.setLayout(grid)
        return group

    def create_legend_item(self, color, text):
        widget = QWidget()
        l = QHBoxLayout(widget)
        l.setContentsMargins(10, 0, 10, 0)
        circle = QLabel()
        circle.setFixedSize(14, 14)
        circle.setStyleSheet(f"background-color: {color}; border: 1px solid #666; border-radius: 7px;")
        label = QLabel(text)
        l.addWidget(circle)
        l.addWidget(label)
        return widget

    # ────────────────────────────────────────────────────────────────────────
    # API TIL HOVEDPROGRAMMET (Læs & Skriv værdier)
    # ────────────────────────────────────────────────────────────────────────
    def update_gui_status(self):
        """Kald denne efter at have ændret variablerne i toppen for at opdatere skærmen."""
        # System Status
        self.lbl_safety.setText('<font color="green">●</font> Sikkerhed OK' if self.sys_safety_ok else '<font color="red">●</font> Sikkerhed afbrudt')
        
        # Driftsstatus
        self.lbl_operation_status.setText(f"Status: {self.cyklus_status_text}")
        self.lbl_operation_status.setStyleSheet(f"color: {self.cyklus_status_color}; background-color: transparent;")
        self.lbl_current_step.setText(f"Nuværende trin: {self.cyklus_step_text}")

    def get_current_recipe(self) -> dict:
        """Returnerer en dict med alle indstillinger fra 'Recepter' fanen som rigtige tal."""
        try:
            return {
                "navn": self.recept_navn.text(),
                "antal_proever": int(self.recept_antal_proever.text()),
                "buffer_vol_ul": float(self.recept_buffer_vol.text()),
                "max_afpipettering_ul": float(self.recept_afpipettering_max.text()),
                "pipette_hastighed": float(self.recept_pipette_hastighed.text()),
                "centrifuge1_tid_sek": float(self.recept_centrifuge1_tid.text()),
                "centrifuge1_rpm": int(self.recept_centrifuge1_rpm.text()),
                "centrifuge2_tid_sek": float(self.recept_centrifuge2_tid.text()),
                "centrifuge2_rpm": int(self.recept_centrifuge2_rpm.text()),
                "vision_z_offset_mm": float(self.recept_vision_z_offset.text()),
                "vision_threshold": int(self.recept_vision_threshold.text()),
                "vision_rest_s": float(self.recept_vision_rest_s.text()),
                "hastighed_xy_travel_mm_s":   float(self.recept_speed_xy_travel.text()),
                "hastighed_xy_approach_mm_s": float(self.recept_speed_xy_approach.text()),
                "hastighed_z_travel_mm_s":    float(self.recept_speed_z_travel.text()),
                "hastighed_z_approach_mm_s":  float(self.recept_speed_z_approach.text()),
                "hastighed_pip_mm_s":         float(self.recept_speed_pip.text()),
            "ul_per_mm":                  float(self.recept_ul_per_mm.text())
            }
        except ValueError:
            print("Fejl: Et eller flere felter i Recepten indeholder bogstaver i stedet for tal!")
            return {}

    def get_current_positions(self) -> dict:
        """Returnerer en dict med {lokation: {x, y, z}} som kommatal fra 'Positioner' fanen."""
        try:
            return {loc: {"x": float(inp['x'].text()), "y": float(inp['y'].text()), "z": float(inp['z'].text())} 
                    for loc, inp in self.pos_inputs.items()}
        except ValueError:
            print("Fejl: Et eller flere felter i Positioner indeholder bogstaver!")
            return {}

    def get_calibration_settings(self) -> dict:
        """Returnerer kalibreringsvariabler fra Integration Guiden (Sektion 5)."""
        try:
            return {
                "z2_safe_travel_mm": float(self.cal_z2_safe.text()),
                "z1_safe_travel_mm": float(self.cal_z1_safe.text()),
            }
        except ValueError:
            return {}

    def get_gantry(self) -> Optional[GantryController]:
        """OUTPUT: Returnerer den aktive hardware controller, så main.py kan bruge den til at styre motorerne."""
        return self._gantry

    def set_system_status(self, safety_ok: bool):
        """INPUT: Opdaterer systemets status og sikkerhed på skærmen."""
        self.sys_safety_ok = safety_ok
        self.update_gui_status()

    def set_cycle_status(self, status_text: str, step_text: str, color: str = "green"):
        """INPUT: Raspberry Pi kalder denne for at opdatere tekst og farve på skærmen."""
        self.cyklus_status_text = status_text
        self.cyklus_step_text = step_text
        self.cyklus_status_color = color
        self.update_gui_status()

    def check_start_requested(self) -> bool:
        """OUTPUT: Raspberry Pi kalder denne (i et loop) for at se om operatør har trykket 'START'."""
        return self.is_running

    def check_stop_requested(self) -> bool:
        """OUTPUT: Raspberry Pi kalder denne (i et loop) for at se om operatør har trykket 'STOP'."""
        return self.is_stop_requested

    def acknowledge_stop(self):
        """INPUT: Raspberry Pi kalder denne for at fortælle GUI'en at et tryk på 'STOP' nu er håndteret."""
        self.is_stop_requested = False

    # ---- Simulations logik ----
    def start_simulation(self):
        # Check om der rent faktisk er oprettet forbindelse til hardwaren, inden start tillades
        if not self._gantry or not self._vision:
            QMessageBox.warning(
                self,
                "Ingen Forbindelse",
                "Du er ikke forbundet til maskinen (Teensy)!\nGå til 'Manuel Kørsel' og tryk Connect før du starter."
            )
            return
            
        if not self.sys_safety_ok:
            QMessageBox.warning(
                self,
                "Sikkerhed afbrudt",
                "Kan ikke starte maskinen, da sikkerhedsafbryderen er aktiveret!"
            )
            self.log_list.addItem("[FEJL] Sikkerhed afbrudt. Kan ikke starte!")
            return

        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.is_stop_requested = False
        self.is_running = True # Signalér til hovedprogrammet at cyklussen skal starte
        self.cyklus_status_text = "Maskinen kører"
        self.cyklus_status_color = "#FFA500" # Orange
        self.cyklus_step_text = "Starter cyklus..."
        self.update_gui_status()
        
        self.log_list.addItem("[SYSTEM] Klargør cyklus og opsætter hardware...")
        
        tube, pipette, tips, buffer, centrifuge, vision, tube_opener = self._make_handlers()
        park_x, park_y, park_z = self._get_pos("Park_Stop Position")
        recipe_cfg = self.get_current_recipe()

        # Opret baggrundstråd til kørslen med RecipeRunner
        self.runner_thread = QThread()
        self.runner = RecipeRunner(
            self._gantry, tube, pipette, tips, buffer, centrifuge, vision,
            tube_opener=tube_opener,
            recipe_order_size=recipe_cfg.get("antal_proever", 12),
            centrifuge1_rpm=recipe_cfg.get("centrifuge1_rpm", 3000),
            centrifuge1_time=recipe_cfg.get("centrifuge1_tid_sek", 10.0),
            centrifuge2_rpm=recipe_cfg.get("centrifuge2_rpm", 4000),
            centrifuge2_time=recipe_cfg.get("centrifuge2_tid_sek", 60.0),
            buffer_vol=recipe_cfg.get("buffer_vol_ul", 60.0),
            pipette_vol=recipe_cfg.get("max_afpipettering_ul", 1000.0),
            aspirate_offset=recipe_cfg.get("vision_z_offset_mm", 3.0),
            park_x=park_x,
            park_y=park_y,
            park_z=park_z,
            pipette_ul_per_mm=recipe_cfg.get("ul_per_mm", 17.5),
        )
        self.runner.moveToThread(self.runner_thread)
        
        # Forbind Signaler -> GUI
        self.runner.step_changed.connect(self.on_step_changed)
        self.runner.progress.connect(self.on_progress)
        self.runner.log_message.connect(self.on_log_message)
        self.runner.finished.connect(self.on_recipe_finished)
        self.runner.error.connect(self.on_recipe_error)
        if hasattr(self.runner, 'vision_scanned'):
            self.runner.vision_scanned.connect(self.on_vision_image)

        self.runner.tube_status_changed.connect(self.on_tube_status_changed)
        self.runner.tip_used.connect(self.on_tip_used)
        self.runner.paused.connect(self.on_runner_paused)

        self.runner_thread.started.connect(self.runner.run)
        self.runner.finished.connect(self.runner_thread.quit)
        self.runner.finished.connect(self.runner.deleteLater)
        self.runner_thread.finished.connect(self.runner_thread.deleteLater)

        self.btn_pause.setEnabled(True)
        self.runner_thread.start()

    # ---------------------------------------------------------
    # Handler factory helpers
    # ---------------------------------------------------------
    def _get_pos(self, key):
        """Return (x, y, z) floats for a pos_inputs entry."""
        p = self.pos_inputs.get(key, {})
        return (float(p['x'].text()), float(p['y'].text()), float(p['z'].text()))

    def _make_handlers(self):
        """Build and return (tube, pipette, tips, buffer, centrifuge, vision) from current settings."""
        cal    = self.get_calibration_settings()
        z2_safe = cal.get("z2_safe_travel_mm", 28.0)
        z1_safe = cal.get("z1_safe_travel_mm",  0.0)

        recipe_cfg = self.get_current_recipe()
        xy_t = recipe_cfg.get("hastighed_xy_travel_mm_s",   80.0) * 100.0
        xy_a = recipe_cfg.get("hastighed_xy_approach_mm_s", 40.0) * 100.0
        z_t  = recipe_cfg.get("hastighed_z_travel_mm_s",    20.0) * 400.0
        z_a  = recipe_cfg.get("hastighed_z_approach_mm_s",  10.0) * 400.0
        pip_f = recipe_cfg.get("hastighed_pip_mm_s", 20.0) * 400.0

        tube_handler.TRAY_ORIGINS = [
            self._get_pos("Griber_Prøvebakke 1"),
            self._get_pos("Griber_Prøvebakke 2"),
            self._get_pos("Griber_Prøvebakke 3"),
        ]
        tube_handler.Z2_SAFE_TRAVEL   = z2_safe
        tube_handler.Z1_SAFE_TRAVEL   = z1_safe
        tube_handler.FEED_XY_TRAVEL   = xy_t
        tube_handler.FEED_Z_TRAVEL    = z_t
        tube_handler.FEED_XY_APPROACH = xy_a
        tube_handler.FEED_Z_APPROACH  = z_a

        tr1x, tr1y, tr1z1 = self._get_pos("Pumpe_Pipettebakke 1")
        _, tr2y, _         = self._get_pos("Pumpe_Pipettebakke 2")
        tip_rack_cfg = TipRackConfig()
        tip_rack_cfg.tray1_x0        = tr1x
        tip_rack_cfg.tray1_y0        = tr1y
        tip_rack_cfg.tray1_z0        = tr1z1
        tip_rack_cfg.tray2_y_offset  = tr2y - tr1y
        tip_rack_cfg.safe_z1_mm      = z1_safe
        tip_rack_cfg.feed_xy_travel  = xy_t
        tip_rack_cfg.feed_z_travel   = z_t
        tip_rack_cfg.feed_xy_approach = xy_a
        tip_rack_cfg.feed_z_approach  = z_a

        ex, ey, ez1 = self._get_pos("Pumpe_Aftager station")
        ejector_cfg = EjectorConfig()
        ejector_cfg.slot_x           = ex
        ejector_cfg.slot_y           = ey
        ejector_cfg.slot_z1          = ez1
        ejector_cfg.safe_z1_mm       = z1_safe
        ejector_cfg.feed_xy_travel   = xy_t
        ejector_cfg.feed_z_travel    = z_t
        ejector_cfg.feed_xy_approach = xy_a
        ejector_cfg.feed_z_approach  = z_a

        p1x, p1y, p1z1 = self._get_pos("Pumpe_Prøvebakke 1")
        p2x, p2y, p2z1 = self._get_pos("Pumpe_Prøvebakke 2")
        p3x, p3y, p3z1 = self._get_pos("Pumpe_Prøvebakke 3")
        pip_rack_cfg = PipetteRackConfig()
        pip_rack_cfg.tray_origins    = [(p1x, p1y, p1z1), (p2x, p2y, p2z1), (p3x, p3y, p3z1)]
        pip_rack_cfg.safe_z1_mm      = z1_safe
        pip_rack_cfg.feed_xy_travel  = xy_t
        pip_rack_cfg.feed_z_travel   = z_t
        pip_rack_cfg.feed_xy_approach = xy_a
        pip_rack_cfg.feed_z_approach  = z_a
        pip_rack_cfg.feed_pip         = pip_f

        bx, by, bz1 = self._get_pos("Pumpe_Bufferbeholder")
        buffer_cfg = BufferFluidConfig()
        buffer_cfg.x                 = bx
        buffer_cfg.y                 = by
        buffer_cfg.z1                = bz1
        buffer_cfg.safe_z1_mm        = z1_safe
        buffer_cfg.feed_xy_travel    = xy_t
        buffer_cfg.feed_z_travel     = z_t
        buffer_cfg.feed_xy_approach  = xy_a * 2
        buffer_cfg.feed_z_approach   = z_a * 2
        buffer_cfg.feed_pip          = pip_f

        cx, cy, cz2 = self._get_pos("Griber_Centrifuge")
        cent_cfg = CentrifugeConfig()
        cent_cfg.window_x            = cx
        cent_cfg.window_y            = cy
        cent_cfg.window_z2           = cz2
        cent_cfg.safe_z2             = z2_safe
        cent_cfg.safe_z1             = z1_safe
        cent_cfg.feed_xy_travel      = xy_t
        cent_cfg.feed_z_travel       = z_t
        cent_cfg.feed_xy_approach    = xy_a
        cent_cfg.feed_z_approach     = z_a

        vx, vy, vz2 = self._get_pos("Griber_Vision")
        if self._vision:
            self._vision._cfg.x              = vx
            self._vision._cfg.y              = vy
            self._vision._cfg.z2             = vz2
            self._vision._cfg.safe_z1        = z1_safe
            self._vision._cfg.safe_z2        = z2_safe
            self._vision._cfg.feed_xy_travel = xy_t
            self._vision._cfg.feed_z_travel  = z_t
            self._vision._cfg.rest_s         = recipe_cfg.get("vision_rest_s", 1.0)

        gx, gy, gz2 = self._get_pos("Griber_Tube Åbner")
        px, _, pz1 = self._get_pos("Pumpe_Tube Åbner")
        _tube_opener_mod.STATION_X             = gx
        _tube_opener_mod.STATION_Y             = gy
        _tube_opener_mod.STATION_Z2_OPERATE    = gz2
        _tube_opener_mod.STATION_PIP_X         = px
        _tube_opener_mod.STATION_Z1_TUBE_LEVEL = pz1
        _tube_opener_mod.STATION_Z2_SAFE       = z2_safe
        _tube_opener_mod.STATION_Z1_SAFE       = z1_safe
        _tube_opener_mod.FEED_XY_TRAVEL        = xy_t
        _tube_opener_mod.FEED_Z_TRAVEL         = z_t
        _tube_opener_mod.FEED_XY_APPROACH      = xy_a
        _tube_opener_mod.FEED_Z_APPROACH       = z_a
        _tube_opener_mod.FEED_PIP              = pip_f

        tube_h        = TubeHandler(self._gantry)
        pipette_h     = PipetteHandler(self._gantry, pip_rack_cfg)
        tips_h        = TipManager(self._gantry, tip_rack_cfg, ejector_cfg)
        buffer_h      = BufferFluidHandler(self._gantry, buffer_cfg)
        centrifuge_h  = CentrifugeLoader(self._gantry, cent_cfg, tube_h)
        tube_opener_h = TubeOpenerStation(self._gantry, tube_h)
        return tube_h, pipette_h, tips_h, buffer_h, centrifuge_h, self._vision, tube_opener_h

    def _get_qc_handlers(self):
        """Return cached quick-command handlers so state (held tube, attached tip) persists between button presses."""
        if self._qc_handlers is None:
            self._qc_handlers = self._make_handlers()
        return self._qc_handlers

    # ---------------------------------------------------------
    # Quick Commands helpers
    # ---------------------------------------------------------
    def _set_quick_btns_enabled(self, enabled: bool):
        for btn in self._quick_cmd_btns:
            btn.setEnabled(enabled)

    def _run_quick_cmd(self, fn):
        """Run fn() in a background worker; disable quick-command buttons while running."""
        if not self._gantry:
            QMessageBox.warning(self, "Ikke forbundet", "Forbind til maskinen under 'Manuel Kørsel' først.")
            return
        if self.is_running:
            QMessageBox.warning(self, "Cyklus kører", "Stop den automatiske cyklus inden du kører quick-kommandoer.")
            return
        self._set_quick_btns_enabled(False)
        w = Worker(fn)
        w.signals.finished.connect(lambda: self._set_quick_btns_enabled(True))
        w.signals.error.connect(lambda e: (
            QMessageBox.critical(self, "Fejl i quick-kommando", e),
            self._set_quick_btns_enabled(True),
        ))
        self._start_worker(w)

    def stop_simulation(self):
        self.is_running = False
        self.is_stop_requested = True
        self._paused = False
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.btn_pause.setEnabled(False)
        self.btn_pause.setText("PAUSE")
        self.cyklus_status_text = "Cyklus Stoppet"
        self.cyklus_status_color = "red"
        self.cyklus_step_text = "Tryk START for at genoptage, eller RESET for at starte forfra."
        self.update_gui_status()
        
        if hasattr(self, 'runner') and self.runner:
            self.runner.stop()

        # Sender øjeblikkeligt et fysisk STOP-signal til Teensy'en (hardware) uden at vente på main-loopet
        if self._gantry:
            try:
                self._gantry.stop()
            except Exception as e:
                print(f"Kunne ikke sende STOP-signal til hardwaren: {e}")

    def reset_simulation(self):
        reply = QMessageBox.question(
            self,
            "Bekræft Nulstilling",
            "Bekræft venligst følgende før nulstilling:\n\n"
            "• Har du fyldt bakker med eppendorfrør?\n"
            "• Har du fyldt pipettespidser på?\n"
            "• Har du fyldt buffervæske?\n"
            "• Har du tømt skuffen?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            self.is_running = False # Signalér til hovedprogrammet at det skal stoppe
            self.is_stop_requested = False
            self.cyklus_tray_idx = -1
            self.cyklus_well_idx = -1
            self.btn_start.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.cyklus_status_text = "Klar til drift"
            self.cyklus_status_color = "green"
            self.cyklus_step_text = "Tryk START for at begynde"
            self.update_gui_status()
            # Nulstil alle Prøver og Pipetter til hvid
            for t_list in self.trays + self.pipette_trays:
                for well in t_list:
                    well.setStyleSheet("background-color: white; border: 1px solid #666; border-radius: 8px;")
            # Grå rør der ikke er i opskriften ud
            try:
                order_size = int(self.recept_antal_proever.text())
            except (ValueError, AttributeError):
                order_size = 96
            for tray_list in self.trays:
                for well_idx in range(order_size, 96):
                    tray_list[well_idx].setStyleSheet("background-color: #cccccc; border: 1px solid #aaa; border-radius: 8px;")

    def update_progress(self, tray_idx: int, well_idx: int, p_tray_idx: int = None, p_well_idx: int = None):
        """
        Kald denne metode fra din main kode for at opdatere visningen!
        tray_idx: 0-2 (Prøvebakke indeks)
        well_idx: 0-95 (Rør indeks i bakken)
        p_tray_idx: 0-1 (Valgfri. Beregnes automatisk ud fra røret hvis None)
        p_well_idx: 0-95 (Valgfri. Beregnes automatisk ud fra røret hvis None)
        """
        # 1. Sæt den forrige prøve til GRØN (Færdig) før vi skifter index
        if 0 <= self.cyklus_tray_idx < 3 and 0 <= self.cyklus_well_idx < 96:
            # Undgå at overskrive hvis det er præcis det samme rør, der kaldes igen
            if not (self.cyklus_tray_idx == tray_idx and self.cyklus_well_idx == well_idx):
                self.set_well_color(self.cyklus_tray_idx, self.cyklus_well_idx, "#28a745")

        # Opdater state
        self.cyklus_tray_idx = tray_idx
        self.cyklus_well_idx = well_idx
            
        # 2. Sæt den nuværende prøve til GUL (I gang)
        if 0 <= self.cyklus_tray_idx < 3 and 0 <= self.cyklus_well_idx < 96:
            self.set_well_color(self.cyklus_tray_idx, self.cyklus_well_idx, "#FFD700") 
            
            # Opdater teksten for nuværende trin
            self.cyklus_step_text = f"Behandler Bakke {self.cyklus_tray_idx + 1}, Prøve {self.cyklus_well_idx + 1}"
            self.update_gui_status()
            
            # -- Opdatering af Pipettespidser --
            if p_tray_idx is None or p_well_idx is None:
                # Beregn det totale nummer af prøven vi er nået til (0-287)
                total_current_sample = (self.cyklus_tray_idx * 96) + self.cyklus_well_idx
                p_tray_idx = total_current_sample // 96
                p_well_idx = total_current_sample % 96
            
            # Gør pipettespidsen GRÅ (hvis der stadig er pipetter tilbage i de 2 bakker)
            if 0 <= p_tray_idx < 2 and 0 <= p_well_idx < 96:
                self.set_pipette_color(p_tray_idx, p_well_idx, "gray")

    def cycle_finished(self):
        """Kald denne fra main koden, når alle rør er behandlet."""
        # Gør det sidste aktive rør grønt
        if 0 <= self.cyklus_tray_idx < 3 and 0 <= self.cyklus_well_idx < 96:
            self.set_well_color(self.cyklus_tray_idx, self.cyklus_well_idx, "#28a745")
            
        self.is_running = False
        self.btn_start.setEnabled(False) # Tvinger brugeren til at trykke RESET før næste start
        self.btn_stop.setEnabled(False)
        self.cyklus_status_text = "Cyklus fuldført!"
        self.cyklus_status_color = "green"
        self.cyklus_step_text = "Alle bakker er færdige. Klik på RESET."
        self.update_gui_status()

    def set_well_color(self, tray_idx, well_idx, color):
        if tray_idx < 3 and well_idx < 96:
            self.trays[tray_idx][well_idx].setStyleSheet(f"background-color: {color}; border: 1px solid #666; border-radius: 8px;")

    def set_pipette_color(self, p_tray_idx, p_well_idx, color):
        if p_tray_idx < 2 and p_well_idx < 96:
            self.pipette_trays[p_tray_idx][p_well_idx].setStyleSheet(f"background-color: {color}; border: 1px solid #666; border-radius: 8px;")

    # =========================================================================
    # 🔗 RECIPE RUNNER INTEGRATION (Guide Sektion 3) 🔗
    # =========================================================================
    @Slot(str)
    def on_step_changed(self, step_name: str):
        """Forbindes til runner.step_changed"""
        self.set_cycle_status(self.cyklus_status_text, step_name, self.cyklus_status_color)

    @Slot(int, int)
    def on_progress(self, current: int, total: int):
        """Forbindes til runner.progress"""
        if total > 0 and current < 288: # Op til 3 bakker á 96 rør
            tray_idx = current // 96
            well_idx = current % 96
            self.update_progress(tray_idx, well_idx)

    @Slot(str)
    def on_log_message(self, msg: str):
        """Forbindes til runner.log_message"""
        self.log_list.addItem(f"[LOG] {msg}")
        self.log_list.scrollToBottom()

    @Slot()
    def on_recipe_finished(self):
        """Forbindes til runner.finished"""
        self.cycle_finished()

    @Slot(str)
    def on_recipe_error(self, err_msg: str):
        """Forbindes til runner.error"""
        self.set_cycle_status("Fejl i Cyklus", err_msg, "red")
        self.btn_start.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.is_running = False

    @Slot(str)
    def on_vision_image(self, image_path: str):
        """Forbindes til runner.vision_scanned — fryser seneste scanning stillbillede."""
        pixmap = QPixmap(image_path)
        if not pixmap.isNull():
            pixmap = pixmap.scaled(self.lbl_vision_image.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.lbl_vision_image.setPixmap(pixmap)

    @Slot()
    def _update_live_feed(self):
        """QTimer callback — opdaterer live kamera feed med overlay (~10 fps)."""
        frame = _camera_get_frame()
        if frame is None:
            return
        line_x, line_y, fraction, strength = _overlay_find_phase_line(frame)
        annotated = _overlay_draw(frame, line_x, line_y, fraction, strength)
        self.lbl_live_feed.setPixmap(_frame_to_pixmap(annotated, self.lbl_live_feed.size()))

    @Slot(int, int, str)
    def on_tube_status_changed(self, tray: int, tube_nr: int, status: str):
        """Forbindes til runner.tube_status_changed"""
        color = {"processing": "#FFD700", "done": "#28a745", "error": "red"}.get(status, "white")
        self.set_well_color(tray - 1, tube_nr - 1, color)

    @Slot(int, int)
    def on_tip_used(self, tip_tray: int, tip_nr: int):
        """Forbindes til runner.tip_used"""
        self.set_pipette_color(tip_tray - 1, tip_nr - 1, "gray")

    def toggle_pause(self):
        if self._paused:
            self.runner.resume()
        else:
            self.runner.pause()

    @Slot(bool)
    def on_runner_paused(self, is_paused: bool):
        self._paused = is_paused
        self.btn_pause.setText("FORTSÆT" if is_paused else "PAUSE")
        if is_paused:
            self.cyklus_status_text = "Pauset"
            self.cyklus_status_color = "#FFA500"
            self.cyklus_step_text = "Tryk 'FORTSÆT' for at genoptage"
        else:
            self.cyklus_status_text = "Kørende"
            self.cyklus_status_color = "green"
            self.cyklus_step_text = ""
        self.update_gui_status()

    def handle_login(self):
        if self.input_user.text() == "admin" and self.input_pass.text() == "1234":
            self.lbl_login_status.setStyleSheet("color: green;")
            self.lbl_login_status.setText("Logget ind som Administrator")
            self.set_admin_tabs_enabled(True)
            self.btn_login.hide()
            self.btn_logout.show()
            self.login_form_widget.hide() # Skjul tekstfelterne
        else:
            self.lbl_login_status.setStyleSheet("color: red;")
            self.lbl_login_status.setText("Forkert brugernavn eller adgangskode!")

    def handle_logout(self):
        self.input_user.clear()
        self.input_pass.clear()
        self.lbl_login_status.setText("Logget ud.")
        self.set_admin_tabs_enabled(False)
        self.btn_login.show()
        self.btn_logout.hide()
        self.login_form_widget.show() # Vis tekstfelterne igen

    def set_admin_tabs_enabled(self, enabled):
        self.tabs.setTabEnabled(1, enabled) # Manuel Kørsel
        self.tabs.setTabEnabled(2, enabled) # Recepter
        self.tabs.setTabEnabled(3, enabled) # Positioner
        self.tabs.setTabEnabled(4, enabled) # Quick Kommandoer

    # ---------------------------------------------------------
    # Øvrige administrator faner
    # ---------------------------------------------------------
    def setup_manuel_tab(self):
        layout = QVBoxLayout(self.tab_manuel)
        layout.setSpacing(8)

        # Toolbar
        row = QHBoxLayout()
        self._lbl_conn = QLabel("● Disconnected")
        self._lbl_conn.setStyleSheet("color: #c0392b; font-weight: bold;")
        row.addWidget(self._lbl_conn)
        btn_conn = QPushButton("Connect…")
        btn_conn.clicked.connect(self._on_connect_btn)
        row.addWidget(btn_conn)
        self.lbl_manuel_status = QLabel("Status: Klar")
        row.addWidget(self.lbl_manuel_status)
        row.addStretch()
        btn_stop = QPushButton("⬛  STOP")
        btn_stop.setStyleSheet("background-color: #c0392b; color: white; font-weight: bold; padding: 6px 20px;")
        btn_stop.clicked.connect(self._on_stop)
        row.addWidget(btn_stop)
        btn_en = QPushButton("Enable")
        btn_en.clicked.connect(self._on_enable)
        row.addWidget(btn_en)
        btn_dis = QPushButton("Disable")
        btn_dis.clicked.connect(self._on_disable)
        row.addWidget(btn_dis)
        layout.addLayout(row)

        panels = QHBoxLayout()
        panels.setSpacing(8)
        
        # Position panel
        box_pos = QGroupBox("Position")
        lay_pos = QVBoxLayout(box_pos)
        self._pos_labels = {}
        for axis in ("X", "Y", "Z1", "Z2", "PIP"):
            r = QHBoxLayout()
            r.addWidget(QLabel(f"{axis}:"))
            lbl = QLabel("—")
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lbl.setMinimumWidth(72)
            r.addWidget(lbl)
            r.addWidget(QLabel("mm"))
            lay_pos.addLayout(r)
            self._pos_labels[axis.lower()] = lbl
        btn_refresh = QPushButton("Refresh")
        btn_refresh.clicked.connect(self._force_refresh)
        lay_pos.addWidget(btn_refresh)
        lay_pos.addStretch()
        panels.addWidget(box_pos)

        # Jog panel
        box_jog = QGroupBox("Jog")
        lay_jog = QVBoxLayout(box_jog)
        step_row = QHBoxLayout()
        step_row.addWidget(QLabel("Step:"))
        self._step_combo = QComboBox()
        for s in self._STEP_SIZES:
            self._step_combo.addItem(f"{s} mm", s)
        self._step_combo.setCurrentIndex(2)
        step_row.addWidget(self._step_combo)
        lay_jog.addLayout(step_row)

        grid = QGridLayout()
        grid.setSpacing(3)
        def _arrow(label: str, fn: Callable) -> QPushButton:
            b = QPushButton(label)
            b.setFixedSize(46, 46)
            b.setEnabled(False)
            b.clicked.connect(fn)
            self._motion_btns.append(b)
            return b
        grid.addWidget(_arrow("▲", lambda: self._jog_xy(dy=+1)), 0, 1)
        grid.addWidget(_arrow("◄", lambda: self._jog_xy(dx=-1)), 1, 0)
        lbl_xy = QLabel("XY")
        lbl_xy.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(lbl_xy, 1, 1)
        grid.addWidget(_arrow("►", lambda: self._jog_xy(dx=+1)), 1, 2)
        grid.addWidget(_arrow("▼", lambda: self._jog_xy(dy=-1)), 2, 1)
        lay_jog.addLayout(grid)

        for label, axis in [("Z1", "z1"), ("Z2", "z2"), ("PIP", "pip")]:
            r = QHBoxLayout()
            r.addWidget(QLabel(label))
            r.addStretch()
            btn_m = QPushButton("−")
            btn_m.setFixedWidth(38)
            btn_m.setEnabled(False)
            btn_m.clicked.connect(lambda _=False, a=axis: self._jog_z(a, -1))
            self._motion_btns.append(btn_m)
            r.addWidget(btn_m)
            btn_p = QPushButton("+")
            btn_p.setFixedWidth(38)
            btn_p.setEnabled(False)
            btn_p.clicked.connect(lambda _=False, a=axis: self._jog_z(a, +1))
            self._motion_btns.append(btn_p)
            r.addWidget(btn_p)
            lay_jog.addLayout(r)
        lay_jog.addStretch()
        panels.addWidget(box_jog)

        # Absolute move panel
        box_abs = QGroupBox("Absolute Move")
        lay_abs = QVBoxLayout(box_abs)
        self._abs_spins = {}
        for axis, (lo, hi) in self._AXIS_RANGES.items():
            r = QHBoxLayout()
            r.addWidget(QLabel(f"{axis.upper()}:"))
            spin = QDoubleSpinBox()
            spin.setRange(lo, hi)
            spin.setDecimals(2)
            spin.setSuffix(" mm")
            spin.setMinimumWidth(110)
            spin.valueChanged.connect(self._on_abs_spin_changed)
            r.addWidget(spin)
            lay_abs.addLayout(r)
            self._abs_spins[axis] = spin
        btn_row = QHBoxLayout()
        btn_go = QPushButton("GO")
        btn_go.setStyleSheet("font-weight: bold; padding: 6px;")
        btn_go.setEnabled(False)
        btn_go.clicked.connect(self._on_abs_go)
        self._motion_btns.append(btn_go)
        btn_row.addWidget(btn_go)
        btn_sync = QPushButton("Sync")
        btn_sync.clicked.connect(self._on_abs_sync)
        btn_row.addWidget(btn_sync)
        lay_abs.addLayout(btn_row)
        lay_abs.addStretch()
        panels.addWidget(box_abs)
        layout.addLayout(panels)

        # Homing bar
        box_home = QGroupBox("Homing")
        lay_home = QHBoxLayout(box_home)
        lay_home.addWidget(QLabel("Home:"))
        for label, axes in [("All", ""), ("X", "X"), ("Y", "Y"), ("Z1", "Z1"), ("Z2", "Z2"), ("PIP", "P"), ("Rod", "ROD")]:
            btn = QPushButton(label)
            btn.setEnabled(False)
            
            if axes == "":
                # Gør 'Home All' ekstra stor
                btn.setText("HOME ALL")
                btn.setMinimumHeight(75)
                btn.setMinimumWidth(110)
                btn.setStyleSheet("font-size: 16px; font-weight: bold;")
            else:
                # Gør de individuelle home-knapper store
                btn.setMinimumHeight(60)
                btn.setMinimumWidth(70)
                btn.setStyleSheet("font-size: 14px; font-weight: bold;")
                
            btn.clicked.connect(lambda _=False, a=axes: self._on_home(a))
            self._motion_btns.append(btn)
            lay_home.addWidget(btn)
        lay_home.addStretch()
        layout.addWidget(box_home)

        # Gripper panel
        box_grip = QGroupBox("Gripper")
        lay_grip = QHBoxLayout(box_grip)
        jaw_box = QGroupBox("Jaw (Servo A)")
        jaw_lay = QVBoxLayout(jaw_box)
        angle_row = QHBoxLayout()
        angle_row.addWidget(QLabel("Angle:"))
        self._jaw_spin = QDoubleSpinBox()
        self._jaw_spin.setRange(0.0, 180.0)
        self._jaw_spin.setDecimals(1)
        self._jaw_spin.setSuffix("°")
        self._jaw_spin.setValue(90.0)
        angle_row.addWidget(self._jaw_spin)
        btn_set = QPushButton("Set")
        btn_set.clicked.connect(self._on_grip_a_set)
        angle_row.addWidget(btn_set)
        jaw_lay.addLayout(angle_row)
        preset_row = QHBoxLayout()
        for label, deg in [("Open", 60.0), ("Half", 63.0), ("Close", 66.0)]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, d=deg: self._on_grip_a_preset(d))
            preset_row.addWidget(btn)
        jaw_lay.addLayout(preset_row)
        lay_grip.addWidget(jaw_box)

        rod_box = QGroupBox("Rod (Servo B)")
        rod_lay = QVBoxLayout(rod_box)
        btn_ext = QPushButton("Extend Rod")
        btn_ext.clicked.connect(self._on_rod_extend)
        rod_lay.addWidget(btn_ext)
        btn_ret = QPushButton("Retract Rod")
        btn_ret.clicked.connect(self._on_rod_retract)
        rod_lay.addWidget(btn_ret)
        lay_grip.addWidget(rod_box)

        tube_servo_box = QGroupBox("Tube (Servo C)")
        tube_servo_lay = QVBoxLayout(tube_servo_box)
        angle_row_c = QHBoxLayout()
        angle_row_c.addWidget(QLabel("Angle:"))
        self._tube_servo_spin = QDoubleSpinBox()
        self._tube_servo_spin.setRange(0.0, 120.0)
        self._tube_servo_spin.setDecimals(1)
        self._tube_servo_spin.setSuffix("°")
        self._tube_servo_spin.setValue(15.0)
        angle_row_c.addWidget(self._tube_servo_spin)
        btn_tube_set = QPushButton("Set")
        btn_tube_set.clicked.connect(self._on_tube_servo_set)
        angle_row_c.addWidget(btn_tube_set)
        tube_servo_lay.addLayout(angle_row_c)
        preset_row_c = QHBoxLayout()
        for label, deg in [("Open", 120.0), ("Load", 15.0), ("Close", 5.0)]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda _=False, d=deg: self._on_tube_servo_preset(d))
            preset_row_c.addWidget(btn)
        tube_servo_lay.addLayout(preset_row_c)
        lay_grip.addWidget(tube_servo_box)
        layout.addWidget(box_grip)
        
        # --- SEKTION 3: LOG VINDUE ---
        layout.addWidget(QLabel("<b>Aktivitetslog:</b>"))
        self.log_list = QListWidget()
        self.log_list.setStyleSheet("background-color: white; border: 1px solid #aaa; font-family: monospace; font-size: 12px; max-height: 150px;")
        layout.addWidget(self.log_list)

        layout.addStretch()

    def setup_recept_tab(self):
        layout = QVBoxLayout(self.tab_recept)
        
        # Opret et grid til at organisere kategorierne pænt i bokse
        grid = QGridLayout()
        
        # --- 0. Generelt ---
        self.recept_navn = QLineEdit("Standard_Ekstraktion")
        self.recept_antal_proever = QLineEdit("96")
        grid.addWidget(self._create_form_group("Generelt", [
            ("Recept Navn:", self.recept_navn),
            ("Antal prøver (1-96):", self.recept_antal_proever)
        ]), 0, 0)
        
        # --- 1. Væsker og Volumener ---
        self.recept_buffer_vol = QLineEdit("500")
        self.recept_buffer_vol.setValidator(QDoubleValidator(0, 900, 1))
        self.recept_afpipettering_max = QLineEdit("900")
        self.recept_afpipettering_max.setValidator(QDoubleValidator(0, 900, 1))
        self.recept_pipette_hastighed = QLineEdit("50")
        grid.addWidget(self._create_form_group("Væsker og Volumener (Sprøjtepumpen)", [
            ("Buffer tilførsel (µL):", self.recept_buffer_vol),
            ("Afpipettering volumen (µL):", self.recept_afpipettering_max),
            ("Pipetteringshastighed (µL/sek):", self.recept_pipette_hastighed)
        ]), 0, 1)
        
        # --- 2. Centrifugering 1 ---
        self.recept_centrifuge1_tid = QLineEdit("120")
        self.recept_centrifuge1_rpm = QLineEdit("3000")
        grid.addWidget(self._create_form_group("Centrifugering 1", [
            ("Centrifugeringstid (Sekunder):", self.recept_centrifuge1_tid),
            ("Centrifugehastighed (RPM):", self.recept_centrifuge1_rpm)
        ]), 1, 0)
        
        # --- 3. Centrifugering 2 ---
        self.recept_centrifuge2_tid = QLineEdit("60")
        self.recept_centrifuge2_rpm = QLineEdit("4000")
        grid.addWidget(self._create_form_group("Centrifugering 2", [
            ("Centrifugeringstid (Sekunder):", self.recept_centrifuge2_tid),
            ("Centrifugehastighed (RPM):", self.recept_centrifuge2_rpm)
        ]), 1, 1)
        
        # --- 4. Vision og Præcision ---
        self.recept_vision_z_offset = QLineEdit("2.0")
        self.recept_vision_threshold = QLineEdit("128")
        self.recept_vision_rest_s = QLineEdit("1.0")
        grid.addWidget(self._create_form_group("Vision og Præcision", [
            ("Sikkerhedsafstand til bundfald (mm):", self.recept_vision_z_offset),
            ("Kontrast-threshold (0-255):", self.recept_vision_threshold),
            ("Hvile-tid ved scanning (sek):", self.recept_vision_rest_s),
        ]), 2, 0)

        # --- 5. Motorhastigheder ---
        self.recept_speed_xy_travel   = QLineEdit("80")
        self.recept_speed_xy_approach = QLineEdit("40")
        self.recept_speed_z_travel    = QLineEdit("20")
        self.recept_speed_z_approach  = QLineEdit("10")
        self.recept_speed_pip         = QLineEdit("20")
        self.recept_ul_per_mm         = QLineEdit("17.5")
        grid.addWidget(self._create_form_group("Motorhastigheder (mm/sek)", [
            ("XY Kørehastighed (transit):",   self.recept_speed_xy_travel),
            ("XY Tilgangshastighed:",         self.recept_speed_xy_approach),
            ("Z Kørehastighed (transit):",    self.recept_speed_z_travel),
            ("Z Tilgangshastighed:",          self.recept_speed_z_approach),
            ("PIP (Plunger) hastighed:",      self.recept_speed_pip),
            ("Plunger forhold (µL/mm):",      self.recept_ul_per_mm),
        ]), 3, 0)
        
        layout.addLayout(grid)
        
        btn_save = QPushButton("Gem og Send Recept")
        btn_save.clicked.connect(lambda: print(f"Gemt: {self.recept_navn.text()} - {self.recept_antal_proever.text()} prøver"))
        layout.addWidget(btn_save)
        layout.addStretch()

    def _create_form_group(self, title, fields):
        """Hjælpefunktion til at bygge layout for recept-indstillingerne."""
        group = QGroupBox(title)
        form = QFormLayout()
        for label, widget in fields:
            form.addRow(label, widget)
        group.setLayout(form)
        return group

    def setup_positioner_tab(self):
        layout = QVBoxLayout(self.tab_positioner)
        
        self.pos_inputs = {} # Gemmer felterne i en ordbog, så de nemt kan læses senere
        
        # --- Griber Sektion ---
        layout.addWidget(self._create_pos_group(
            "Griber (Z2)", "Z2", "Griber",
            ["Prøvebakke 1", "Prøvebakke 2", "Prøvebakke 3", "Centrifuge", "Vision",
             "Tube Åbner"],
            defaults=[
                (349.5, 234.5, 110.0),  # TRAY_ORIGINS[0]
                (349.5, 118.5, 110.0),  # TRAY_ORIGINS[1]
                (349.5,   3.5, 110.0),  # TRAY_ORIGINS[2]
                (540.0,  81.0, 108.5),  # CentrifugeConfig window
                (527.0, 279.0,  96.0),  # VisionStationConfig
                (  0.0,   0.0,   0.0),  # TubeOpenerStation gripper (TUNE ME)
            ]
        ))

        # --- Sprøjtepumpe Sektion ---
        layout.addWidget(self._create_pos_group(
            "Sprøjtepumpe / Pipette (Z1)", "Z1", "Pumpe",
            ["Prøvebakke 1", "Prøvebakke 2", "Prøvebakke 3",
             "Pipettebakke 1", "Pipettebakke 2", "Aftager station", "Bufferbeholder",
             "Tube Åbner"],
            defaults=[
                (470.5, 236.0,  77.5),  # PipetteRackConfig tray 1
                (470.5, 120.0,  77.5),  # PipetteRackConfig tray 2
                (470.5,   5.0,  77.5),  # PipetteRackConfig tray 3
                ( 52.5, 184.5, 125.5),  # TipRackConfig tray 1
                ( 52.5, 342.5, 125.5),  # TipRackConfig tray 2 (y = tray1_y + tray2_y_offset)
                ( 92.0, 335.5,  96.0),  # EjectorConfig slot
                (576.0, 228.0, 129.0),  # BufferFluidConfig
                (  0.0,   0.0,   0.0),  # TubeOpenerStation pipette opening (TUNE ME)
            ]
        ))

        # --- Parkering Sektion ---
        layout.addWidget(self._create_pos_group(
            "Parkering (Stop)", "Z (Sikker)", "Park",
            ["Stop Position"],
            defaults=[
                (0.0, 0.0, 0.0),
            ]
        ))

        # --- Kalibrering Sektion ---
        cal_group = QGroupBox("System Kalibrering")
        cal_form = QFormLayout()
        self.cal_z2_safe  = QLineEdit("28.0")
        self.cal_z1_safe  = QLineEdit("0.0")
        cal_form.addRow("Z2 Sikker kørehøjde (mm):",   self.cal_z2_safe)
        cal_form.addRow("Z1 Sikker kørehøjde (mm):",   self.cal_z1_safe)
        cal_group.setLayout(cal_form)
        layout.addWidget(cal_group)

        btn_save = QPushButton("Opdater Positioner")
        btn_save.clicked.connect(lambda: print("Positioner opdateret"))
        layout.addWidget(btn_save)
        layout.addStretch()

    # ---------------------------------------------------------
    # Quick Kommandoer tab
    # ---------------------------------------------------------
    def setup_quick_commands_tab(self):
        outer = QVBoxLayout(self.tab_quick)

        title = QLabel("Quick Kommandoer — Manuel Kørsel af Subfunktioner")
        title.setFont(QFont("Arial", 15, QFont.Weight.Bold))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(title)

        note = QLabel("Kræver aktiv forbindelse (Manuel Kørsel → Connect). Knapper deaktiveres mens en kommando kører.")
        note.setStyleSheet("color: #555; font-size: 12px;")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(note)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        grid = QGridLayout(container)
        grid.setSpacing(10)
        scroll.setWidget(container)
        outer.addWidget(scroll)

        def _qbtn(label: str) -> QPushButton:
            btn = QPushButton(label)
            btn.setMinimumHeight(36)
            self._quick_cmd_btns.append(btn)
            return btn

        # ── 1. Rør (Tube Handler) ─────────────────────────────────────────────
        grp_tube = QGroupBox("Rør (Tube Handler)")
        lay_tube = QFormLayout(grp_tube)
        self._qc_tube_tray = QSpinBox(); self._qc_tube_tray.setRange(1, 3); self._qc_tube_tray.setValue(1)
        self._qc_tube_nr   = QSpinBox(); self._qc_tube_nr.setRange(1, 96);  self._qc_tube_nr.setValue(1)
        lay_tube.addRow("Bakke (1-3):", self._qc_tube_tray)
        lay_tube.addRow("Rør nr (1-96):", self._qc_tube_nr)
        btn_pick  = _qbtn("Hent rør")
        btn_place = _qbtn("Aflæg rør")
        def _do_pick_tube():
            h = self._get_qc_handlers()[0]
            h._holding = False
            h.pick_tube(tray=self._qc_tube_tray.value(), tube_nr=self._qc_tube_nr.value())
        def _do_place_tube():
            h = self._get_qc_handlers()[0]
            h._holding = True
            h.place_tube(tray=self._qc_tube_tray.value(), tube_nr=self._qc_tube_nr.value())
        btn_pick.clicked.connect(lambda: self._run_quick_cmd(_do_pick_tube))
        btn_place.clicked.connect(lambda: self._run_quick_cmd(_do_place_tube))
        btn_row_tube = QHBoxLayout()
        btn_row_tube.addWidget(btn_pick)
        btn_row_tube.addWidget(btn_place)
        lay_tube.addRow(btn_row_tube)
        grid.addWidget(grp_tube, 0, 0)

        # ── 2. Pipettespids (Tip Manager) ─────────────────────────────────────
        grp_tip = QGroupBox("Pipettespids (Tip Manager)")
        lay_tip = QFormLayout(grp_tip)
        self._qc_tip_tray = QSpinBox(); self._qc_tip_tray.setRange(1, 2); self._qc_tip_tray.setValue(1)
        self._qc_tip_nr   = QSpinBox(); self._qc_tip_nr.setRange(1, 96);  self._qc_tip_nr.setValue(1)
        lay_tip.addRow("Bakke (1-2):", self._qc_tip_tray)
        lay_tip.addRow("Spids nr (1-96):", self._qc_tip_nr)
        btn_tip_pick  = _qbtn("Tag spids")
        btn_tip_eject = _qbtn("Skub spids af")
        def _do_tip_pickup():
            h = self._get_qc_handlers()[2]
            h._has_tip = False
            h.pickup(tip=(self._qc_tip_nr.value()-1), tray=self._qc_tip_tray.value())
        def _do_tip_eject():
            h = self._get_qc_handlers()[2]
            h._has_tip = True
            h.eject()
        btn_tip_pick.clicked.connect(lambda: self._run_quick_cmd(_do_tip_pickup))
        btn_tip_eject.clicked.connect(lambda: self._run_quick_cmd(_do_tip_eject))
        btn_row_tip = QHBoxLayout()
        btn_row_tip.addWidget(btn_tip_pick)
        btn_row_tip.addWidget(btn_tip_eject)
        lay_tip.addRow(btn_row_tip)
        grid.addWidget(grp_tip, 0, 1)

        # ── 3. Centrifuge ─────────────────────────────────────────────────────
        grp_cent = QGroupBox("Centrifuge")
        lay_cent = QFormLayout(grp_cent)
        self._qc_cent_hole = QSpinBox(); self._qc_cent_hole.setRange(1, 12); self._qc_cent_hole.setValue(1)
        self._qc_cent_rpm  = QSpinBox(); self._qc_cent_rpm.setRange(0, 6000); self._qc_cent_rpm.setValue(3000); self._qc_cent_rpm.setSingleStep(100)
        self._qc_cent_time = QDoubleSpinBox(); self._qc_cent_time.setRange(0, 3600); self._qc_cent_time.setValue(30); self._qc_cent_time.setSuffix(" sek")
        lay_cent.addRow("Hul nr (1-12):", self._qc_cent_hole)
        lay_cent.addRow("RPM:", self._qc_cent_rpm)
        lay_cent.addRow("Spintid:", self._qc_cent_time)

        btn_cent_idx    = _qbtn("Indekser rotor")
        btn_cent_load   = _qbtn("Læg rør i")
        btn_cent_unload = _qbtn("Tag rør ud")
        btn_cent_open   = _qbtn("Åbn låg")
        btn_cent_close  = _qbtn("Luk låg")
        btn_cent_spin   = _qbtn("Start spin")
        btn_cent_stop   = _qbtn("Stop centrifuge")

        btn_cent_idx.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[4].index_rotor()
        ))
        btn_cent_load.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[4].load_tube(hole=self._qc_cent_hole.value())
        ))
        btn_cent_unload.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[4].unload_tube(hole=self._qc_cent_hole.value())
        ))
        btn_cent_open.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._gantry.centrifuge_open_lid()
        ))
        btn_cent_close.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._gantry.centrifuge_close_lid()
        ))
        btn_cent_spin.clicked.connect(lambda: self._run_quick_cmd(
            lambda: (
                self._gantry.centrifuge_rpm(self._qc_cent_rpm.value()),
                self._gantry.centrifuge_spin(self._qc_cent_time.value()),
            )
        ))
        btn_cent_stop.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._gantry.centrifuge_stop()
        ))

        cent_row1 = QHBoxLayout(); cent_row1.addWidget(btn_cent_idx)
        cent_row2 = QHBoxLayout(); cent_row2.addWidget(btn_cent_load); cent_row2.addWidget(btn_cent_unload)
        cent_row3 = QHBoxLayout(); cent_row3.addWidget(btn_cent_open); cent_row3.addWidget(btn_cent_close)
        cent_row4 = QHBoxLayout(); cent_row4.addWidget(btn_cent_spin); cent_row4.addWidget(btn_cent_stop)
        lay_cent.addRow(cent_row1)
        lay_cent.addRow(cent_row2)
        lay_cent.addRow(cent_row3)
        lay_cent.addRow(cent_row4)
        grid.addWidget(grp_cent, 1, 0)

        # ── 4. Buffervæske ────────────────────────────────────────────────────
        grp_buf = QGroupBox("Buffervæske")
        lay_buf = QFormLayout(grp_buf)
        self._qc_buf_vol = QDoubleSpinBox()
        self._qc_buf_vol.setRange(0, 2000)
        self._qc_buf_vol.setValue(500)
        self._qc_buf_vol.setSuffix(" µL")
        lay_buf.addRow("Volumen:", self._qc_buf_vol)

        btn_buf_enter  = _qbtn("Gå til beholder")
        btn_buf_asp    = _qbtn("Aspirer")
        btn_buf_exit   = _qbtn("Træk ud")
        btn_buf_enter.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[3].enter()
        ))
        btn_buf_asp.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[3].aspirate(
                plunger_mm=self._qc_buf_vol.value() / max(float(self.recept_ul_per_mm.text()), 0.001)
            )
        ))
        btn_buf_exit.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[3].exit_container()
        ))
        buf_row = QHBoxLayout()
        buf_row.addWidget(btn_buf_enter)
        buf_row.addWidget(btn_buf_asp)
        buf_row.addWidget(btn_buf_exit)
        lay_buf.addRow(buf_row)
        grid.addWidget(grp_buf, 1, 1)

        # ── 5. Pipettepumpe (PipetteHandler) ─────────────────────────────────
        grp_pip = QGroupBox("Pipettepumpe")
        lay_pip = QFormLayout(grp_pip)
        self._qc_pip_tray    = QSpinBox();       self._qc_pip_tray.setRange(1, 3);    self._qc_pip_tray.setValue(1)
        self._qc_pip_tube_nr = QSpinBox();       self._qc_pip_tube_nr.setRange(1, 96); self._qc_pip_tube_nr.setValue(1)
        self._qc_pip_depth   = QDoubleSpinBox(); self._qc_pip_depth.setRange(0, 60);  self._qc_pip_depth.setValue(10); self._qc_pip_depth.setSuffix(" mm")
        self._qc_pip_vol     = QDoubleSpinBox(); self._qc_pip_vol.setRange(0, 2000);  self._qc_pip_vol.setValue(500);  self._qc_pip_vol.setSuffix(" µL")
        lay_pip.addRow("Bakke (1-3):", self._qc_pip_tray)
        lay_pip.addRow("Rør nr (1-96):", self._qc_pip_tube_nr)
        lay_pip.addRow("Dybde:", self._qc_pip_depth)
        lay_pip.addRow("Volumen:", self._qc_pip_vol)

        btn_pip_enter   = _qbtn("Gå ind i rør")
        btn_pip_asp     = _qbtn("Aspirer")
        btn_pip_disp    = _qbtn("Dispenser")
        btn_pip_exit    = _qbtn("Træk ud")

        def _pip_mm(self=self):
            return self._qc_pip_vol.value() / max(float(self.recept_ul_per_mm.text()), 0.001)

        btn_pip_enter.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[1].enter(
                tray=self._qc_pip_tray.value(),
                col=((self._qc_pip_tube_nr.value() - 1) % 12) + 1,
                row=((self._qc_pip_tube_nr.value() - 1) // 12) + 1,
                depth_mm=self._qc_pip_depth.value(),
            )
        ))
        btn_pip_asp.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[1].aspirate(
                tray=self._qc_pip_tray.value(),
                tube_nr=self._qc_pip_tube_nr.value(),
                depth_mm=self._qc_pip_depth.value(),
                plunger_mm=_pip_mm(),
            )
        ))
        btn_pip_disp.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[1].dispense(
                tray=self._qc_pip_tray.value(),
                tube_nr=self._qc_pip_tube_nr.value(),
                depth_mm=self._qc_pip_depth.value(),
                plunger_mm=_pip_mm(),
            )
        ))
        btn_pip_exit.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[1].exit_tube()
        ))
        pip_row1 = QHBoxLayout(); pip_row1.addWidget(btn_pip_enter); pip_row1.addWidget(btn_pip_exit)
        pip_row2 = QHBoxLayout(); pip_row2.addWidget(btn_pip_asp);   pip_row2.addWidget(btn_pip_disp)
        lay_pip.addRow(pip_row1)
        lay_pip.addRow(pip_row2)
        grid.addWidget(grp_pip, 2, 0)

        # ── 6. Vision scanning ────────────────────────────────────────────────
        grp_vis = QGroupBox("Vision Scanning")
        lay_vis = QFormLayout(grp_vis)
        self._qc_vis_tray    = QSpinBox(); self._qc_vis_tray.setRange(1, 3);    self._qc_vis_tray.setValue(1)
        self._qc_vis_tube_nr = QSpinBox(); self._qc_vis_tube_nr.setRange(1, 96); self._qc_vis_tube_nr.setValue(1)
        lay_vis.addRow("Bakke (1-3):", self._qc_vis_tray)
        lay_vis.addRow("Rør nr (1-96):", self._qc_vis_tube_nr)
        btn_vis_scan = _qbtn("Scan rør")
        def _do_vision_scan():
            self._make_handlers()  # updates self._vision config
            if self._vision:
                self._vision.scan_tube(
                    tray=self._qc_vis_tray.value(), tube_nr=self._qc_vis_tube_nr.value()
                )
        btn_vis_scan.clicked.connect(lambda: self._run_quick_cmd(_do_vision_scan))
        lay_vis.addRow(btn_vis_scan)
        grid.addWidget(grp_vis, 2, 1)

        # ── 7. Tube Åbner Station ─────────────────────────────────────────────
        grp_opener = QGroupBox("Tube Åbner Station")
        lay_opener = QFormLayout(grp_opener)

        self._qc_opener_pip_vol = QDoubleSpinBox()
        self._qc_opener_pip_vol.setRange(0, 2000)
        self._qc_opener_pip_vol.setValue(500)
        self._qc_opener_pip_vol.setSuffix(" µL")
        lay_opener.addRow("Pipette volumen:", self._qc_opener_pip_vol)

        self._qc_opener_depth = QDoubleSpinBox()
        self._qc_opener_depth.setRange(0, 60)
        self._qc_opener_depth.setValue(10)
        self._qc_opener_depth.setSuffix(" mm")
        lay_opener.addRow("Dybde i rør:", self._qc_opener_depth)

        btn_opener_load   = _qbtn("Indsæt + åbn rør")
        btn_opener_unload = _qbtn("Luk + udtag rør")
        btn_opener_enter  = _qbtn("Gå ind i rør (station)")
        btn_opener_exit   = _qbtn("Træk ud (station)")
        btn_opener_asp    = _qbtn("Afpipetter (station)")
        btn_opener_disp   = _qbtn("Dispenser (station)")

        def _opener_pip_mm(self=self):
            return self._qc_opener_pip_vol.value() / max(float(self.recept_ul_per_mm.text()), 0.001)

        btn_opener_load.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[6].load_and_open()
        ))
        btn_opener_unload.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[6].insert_close_and_unload()
        ))
        btn_opener_enter.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[6].enter_tube(depth_mm=self._qc_opener_depth.value())
        ))
        btn_opener_exit.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[6].exit_tube()
        ))
        btn_opener_asp.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[6].aspirate(
                plunger_mm=_opener_pip_mm(), depth_mm=self._qc_opener_depth.value()
            )
        ))
        btn_opener_disp.clicked.connect(lambda: self._run_quick_cmd(
            lambda: self._get_qc_handlers()[6].dispense(
                plunger_mm=_opener_pip_mm(), depth_mm=self._qc_opener_depth.value()
            )
        ))

        opener_row1 = QHBoxLayout(); opener_row1.addWidget(btn_opener_load);  opener_row1.addWidget(btn_opener_unload)
        opener_row2 = QHBoxLayout(); opener_row2.addWidget(btn_opener_enter); opener_row2.addWidget(btn_opener_exit)
        opener_row3 = QHBoxLayout(); opener_row3.addWidget(btn_opener_asp);   opener_row3.addWidget(btn_opener_disp)
        lay_opener.addRow(opener_row1)
        lay_opener.addRow(opener_row2)
        lay_opener.addRow(opener_row3)
        grid.addWidget(grp_opener, 3, 0, 1, 2)

        grid.setRowStretch(4, 1)

    def _create_pos_group(self, title, z_label, prefix, locs, defaults=None):
        """Hjælpefunktion til at bygge XYZ lokationerne op på positioner fanen."""
        group = QGroupBox(title)
        grid = QGridLayout()
        grid.addWidget(QLabel("<b>Lokation</b>"), 0, 0)
        grid.addWidget(QLabel("<b>X (mm)</b>"), 0, 1)
        grid.addWidget(QLabel("<b>Y (mm)</b>"), 0, 2)
        grid.addWidget(QLabel(f"<b>{z_label} (mm)</b>"), 0, 3)

        for r, loc in enumerate(locs, 1):
            grid.addWidget(QLabel(loc + ":"), r, 0)
            dx, dy, dz = defaults[r - 1] if defaults and r - 1 < len(defaults) else (0.0, 0.0, 0.0)
            x = QLineEdit(str(dx))
            y = QLineEdit(str(dy))
            z = QLineEdit(str(dz))
            grid.addWidget(x, r, 1)
            grid.addWidget(y, r, 2)
            grid.addWidget(z, r, 3)
            self.pos_inputs[f"{prefix}_{loc}"] = {'x': x, 'y': y, 'z': z}

        group.setLayout(grid)
        return group

    # ────────────────────────────────────────────────────────────────────────
    # Logik til Manuel Kørsel (Gantry Controller Integration)
    # ────────────────────────────────────────────────────────────────────────
    def _status(self, msg: str):
        self.lbl_manuel_status.setText(f"Status: {msg}")

    def _try_connect(self, port: Optional[str] = None):
        self._qc_handlers = None  # new gantry means fresh handler state
        try:
            self._gantry = GantryController(port=port)
            self._vision = VisionStation(self._gantry, VisionStationConfig())
            self._lbl_conn.setText("● Connected")
            self._lbl_conn.setStyleSheet("color: #27ae60; font-weight: bold;")
            self._status("Connected")
            self._live_timer.start(100)  # ~10 fps
        except Exception as e:
            if self._gantry is not None:
                try:
                    self._gantry.close()
                except Exception:
                    pass
            self._gantry = None
            self._vision = None
            self._lbl_conn.setText("● Disconnected")
            self._lbl_conn.setStyleSheet("color: #c0392b; font-weight: bold;")
            self._status(f"Not connected: {e}")

    def _on_connect_btn(self):
        if self._gantry:
            self._live_timer.stop()
            self.lbl_live_feed.clear()
            self.lbl_live_feed.setText("Kamera ikke tilsluttet")
            self._gantry.close()
            self._gantry = None
            release_camera()
            self._vision = None
        dlg = PortDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._try_connect(dlg.selected_port())

    def _check_connected(self) -> bool:
        if self._gantry is None:
            self._status("Not connected — use Connect… to open a port")
            return False
        return True

    def _step(self) -> float:
        return self._step_combo.currentData()

    def _start_worker(self, worker: Worker):
        self._workers.add(worker)
        worker.signals.finished.connect(lambda: self._workers.discard(worker))
        self._pool.start(worker)

    def _run_command(self, fn: Callable, status_msg: str = "Running…"):
        if not self._check_connected(): return
        if self._busy:
            self._status("Busy — wait for current command to finish")
            return
        self._busy = True
        self._status(status_msg)
        worker = Worker(fn)
        worker.signals.finished.connect(self._on_command_done)
        worker.signals.error.connect(self._on_command_error)
        self._start_worker(worker)

    def _run_simple(self, fn: Callable, ok_msg: str = "Done"):
        if not self._check_connected(): return
        try:
            fn()
            self._status(ok_msg)
        except Exception as e:
            self._status(f"Error: {e}")

    @Slot()
    def _on_command_done(self):
        self._busy = False
        self._abs_dirty = False
        self._force_refresh()
        self._status("Done")

    @Slot(str)
    def _on_command_error(self, msg: str):
        self._busy = False
        self._status(f"Error: {msg}")
        self._force_refresh()

    def _on_enable(self):
        if not self._check_connected(): return
        worker = Worker(lambda: self._gantry.enable(True))
        worker.signals.finished.connect(self._on_command_done)
        worker.signals.finished.connect(lambda: [btn.setEnabled(True) for btn in self._motion_btns])
        worker.signals.error.connect(self._on_command_error)
        self._busy = True
        self._status("Enabling steppers…")
        self._start_worker(worker)

    def _on_disable(self):
        if not self._check_connected(): return
        worker = Worker(lambda: self._gantry.enable(False))
        worker.signals.finished.connect(self._on_command_done)
        worker.signals.finished.connect(lambda: [btn.setEnabled(False) for btn in self._motion_btns])
        worker.signals.error.connect(self._on_command_error)
        self._busy = True
        self._status("Disabling steppers…")
        self._start_worker(worker)

    def _on_stop(self):
        self._run_simple(lambda: self._gantry.stop(), "Stopped")
        self._busy = False

    def _jog_xy(self, dx: int = 0, dy: int = 0):
        s = self._step()
        nx = max(self._AXIS_RANGES["x"][0], min(self._pos.x + dx * s, self._AXIS_RANGES["x"][1]))
        ny = max(self._AXIS_RANGES["y"][0], min(self._pos.y + dy * s, self._AXIS_RANGES["y"][1]))
        if abs(nx - self._pos.x) < 0.001 and abs(ny - self._pos.y) < 0.001: return
        self._run_command(lambda: self._gantry.move(x=nx, y=ny, z1=self._pos.z1, z2=self._pos.z2), f"Jogging X→{nx:.2f} Y→{ny:.2f}")

    def _jog_z(self, axis: str, direction: int):
        s = self._step()
        cur = getattr(self._pos, axis)
        target = max(self._AXIS_RANGES[axis][0], min(cur + direction * s, self._AXIS_RANGES[axis][1]))
        if abs(target - cur) < 0.001: return
        def _do():
            if axis == "z1": self._gantry.move_z1(target)
            elif axis == "z2": self._gantry.move_z2(target)
            elif axis == "pip": self._gantry.pipette(target)
        self._run_command(_do, f"Jogging {axis.upper()}→{target:.2f}")

    def _on_abs_spin_changed(self):
        if not self._abs_updating: self._abs_dirty = True

    def _on_abs_sync(self):
        self._abs_dirty = False
        self._abs_updating = True
        for axis, spin in self._abs_spins.items(): spin.setValue(getattr(self._pos, axis))
        self._abs_updating = False

    def _on_abs_go(self):
        x, y, z1, z2, pip = [self._abs_spins[a].value() for a in ["x", "y", "z1", "z2", "pip"]]
        pip_changed = abs(pip - self._pos.pip) > 0.01
        def _do():
            self._gantry.move(x=x, y=y, z1=z1, z2=z2)
            if pip_changed: self._gantry.pipette(pip)
        self._run_command(_do, f"Moving to X{x:.2f} Y{y:.2f} Z1{z1:.2f} Z2{z2:.2f}")

    def _on_home(self, axes: str):
        if axes == "ROD":
            self._run_command(lambda: self._gantry.rod_retract(), "Homing Rod…")
        elif axes == "":
            def _home_all():
                self._gantry.home("")
                self._gantry.rod_retract()
            self._run_command(_home_all, "Homing all axes…")
        else:
            self._run_command(lambda: self._gantry.home(axes), f"Homing {axes}…")

    def _on_grip_a_set(self):
        deg = self._jaw_spin.value()
        self._run_simple(lambda: self._gantry.grip(a=deg), f"Jaw → {deg:.1f}°")

    def _on_grip_a_preset(self, deg: float):
        self._jaw_spin.setValue(deg)
        self._run_simple(lambda: self._gantry.grip(a=deg), f"Jaw → {deg:.1f}°")

    def _on_rod_extend(self): self._run_command(lambda: self._gantry.rod_extend(), "Extending rod…")
    def _on_rod_retract(self): self._run_command(lambda: self._gantry.rod_retract(), "Retracting rod…")

    def _on_tube_servo_set(self):
        deg = self._tube_servo_spin.value()
        self._run_simple(lambda: self._gantry.tube_servo(deg), f"Tube servo → {deg:.1f}°")

    def _on_tube_servo_preset(self, deg: float):
        self._tube_servo_spin.setValue(deg)
        self._run_simple(lambda: self._gantry.tube_servo(deg), f"Tube servo → {deg:.1f}°")

    def _force_refresh(self):
        if self._gantry is None or self._busy or self._poll_active: return
        self._poll_active = True
        worker = Worker(self._gantry.status)
        worker.signals.result.connect(self._on_status_update)
        worker.signals.error.connect(lambda msg: self._status(f"POS error: {msg}"))
        worker.signals.finished.connect(self._on_poll_done)
        self._start_worker(worker)

    def _check_safety_direct(self):
        """200ms timer — reads safety state directly from the reader thread (no serial lock)."""
        if self._gantry is None:
            return
        is_safe = self._gantry.safety_ok
        if is_safe != self.sys_safety_ok:
            self.set_system_status(is_safe)
        if not is_safe and self.is_running:
            self.log_list.addItem("[KRITISK] Sikkerhedsafbryder aktiveret under kørsel! Stopper øjeblikkeligt.")
            self._gantry.request_safety_stop()
            if self.runner:
                self.runner.stop()
            self.is_running = False
            self.is_stop_requested = True
            self._paused = False
            self.btn_start.setEnabled(True)
            self.btn_stop.setEnabled(False)
            self.btn_pause.setEnabled(False)
            self.btn_pause.setText("PAUSE")
            self.cyklus_status_text = "Cyklus Stoppet - Sikkerhed"
            self.cyklus_status_color = "red"
            self.cyklus_step_text = "Sikkerhedsafbryder aktiveret. Løs problemet og tryk RESET."
            self.update_gui_status()

    def _poll_status(self):
        if self._gantry is None or self._busy or self._poll_active: return
        self._poll_active = True
        worker = Worker(self._gantry.status)
        worker.signals.result.connect(self._on_status_update)
        worker.signals.finished.connect(self._on_poll_done)
        self._start_worker(worker)

    @Slot()
    def _on_poll_done(self): self._poll_active = False

    @Slot(object)
    def _on_status_update(self, st: dict):
        if not isinstance(st, dict): return

        # Opdater positioner til GUI'en
        pos = Position(x=st.get("x", 0.0), y=st.get("y", 0.0), z1=st.get("z1", 0.0), z2=st.get("z2", 0.0), pip=st.get("pip", 0.0))
        self._pos = pos
        for axis in ["x", "y", "z1", "z2", "pip"]:
            self._pos_labels[axis].setText(f"{getattr(pos, axis):.2f}")
        if not self._abs_dirty:
            self._abs_updating = True
            for axis, spin in self._abs_spins.items(): spin.setValue(getattr(pos, axis))
            self._abs_updating = False

    def _save_settings(self) -> None:
        try:
            data = {
                "recipe": {k: str(v) for k, v in self.get_current_recipe().items()},
                "positions": {
                    loc: {ax: inp[ax].text() for ax in ("x", "y", "z")}
                    for loc, inp in self.pos_inputs.items()
                },
                "calibration": {
                    "z2_safe_travel_mm": self.cal_z2_safe.text(),
                    "z1_safe_travel_mm": self.cal_z1_safe.text(),
                },
            }
            with open(_SETTINGS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Kunne ikke gemme indstillinger: {e}")

    def _load_settings(self) -> None:
        if not os.path.exists(_SETTINGS_FILE):
            return
        try:
            with open(_SETTINGS_FILE, encoding="utf-8") as f:
                data = json.load(f)

            for key, attr in self._RECIPE_FIELD_MAP.items():
                if key in data.get("recipe", {}):
                    getattr(self, attr).setText(data["recipe"][key])

            for loc, axes in data.get("positions", {}).items():
                if loc in self.pos_inputs:
                    for ax in ("x", "y", "z"):
                        if ax in axes:
                            self.pos_inputs[loc][ax].setText(axes[ax])

            cal = data.get("calibration", {})
            if "z2_safe_travel_mm" in cal:
                self.cal_z2_safe.setText(cal["z2_safe_travel_mm"])
            if "z1_safe_travel_mm" in cal:
                self.cal_z1_safe.setText(cal["z1_safe_travel_mm"])

        except Exception as e:
            print(f"Kunne ikke indlæse indstillinger: {e}")

    def closeEvent(self, event):
        self._save_settings()
        self._poll_timer.stop()
        if hasattr(self, 'runner') and self.runner:
            self.runner.stop()
        if hasattr(self, 'runner_thread') and self.runner_thread:
            self.runner_thread.quit()
            self.runner_thread.wait(2000)
        if self._gantry:
            self._gantry.close()
        try:
            release_camera()
        except:
            pass
        event.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = DNAMachineGUI()
    window.show()
    sys.exit(app.exec())