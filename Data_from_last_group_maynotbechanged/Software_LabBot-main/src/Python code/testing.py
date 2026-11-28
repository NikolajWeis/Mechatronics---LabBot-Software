#cd "c:\Users\magnu\Documents\PlatformIO\Projects\Teensy motor controller\src\Python code"
#python testing.py

from gantry_controller import GantryController
from tube_handler import TubeHandler
from tip_manager import TipManager, TipRackConfig, EjectorConfig
from tube_handler import PipetteHandler, PipetteRackConfig
from tip_manager import BufferFluidHandler, BufferFluidConfig
from centrifuge_loader import CentrifugeLoader, CentrifugeConfig
from vision_station import VisionStation, VisionStationConfig
from phase_detector import init_camera, release_camera
from recipe import RecipeRunner
from PySide6.QtCore import QCoreApplication, QThread
import sys

app = QCoreApplication(sys.argv)
g = GantryController()
tipcfg = TipRackConfig()
ejectcfg = EjectorConfig()
pipettecfg = PipetteRackConfig()
buffercfg = BufferFluidConfig()
centrifugecfg = CentrifugeConfig()


tips = TipManager(g, tipcfg, ejectcfg)
tube = TubeHandler(g)
pipette = PipetteHandler(g, pipettecfg)
buffer = BufferFluidHandler(g, buffercfg)
centrifuge = CentrifugeLoader(g, centrifugecfg, tube)
vision = VisionStation(g, VisionStationConfig())

runner = RecipeRunner(g, tube, pipette, tips, buffer, centrifuge, vision, recipe_order_size=2)
runner.log_message.connect(print)
runner.step_changed.connect(lambda s: print(f"STEP: {s}"))
runner.finished.connect(app.quit)
runner.error.connect(lambda e: (print(f"ERROR: {e}"), app.quit()))

thread = QThread()
runner.moveToThread(thread)
thread.started.connect(runner.run)
thread.start()