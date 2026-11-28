"""
recipe.py  --  Automated recipe sequence for the gantry system.

RecipeRunner is a QObject that runs in a QThread and emits Qt signals
so any GUI can display progress without blocking.  No GUI code lives here.

For GUI integration instructions see GUI_INTEGRATION_GUIDE.md in this folder.

To define the recipe, implement _execute_recipe() below.  Call _step() at
the start of each logical step and _check_stop() between steps so the user
can abort cleanly.
"""

from __future__ import annotations

import math
import time
import random
import threading
from typing import TYPE_CHECKING

import phase_detector as _phase_detector

from PyQt6.QtCore import QObject, pyqtSignal as Signal, pyqtSlot as Slot

from gantry_controller import GantryError

if TYPE_CHECKING:
    from gantry_controller import GantryController
    from tube_handler import TubeHandler, PipetteHandler
    from tip_manager import TipManager, BufferFluidHandler
    from centrifuge_loader import CentrifugeLoader
    from vision_station import VisionStation
    from tube_opener_station import TubeOpenerStation


class RecipeRunner(QObject):
    """
    Runs the full automated recipe in a worker thread.

    Lifecycle (called by main_gui.py):
        thread = QThread()
        runner = RecipeRunner(...)
        runner.moveToThread(thread)
        thread.started.connect(runner.run)
        runner.finished.connect(thread.quit)
        thread.start()

    To stop early:
        runner.stop()   # sets flag; next _check_stop() raises InterruptedError
    """

    step_changed         = Signal(str)       # current step description
    progress             = Signal(int, int)  # (current, total) for progress bar
    log_message          = Signal(str)       # timestamped log line
    finished             = Signal()          # recipe completed (or was stopped cleanly)
    error                = Signal(str)       # unhandled exception message
    vision_scanned       = Signal(str)       # emitted when a new vision image is ready
    tube_status_changed  = Signal(int, int, str)  # (tray_1based, tube_nr_1based, "processing"|"done"|"error")
    tip_used             = Signal(int, int)  # (tip_tray_1based, tip_nr_1based)
    paused               = Signal(bool)      # True = paused, False = resumed

    def __init__(
        self,
        gantry: "GantryController",
        tube_handler: "TubeHandler",
        pipette_handler: "PipetteHandler",
        tip_manager: "TipManager",
        buffer_handler: "BufferFluidHandler",
        centrifuge: "CentrifugeLoader",
        vision_station: "VisionStation",
        tube_opener: "TubeOpenerStation | None" = None,
        recipe_order_size: int = 12,
        centrifuge1_rpm: int = 3000,
        centrifuge1_time: float = 10.0,
        centrifuge2_rpm: int = 4000,
        centrifuge2_time: float = 60.0,
        buffer_vol: float = 60.0,
        pipette_vol: float = 60.0,
        aspirate_offset: float = 3.0,
        park_x: float = 500.0,
        park_y: float = 280.0,
        park_z: float = 10.0,
        pipette_ul_per_mm: float = 17.5,
    ):
        super().__init__()
        self._stop_flag = False
        self._pause_event = threading.Event()
        self._pause_event.set()  # set = running (not paused)

        self.gantry             = gantry
        self.tube_handler       = tube_handler
        self.pipette            = pipette_handler
        self.tip_manager        = tip_manager
        self.buffer             = buffer_handler
        self.centrifuge         = centrifuge
        self.vision_station     = vision_station
        self.tube_opener        = tube_opener
        self.recipe_order_size  = recipe_order_size
        self.centrifuge1_rpm    = centrifuge1_rpm
        self.centrifuge1_time   = centrifuge1_time
        self.centrifuge2_rpm    = centrifuge2_rpm
        self.centrifuge2_time   = centrifuge2_time
        self.buffer_vol         = buffer_vol
        self.pipette_vol        = pipette_vol
        self.aspirate_offset    = aspirate_offset
        self.park_x             = park_x
        self.park_y             = park_y
        self.park_z             = park_z
        self.pipette_ul_per_mm  = pipette_ul_per_mm

    # ── public control ────────────────────────────────────────────────────────

    def stop(self) -> None:
        """Signal the recipe to stop at the next checkpoint."""
        self._pause_event.set()  # unblock wait() so the stop flag is seen
        self._stop_flag = True

    def pause(self) -> None:
        """Pause execution at the next checkpoint."""
        self._pause_event.clear()
        self.paused.emit(True)

    def resume(self) -> None:
        """Resume paused execution."""
        self._pause_event.set()
        self.paused.emit(False)

    # ── Qt entry point ────────────────────────────────────────────────────────

    @Slot()
    def run(self) -> None:
        """Called by QThread.started.  Do not call directly."""
        self._stop_flag = False
        self._pause_event.set()
        try:
            self._execute_recipe()
            self._log("Recipe complete.")
            self.finished.emit()
        except (InterruptedError, GantryError) as exc:
            if isinstance(exc, GantryError) and not self._stop_flag:
                import traceback
                self.error.emit(f"{exc}\n{traceback.format_exc()}")
                return
            self._log("Recipe stopped.")
            try:
                self.gantry.move(x=self.park_x, y=self.park_y, z1=self.park_z, z2=self.park_z)
            except Exception:
                pass
            self.finished.emit()
        except Exception as exc:
            import traceback
            err_msg = f"{exc}\n{traceback.format_exc()}"
            self.error.emit(err_msg)

    # ── helpers ───────────────────────────────────────────────────────────────

    def _step(self, name: str) -> None:
        """Emit the current step name.  Call at the start of each logical step."""
        self.step_changed.emit(name)
        self._log(name)

    def _check_stop(self) -> None:
        """Block while paused, then raise InterruptedError if the user pressed Stop."""
        self._pause_event.wait()
        if self._stop_flag:
            raise InterruptedError

    def _log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.log_message.emit(f"[{ts}] {msg}")

    # ── recipe ────────────────────────────────────────────────────────────────

    def _execute_recipe(self) -> None:
        """
        Define the full automated sequence here.

        Template:

            self._step("Homing all axes")
            self.gantry.home()
            self._check_stop()

            self._step("Indexing centrifuge rotor")
            self.centrifuge.index_rotor()
            self._check_stop()

            for tube_nr in range(1, 13):
                self._step(f"Picking tube {tube_nr}")
                self.tube_handler.pick_tube(tray=1, tube_nr=tube_nr)
                self._check_stop()

                self._step(f"Loading tube {tube_nr} into centrifuge")
                self.centrifuge.load_tube(hole=tube_nr)
                self._check_stop()

            self._step("Spinning centrifuge")
            self.gantry.centrifuge_spin(seconds=300)
            while self.gantry.centrifuge_is_spinning():
                self._check_stop()
                time.sleep(2)

            for tube_nr in range(1, 13):
                self._step(f"Unloading tube {tube_nr}")
                self.centrifuge.unload_tube(hole=tube_nr)
                self._check_stop()

                self._step(f"Scanning tube {tube_nr} phase line")
                # vision_station.scan_tube stores result internally
                self._check_stop()

                self._step(f"Aspirating tube {tube_nr}")
                depth = self.vision_station.get_depth(tray=1, row=1, col=tube_nr)
                self.pipette.aspirate(tray=1, col=tube_nr, row=1, depth_mm=depth)
                self._check_stop()

                self._step(f"Placing tube {tube_nr} back")
                self.tube_handler.place_tube(tray=1, tube_nr=tube_nr)
                self._check_stop()
        """
        # For convenience, assign all handlers to local variables so the recipe code is cleaner.
        g        = self.gantry
        tube     = self.tube_handler
        tip      = self.tip_manager
        cent     = self.centrifuge
        pip      = self.pipette
        vision   = self.vision_station
        fluid    = self.buffer
        open_station = self.tube_opener
        step     = self._step
        chk      = self._check_stop

        aspirate_offset = self.aspirate_offset
        ul_to_mm = lambda ul: ul / self.pipette_ul_per_mm

        centrifuge_placed = 0 #number of tubes in centrifuge
        batch_size = 12 #number of tubes that can be centrifuged at once
        total_batches = math.ceil(self.recipe_order_size / batch_size)

        #Home alle akser
        step("Homing")
        g.enable(True)
        g.home()
        chk()
        for tray in range(1, 3):
            for batch_number in range(1, total_batches + 1):
                batch_start = (batch_number - 1) * batch_size + 1
                batch_end   = min(batch_number * batch_size, self.recipe_order_size)

                #Åbne centrifuge og indexere rotor
                step("Opening centrifuge")
                g.centrifuge_open_lid()
                step("Indexing centrifuge rotor")
                cent.index_rotor()

                #Load centrifuge
                for tube_nr in range(batch_start, batch_end + 1):
                    step(f"Picking tube {tube_nr} from tray {tray}")
                    self.tube_status_changed.emit(tray, tube_nr, "processing")
                    tube.pick_tube(tray=tray, tube_nr=tube_nr)
                    chk()

                    step(f"Loading tube {tube_nr} into centrifuge")
                    centrifuge_hole = tube_nr - batch_start + 1
                    cent.load_tube(hole=centrifuge_hole)
                    cent._advance_to(min(centrifuge_hole + 1, batch_end - batch_start + 1))
                    chk()
                    centrifuge_placed += 1

                #Luk centrifuge og spin
                step("Moving gantry out of the way of the centrifuge lid")
                g.move(x=500, y=280, z1=10, z2=10)
                step("closing centrifuge lid")
                g.centrifuge_close_lid()
                step("Spinning centrifuge")
                rpm       = self.centrifuge1_rpm  if tray == 1 else self.centrifuge2_rpm
                spin_time = self.centrifuge1_time if tray == 1 else self.centrifuge2_time
                g.centrifuge_rpm(rpm)
                g.centrifuge_spin(seconds=spin_time)

                #Doser buffer i rør i tray 2 mens centrifuge spinner første batch
                if batch_number == 1 & tray == 1:
                    step(f"Dispensing buffer into tubes in tray {tray+1} while centrifuge is spinning first batch")
                    step("Picking tip for buffer fluid")
                    tip.pickup_buffer(tray=(tray), slot=1)
                    chk()
                    for tube_nr in range(1, self.recipe_order_size + 1):
                        chk()
                        step(f"Collecting buffer fluid from buffer container for tube {tube_nr}")
                        fluid.aspirate(plunger_mm=ul_to_mm(self.buffer_vol))
                        chk()
                        step(f"Dispensing buffer fluid into tube {tube_nr}, tray {tray+1}")
                        pip.dispense(tray=(tray+1), tube_nr=tube_nr, depth_mm=10, plunger_mm=ul_to_mm(self.buffer_vol))
                        self.tube_status_changed.emit(2, tube_nr, "processing")
                    tip.eject()
                elif batch_number > 1:
                    #afpipetter supernatant fra forrige batch mens centrifuge spinner næste batch
                    step("Pipetting tubes from previous batch while centrifuge is spinning next batch")
                    prev_start = (batch_number - 2) * batch_size + 1
                    prev_end   = min((batch_number - 1) * batch_size, self.recipe_order_size)
                    for tube_nr in range(prev_start, prev_end + 1):
                        if vision.has_result(tray=tray, tube_nr=tube_nr) or tray == 2: #Hvis tray 2, så pipetter uanset om vision har resultat, da der nogengange ikke vil være bundfald af betydning og dermed ingen klar fasegrænse at detektere
                            #Find en ledig pipette spids
                            if (tip.next_available(tray=1) != None):
                                tip_tray = 1
                                tip_nr = tip.next_available(tray=tip_tray)
                            else:
                                tip_tray = 2
                                tip_nr = tip.next_available(tray=tip_tray)
                            #saml pipette spids op
                            step(f"Picking pipette tip {tip_nr} from tray {tip_tray}")
                            tip.pickup(tray=tip_tray, tip=tip_nr)
                            self.tip_used.emit(tip_tray, tip_nr + 1)
                            chk()

                            #hent dybde for tube
                            if vision.has_result(tray=tray, tube_nr=tube_nr):
                                depth = vision.get_depth(tray=tray, tube_nr=tube_nr)
                            elif tray == 2:
                                depth = 38 #Hvis tray 2 og vision ikke har resultat, så gå ud fra max depth, da der derfor kan være meget lidt eller intet bundfald
                            
                            #afpipetter tube
                            step(f"Aspirating tube {tube_nr} at depth {depth} mm")
                            pip.aspirate(tray=tray, tube_nr=tube_nr, depth_mm=(depth - aspirate_offset), plunger_mm=ul_to_mm(self.pipette_vol))
                            chk()
                            
                            #Tjek for kollision med centrifuge hvis der skal pipetteres i tray 3
                            if tray + 1 == 3:
                                self.tube_status_changed.emit(3, tube_nr, "processing")   
                                row, col = tube._resolve_row_col(tube_nr, row=None, col=None)
                                if (row <= 3) and (col <= 3) and g.status().get("es_lid_open", 0):
                                    step("Moving gantry out of the way of the centrifuge lid")
                                    g.move(x=500, y=280, z1=10, z2=10)
                                    step("Closing centrifuge lid to avoid collisions with gantry")
                                    g.centrifuge_close_lid()

                            #dispenser i næste tray
                            step(f"Dispensing tube {tube_nr} into tray {tray+1}")
                            pip.dispense(tray=tray+1, tube_nr=tube_nr, depth_mm=10, plunger_mm=ul_to_mm(self.pipette_vol))
                            if tray + 1 == 3:
                                self.tube_status_changed.emit(3, tube_nr, "done")
                            chk()
                            step("Ejecting pipette tip")
                            tip.eject()
                            self.tube_status_changed.emit(tray, tube_nr, "done")
                            chk()
                        else:
                            self.tube_status_changed.emit(tray, tube_nr, "error")

                #Vent på at centrifuge er færdig med at spinne batchen
                while g.centrifuge_is_spinning():
                    chk()
                    time.sleep(1)
                    step(f"Waiting for centrifuge to finish spinning batch {batch_number}")

                #Unload batchen og scan tubes
                if g.centrifuge_is_spinning() == False:
                    g.centrifuge_open_lid()
                    cent.index_rotor()
                    for tube_nr in range(batch_start, batch_end + 1):
                        centrifuge_hole = tube_nr - batch_start + 1
                        step(f"Unloading tube {tube_nr} from centrifuge")
                        cent.unload_tube(hole=centrifuge_hole)
                        chk()

                        step(f"Scanning tube {tube_nr} phase line")
                        vision.scan_tube(tray=tray, tube_nr=tube_nr)
                        self.vision_scanned.emit(_phase_detector.get_last_scan_image_path() or "")
                        chk()
                        step(f"Depth of tube {tube_nr} is {vision.get_depth(tray=tray, tube_nr=tube_nr)} mm")

                        step(f"Placing tube {tube_nr} back in tray {tray}")
                        tube.place_tube(tray=tray, tube_nr=tube_nr)
                        chk()

                #Hvis det var sidste batch, så pipetter alle tubes i batchen, ellers pipetter dem løbende mens næste batch spinner
                if batch_number == total_batches:
                    step(f"Pipetting tubes from last batch into tray {tray+1}")
                    for tube_nr in range(batch_start, batch_end + 1):
                        if vision.has_result(tray=tray, tube_nr=tube_nr) or tray == 2: #Hvis tray 2, så pipetter uanset om vision har resultat, da der nogengange ikke vil være bundfald af betydning og dermed ingen klar fasegrænse at detektere
                            if (tip.next_available(tray=1) != None):
                                tip_tray = 1
                                tip_nr = tip.next_available(tray=tip_tray)
                            else:
                                tip_tray = 2
                                tip_nr = tip.next_available(tray=tip_tray)
                            step(f"Picking pipette tip {tip_nr} from tray {tip_tray}")
                            tip.pickup(tray=tip_tray, tip=tip_nr)
                            self.tip_used.emit(tip_tray, tip_nr + 1)
                            chk()

                            if vision.has_result(tray=tray, tube_nr=tube_nr):
                                depth = vision.get_depth(tray=tray, tube_nr=tube_nr)
                            elif tray == 2:
                                depth = 38 #Hvis tray 2 og vision ikke har resultat, så gå ud fra max depth, da der derfor kan være meget lidt eller intet bundfald
                            step(f"Aspirating tube {tube_nr} at depth {depth} mm")
                            pip.aspirate(tray=tray, tube_nr=tube_nr, depth_mm=(depth - aspirate_offset), plunger_mm=ul_to_mm(self.pipette_vol))
                            chk()
                            step(f"Dispensing tube {tube_nr} into tray {tray+1}")

                            if tray + 1 == 3:   #Tjek for kollision med centrifuge hvis der skal pipetteres i tray 3
                                row, col = tube._resolve_row_col(tube_nr, row=None, col=None)
                                if (row <= 3) and (col <= 3) and g.status().get("es_lid_open", 0):
                                    step("Moving gantry out of the way of the centrifuge lid")
                                    g.move(x=500, y=280, z1=10, z2=10)
                                    step("Closing centrifuge lid to avoid collisions with gantry")
                                    g.centrifuge_close_lid()

                            pip.dispense(tray=tray+1, tube_nr=tube_nr, depth_mm=10, plunger_mm=ul_to_mm(self.pipette_vol))
                            chk()
                            step("Ejecting pipette tip")
                            tip.eject()
                            self.tube_status_changed.emit(tray, tube_nr, "done")
                            chk()
                        else:
                            self.tube_status_changed.emit(tray, tube_nr, "error")